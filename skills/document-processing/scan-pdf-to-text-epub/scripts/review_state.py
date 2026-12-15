#!/usr/bin/env python3
"""Persistent state and evidence loading for the local review workflow."""

from __future__ import annotations

import copy
from contextlib import contextmanager
import hashlib
import json
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from visual_geometry import GeometryConfigError, normalize_visuals


_EVIDENCE_NAMES = ("visuals", "structure", "ocr", "checks")
_STATE_SCHEMA_VERSION = 1
_PAGE_SNAPSHOT_NAMES = ("chapter", "ocr", "body", "leakage")
_PAGE_STATUSES = frozenset({"pending", "pass", "review"})
_CONFIG_SCHEMA_VERSIONS = frozenset({1, 2})
_STRUCTURE_OPERATIONS = frozenset({"set", "add", "upsert"})
_STRUCTURE_FIELDS = frozenset(
    {"page_offset", "skip_pages", "running_headers", "footer_patterns", "articles"}
)
_DEFAULT_REPORTS = (
    ("structure-suggestions.json", "structure report"),
    ("structure-suggestions.md", "structure report"),
    ("ocr-quality.json", "OCR report"),
    ("ocr-quality.md", "OCR report"),
)
_PROCESS_LOCKS: dict[str, threading.Lock] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


class ReviewStateError(ValueError):
    """Raised when review inputs or state cannot form a safe page view."""


def _decode_json(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except UnicodeError as error:
        raise ReviewStateError(f"cannot decode {label} as UTF-8") from error
    except json.JSONDecodeError as error:
        raise ReviewStateError(
            f"invalid JSON in {label} at line {error.lineno}, column {error.colno}"
        ) from error
    if not isinstance(value, dict):
        raise ReviewStateError(f"{label} root must be an object")
    return value


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        detail = error.strerror or error.__class__.__name__
        raise ReviewStateError(f"cannot read {label}: {detail}") from error
    return _decode_json(raw, label)


def _file_fingerprint(path: Path, label: str) -> tuple[bool, str | None]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False, None
    except OSError as error:
        detail = error.strerror or error.__class__.__name__
        raise ReviewStateError(f"cannot verify {label}: {detail}") from error
    return True, hashlib.sha256(raw).hexdigest()


def _path_from_value(base_dir: Path, value: Any, label: str) -> Path:
    if isinstance(value, Path):
        path = value
    elif isinstance(value, str) and value.strip():
        path = Path(value)
    else:
        raise ReviewStateError(f"{label} must be a non-empty path")
    return path if path.is_absolute() else base_dir / path


def _normalize_unresolved_path(base_dir: Path, value: Any, label: str) -> Path:
    path = _path_from_value(base_dir, value, label)
    return Path(os.path.normpath(os.path.abspath(os.fspath(path))))


def _resolve_path(base_dir: Path, value: Any, label: str) -> Path:
    return _normalize_unresolved_path(base_dir, value, label).resolve()


def _read_required_json(
    config: Mapping[str, Any], key: str, base_dir: Path
) -> tuple[Path, dict[str, Any]]:
    path = _resolve_path(base_dir, config.get(key), f"config.{key}")
    return path, _read_json(path, key)


def _read_optional_report(path: Path, label: str) -> dict[str, Any]:
    if not path.exists():
        return {}
    return _read_json(path, label)


def _page_number(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReviewStateError(f"{label} must be an integer")
    return value


def _canonical_page_key(value: Any, label: str) -> tuple[int, str]:
    if not isinstance(value, str) or not value:
        raise ReviewStateError(f"{label} must be a canonical page key")
    try:
        page = int(value)
    except ValueError as error:
        raise ReviewStateError(f"{label} must be a canonical page key") from error
    if str(page) != value:
        raise ReviewStateError(f"{label} must be a canonical page key")
    return page, value


def _normalized_string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list):
        raise ReviewStateError(f"{label} must be a string list")
    values: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ReviewStateError(
                f"{label}[{index}] must be a non-empty string"
            )
        values.add(item)
    return sorted(values)


def _stable_value_key(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _dimension(value: Any, page: int, label: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReviewStateError(f"page {page} {label} must be a number")
    if not math.isfinite(value) or value <= 0:
        raise ReviewStateError(f"page {page} {label} must be positive and finite")
    return value


def _candidate_id(value: Mapping[str, Any], label: str) -> str:
    candidate_id = value.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id:
        raise ReviewStateError(f"{label} must have a non-empty candidate_id")
    return candidate_id


def _read_include(include: Iterable[str] | None) -> frozenset[str]:
    if include is None:
        return frozenset(_EVIDENCE_NAMES)
    if isinstance(include, (str, bytes)):
        raise ReviewStateError("include must be an iterable of evidence categories")
    try:
        values = tuple(include)
    except TypeError as error:
        raise ReviewStateError("include must be an iterable of evidence categories") from error
    if any(not isinstance(value, str) or value not in _EVIDENCE_NAMES for value in values):
        raise ReviewStateError("include contains an unsupported evidence category")
    return frozenset(values)


def _add_protected_path(
    protected: dict[Path, str], path: Path, label: str
) -> None:
    protected.setdefault(path, label)


def _protected_paths(
    config_file: Path,
    config: Mapping[str, Any],
    manifest_path: Path,
    manifest: Mapping[str, Any],
    inspection_path: Path,
    work_dir: Path,
) -> dict[Path, str]:
    protected: dict[Path, str] = {}
    _add_protected_path(protected, config_file, "config")
    _add_protected_path(protected, manifest_path, "manifest")
    _add_protected_path(protected, inspection_path, "inspection")

    if "source_pdf" in config:
        _add_protected_path(
            protected,
            _resolve_path(config_file.parent, config["source_pdf"], "source_pdf"),
            "source_pdf",
        )
    if "source_pdf" in manifest:
        _add_protected_path(
            protected,
            _resolve_path(manifest_path.parent, manifest["source_pdf"], "source_pdf"),
            "source_pdf",
        )
    for field_name in ("output_epub", "output_txt"):
        if field_name in config:
            _add_protected_path(
                protected,
                _resolve_path(config_file.parent, config[field_name], field_name),
                field_name,
            )

    raw_pages = manifest.get("pages", [])
    if isinstance(raw_pages, list):
        for index, raw_page in enumerate(raw_pages):
            if not isinstance(raw_page, dict):
                continue
            for names, label in (
                (("image", "image_path"), "page image"),
                (("text", "text_path"), "page text"),
            ):
                value = next(
                    (raw_page[name] for name in names if name in raw_page),
                    None,
                )
                if value is not None:
                    _add_protected_path(
                        protected,
                        _resolve_path(
                            manifest_path.parent,
                            value,
                            f"manifest page {index} {label}",
                        ),
                        label,
                    )

    for filename, label in _DEFAULT_REPORTS:
        _add_protected_path(protected, work_dir / "review" / filename, label)
    return protected


def _state_path(
    config_file: Path, state_path: str | Path | None
) -> Path:
    if state_path is None:
        return (config_file.parent / "review-decisions.json").resolve()
    return _resolve_path(config_file.parent, state_path, "state")


def _state_lock_path(state_file: Path) -> Path:
    return state_file.parent / f".{state_file.name}.lock"


def _normalized_path(path: Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(path))))


def _path_is_within(path: Path, directory: Path) -> bool:
    path_key = _normalized_path(path)
    directory_key = _normalized_path(directory)
    try:
        return os.path.commonpath((path_key, directory_key)) == directory_key
    except ValueError:
        return False


def _process_lock_for(state_file: Path) -> threading.Lock:
    key = _normalized_path(state_file)
    with _PROCESS_LOCKS_GUARD:
        return _PROCESS_LOCKS.setdefault(key, threading.Lock())


def _acquire_advisory_lock(stream: Any) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        return

    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_EX)


def _release_advisory_lock(stream: Any) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def _advisory_state_lock(lock_file: Path) -> Iterator[None]:
    stream: Any | None = None
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        stream = lock_file.open("a+b")
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        _acquire_advisory_lock(stream)
    except (AttributeError, ImportError, OSError, ValueError) as error:
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
        raise ReviewStateError("cannot lock review state") from error

    body_failed = False
    try:
        yield
    except BaseException:
        body_failed = True
        raise
    finally:
        release_error: BaseException | None = None
        try:
            _release_advisory_lock(stream)
        except (AttributeError, ImportError, OSError, ValueError) as error:
            release_error = error
        try:
            stream.close()
        except OSError as error:
            if release_error is None:
                release_error = error
        if release_error is not None and not body_failed:
            raise ReviewStateError("cannot unlock review state") from release_error


@contextmanager
def _state_write_lock(state_file: Path) -> Iterator[None]:
    process_lock = _process_lock_for(state_file)
    try:
        process_lock.acquire()
    except (RuntimeError, OSError) as error:
        raise ReviewStateError("cannot lock review state") from error
    try:
        with _advisory_state_lock(_state_lock_path(state_file)):
            yield
    finally:
        process_lock.release()


def _empty_state(config_sha256: str) -> dict[str, Any]:
    return {
        "schema_version": _STATE_SCHEMA_VERSION,
        "config_sha256": config_sha256,
        "revision": 0,
        "decisions": {"visuals": {}},
        "history": [],
    }


def _load_state(
    state_file: Path,
    config_sha256: str,
) -> tuple[dict[str, Any], bool, str | None]:
    try:
        state_bytes = state_file.read_bytes()
    except FileNotFoundError:
        return _empty_state(config_sha256), False, None
    except OSError as error:
        detail = error.strerror or error.__class__.__name__
        raise ReviewStateError(f"cannot read state: {detail}") from error

    state = _decode_json(state_bytes, "state")
    schema_version = state.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != _STATE_SCHEMA_VERSION:
        raise ReviewStateError("state schema_version must be 1")
    if state.get("config_sha256") != config_sha256:
        raise ReviewStateError("state config_sha256 does not match config")

    revision = state.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ReviewStateError("state revision must be a non-negative integer")

    raw_decisions = state.get("decisions", {})
    if not isinstance(raw_decisions, dict):
        raise ReviewStateError("state decisions must be an object")
    decisions = copy.deepcopy(raw_decisions)
    raw_visuals = decisions.get("visuals", {})
    if not isinstance(raw_visuals, dict):
        raise ReviewStateError("state decisions.visuals must be an object")
    for candidate_id, decision in raw_visuals.items():
        if not isinstance(candidate_id, str) or not candidate_id:
            raise ReviewStateError("state visual decision key must be a non-empty ID")
        if not isinstance(decision, dict):
            raise ReviewStateError(
                f"state visual decision {candidate_id} must be an object"
            )
    decisions["visuals"] = copy.deepcopy(raw_visuals)

    if "pages" in decisions:
        raw_pages = decisions["pages"]
        if not isinstance(raw_pages, dict):
            raise ReviewStateError("state decisions.pages must be an object")
        for page_key, decision in raw_pages.items():
            if not isinstance(page_key, str) or not page_key:
                raise ReviewStateError(
                    "state page decision key must be a non-empty page key"
                )
            if not isinstance(decision, dict):
                raise ReviewStateError(
                    f"state page decision {page_key} must be an object"
                )
        decisions["pages"] = copy.deepcopy(raw_pages)

    if "manual_visuals" in decisions:
        raw_manual_visuals = decisions["manual_visuals"]
        if not isinstance(raw_manual_visuals, dict):
            raise ReviewStateError("state decisions.manual_visuals must be an object")
        for visual_id, decision in raw_manual_visuals.items():
            if not isinstance(visual_id, str) or not visual_id:
                raise ReviewStateError(
                    "state manual visual decision key must be a non-empty ID"
                )
            if not isinstance(decision, dict):
                raise ReviewStateError(
                    f"state manual visual decision {visual_id} must be an object"
                )
        decisions["manual_visuals"] = copy.deepcopy(raw_manual_visuals)

    raw_history = state.get("history", [])
    if not isinstance(raw_history, list):
        raise ReviewStateError("state history must be a list")
    history: list[dict[str, Any]] = []
    for index, item in enumerate(raw_history):
        if not isinstance(item, dict) or set(item) != {"kind", "key", "before"}:
            raise ReviewStateError(
                f"state history item {index} must contain only kind, key and before"
            )
        kind = item["kind"]
        key = item["key"]
        before = item["before"]
        if not isinstance(kind, str) or not kind:
            raise ReviewStateError(f"state history item {index} kind is invalid")
        if not isinstance(key, str) or not key:
            raise ReviewStateError(f"state history item {index} key is invalid")
        if before is not None and not isinstance(before, dict):
            raise ReviewStateError(f"state history item {index} before is invalid")
        history.append(copy.deepcopy(item))

    normalized = copy.deepcopy(state)
    normalized["schema_version"] = _STATE_SCHEMA_VERSION
    normalized["config_sha256"] = config_sha256
    normalized["revision"] = revision
    normalized["decisions"] = decisions
    normalized["history"] = history
    return normalized, True, hashlib.sha256(state_bytes).hexdigest()


def _write_state_atomic(state_file: Path, state: Mapping[str, Any]) -> str:
    try:
        payload = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
        payload_bytes = payload.encode("utf-8")
        state_file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{state_file.name}.",
            suffix=".tmp",
            dir=str(state_file.parent),
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, state_file)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
        return hashlib.sha256(payload_bytes).hexdigest()
    except (OSError, TypeError, ValueError, UnicodeError) as error:
        raise ReviewStateError("cannot write state") from error


def _write_export_atomic(
    destination: Path,
    config: Mapping[str, Any],
    *,
    overwrite: bool,
) -> None:
    try:
        payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=str(destination.parent),
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if overwrite:
                os.replace(temporary_name, destination)
            else:
                os.link(temporary_name, destination)
                os.unlink(temporary_name)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
    except FileExistsError as error:
        raise ReviewStateError("export destination already exists") from error
    except (OSError, TypeError, ValueError, UnicodeError) as error:
        raise ReviewStateError("cannot write export") from error


class Review:
    """Read evidence and persist review decisions for one book."""

    def __init__(
        self,
        *,
        pages: Mapping[int, Mapping[str, Any]],
        visual_candidates: tuple[Mapping[str, Any], ...],
        configured_visuals: tuple[Mapping[str, Any], ...],
        structure_candidates: tuple[Mapping[str, Any], ...],
        ocr_findings: tuple[Mapping[str, Any], ...],
        configured_articles: tuple[Mapping[str, Any], ...],
        configured_text_checks: tuple[Any, ...],
        global_text_checks: tuple[Any, ...],
        configured_forbidden_text: tuple[str, ...],
        config: Mapping[str, Any],
        config_file: Path,
        work_dir: Path,
        config_sha256: str,
        protected_paths: Mapping[Path, str],
        state_file: Path,
        state_exists: bool,
        state_sha256: str | None,
        state: Mapping[str, Any],
    ) -> None:
        self._pages = dict(pages)
        self._visual_candidates = visual_candidates
        self._configured_visuals = tuple(
            copy.deepcopy(visual) for visual in configured_visuals
        )
        self._structure_candidates = structure_candidates
        self._ocr_findings = ocr_findings
        self._configured_articles = tuple(
            copy.deepcopy(article) for article in configured_articles
        )
        self._configured_text_checks = tuple(
            copy.deepcopy(check) for check in configured_text_checks
        )
        self._global_text_checks = tuple(
            copy.deepcopy(check) for check in global_text_checks
        )
        self._configured_forbidden_text = tuple(configured_forbidden_text)
        self._config_snapshot = copy.deepcopy(dict(config))
        self._visual_candidates_by_id = {
            str(candidate["candidate_id"]): candidate
            for candidate in visual_candidates
        }
        self._structure_candidates_by_id = {
            str(candidate["candidate_id"]): candidate
            for candidate in structure_candidates
        }
        self._ocr_findings_by_id = {
            str(
                finding.get("finding_id")
                if isinstance(finding.get("finding_id"), str)
                and finding.get("finding_id")
                else finding.get("id")
            ): finding
            for finding in ocr_findings
        }
        self._configured_visuals_by_id = {
            str(visual["id"]): visual for visual in self._configured_visuals
        }
        self._geometry_pages = {
            page: {
                "pdf_width": page_data["width"],
                "pdf_height": page_data["height"],
            }
            for page, page_data in self._pages.items()
        }

        visual_candidates_by_page: dict[int, list[Mapping[str, Any]]] = {}
        for candidate in sorted(
            self._visual_candidates,
            key=lambda value: str(value["candidate_id"]),
        ):
            visual_candidates_by_page.setdefault(int(candidate["page"]), []).append(
                candidate
            )
        self._visual_candidates_by_page = {
            page: tuple(items) for page, items in visual_candidates_by_page.items()
        }

        configured_visuals_by_page: dict[int, list[Mapping[str, Any]]] = {}
        for visual in sorted(
            self._configured_visuals,
            key=lambda value: str(value["id"]),
        ):
            configured_visuals_by_page.setdefault(int(visual["page"]), []).append(
                visual
            )
        self._configured_visuals_by_page = {
            page: tuple(items) for page, items in configured_visuals_by_page.items()
        }

        structure_candidates_by_page: dict[int, list[Mapping[str, Any]]] = {}
        for candidate in sorted(
            self._structure_candidates,
            key=lambda value: str(value["candidate_id"]),
        ):
            for page in candidate.get("source_pages", []):
                structure_candidates_by_page.setdefault(int(page), []).append(candidate)
        self._structure_candidates_by_page = {
            page: tuple(items) for page, items in structure_candidates_by_page.items()
        }

        configured_articles_by_page: dict[int, list[Mapping[str, Any]]] = {}
        for article in self._configured_articles:
            configured_articles_by_page.setdefault(
                int(article["start_page"]), []
            ).append(article)
        self._configured_articles_by_page = {
            page: tuple(items) for page, items in configured_articles_by_page.items()
        }

        ocr_findings_by_page: dict[int, list[Mapping[str, Any]]] = {}
        for finding in sorted(
            self._ocr_findings,
            key=lambda value: str(
                value.get("finding_id")
                if isinstance(value.get("finding_id"), str)
                and value.get("finding_id")
                else value.get("id")
            ),
        ):
            ocr_findings_by_page.setdefault(int(finding["page"]), []).append(finding)
        self._ocr_findings_by_page = {
            page: tuple(items) for page, items in ocr_findings_by_page.items()
        }

        configured_text_checks_by_page: dict[int, list[Any]] = {}
        for check in self._configured_text_checks:
            if isinstance(check, Mapping) and "page" in check:
                configured_text_checks_by_page.setdefault(
                    int(check["page"]), []
                ).append(check)
        self._configured_text_checks_by_page = {
            page: tuple(items)
            for page, items in configured_text_checks_by_page.items()
        }
        self._config_file = config_file
        self._work_dir = work_dir
        self._config_sha256 = config_sha256
        self._protected_paths = dict(protected_paths)
        self._state_file = state_file
        self._expected_state_exists = state_exists
        self._expected_state_sha256 = state_sha256
        self._state = copy.deepcopy(state)

    @property
    def can_undo(self) -> bool:
        """Whether the current review state contains an undoable decision."""
        return bool(self._state["history"])

    @classmethod
    def open(
        cls,
        config: str | Path,
        state: str | Path | None = None,
        *,
        state_path: str | Path | None = None,
    ) -> Review:
        if state is not None and state_path is not None:
            raise ReviewStateError("state and state_path cannot both be provided")
        try:
            config_file = Path(config).resolve()
        except TypeError as error:
            raise ReviewStateError("config must be a path") from error

        try:
            config_bytes = config_file.read_bytes()
        except OSError as error:
            detail = error.strerror or error.__class__.__name__
            raise ReviewStateError(f"cannot read config: {detail}") from error
        config_sha256 = hashlib.sha256(config_bytes).hexdigest()
        try:
            config_data = json.loads(config_bytes.decode("utf-8"))
        except UnicodeError as error:
            raise ReviewStateError("cannot decode config as UTF-8") from error
        except json.JSONDecodeError as error:
            raise ReviewStateError(
                f"invalid JSON in config at line {error.lineno}, column {error.colno}"
            ) from error
        if not isinstance(config_data, dict):
            raise ReviewStateError("config root must be an object")

        manifest_path, manifest = _read_required_json(
            config_data,
            "manifest",
            config_file.parent,
        )
        inspection_path, inspection = _read_required_json(
            config_data,
            "inspection",
            config_file.parent,
        )
        work_dir = _resolve_path(
            manifest_path.parent,
            manifest.get("work_dir", "."),
            "manifest.work_dir",
        )
        pages = cls._load_pages(manifest, manifest_path.parent)

        state_file = _state_path(
            config_file,
            state if state is not None else state_path,
        )
        protected = _protected_paths(
            config_file,
            config_data,
            manifest_path,
            manifest,
            inspection_path,
            work_dir,
        )
        protected_label = protected.get(state_file)
        if protected_label is not None:
            raise ReviewStateError(f"state path collides with protected {protected_label}")
        lock_protected_label = protected.get(_state_lock_path(state_file))
        if lock_protected_label is not None:
            raise ReviewStateError(
                f"review state lock path collides with protected {lock_protected_label}"
            )

        visual_candidates = cls._load_visual_candidates(inspection, pages)
        configured_visuals = cls._load_configured_visuals(
            config_data,
            pages,
            visual_candidates,
        )
        configured_articles = cls._load_configured_articles(config_data, pages)
        (
            configured_text_checks,
            global_text_checks,
            configured_forbidden_text,
        ) = cls._load_configured_checks(config_data, pages)
        state_data, state_exists, state_sha256 = _load_state(
            state_file,
            config_sha256,
        )
        structure_report = _read_optional_report(
            work_dir / "review" / "structure-suggestions.json",
            "structure report",
        )
        ocr_report = _read_optional_report(
            work_dir / "review" / "ocr-quality.json",
            "OCR report",
        )
        structure_candidates = cls._load_structure_candidates(structure_report, pages)
        ocr_findings = cls._load_ocr_findings(ocr_report, pages)
        review = cls(
            pages=pages,
            visual_candidates=visual_candidates,
            configured_visuals=configured_visuals,
            structure_candidates=structure_candidates,
            ocr_findings=ocr_findings,
            configured_articles=configured_articles,
            configured_text_checks=configured_text_checks,
            global_text_checks=global_text_checks,
            configured_forbidden_text=configured_forbidden_text,
            config=config_data,
            config_file=config_file,
            work_dir=work_dir,
            config_sha256=config_sha256,
            protected_paths=protected,
            state_file=state_file,
            state_exists=state_exists,
            state_sha256=state_sha256,
            state=state_data,
        )
        review._validate_persisted_state()
        return review

    @staticmethod
    def _load_pages(
        manifest: Mapping[str, Any],
        manifest_dir: Path,
    ) -> dict[int, dict[str, Any]]:
        raw_pages = manifest.get("pages")
        if not isinstance(raw_pages, list):
            raise ReviewStateError("manifest.pages must be a list")
        pages: dict[int, dict[str, Any]] = {}
        for index, raw_page in enumerate(raw_pages):
            if not isinstance(raw_page, dict):
                raise ReviewStateError(f"manifest page {index} must be an object")
            number = _page_number(raw_page.get("page"), f"manifest page {index}")
            if number in pages:
                raise ReviewStateError(f"duplicate page number {number}")
            width = _dimension(
                raw_page.get("pdf_width", raw_page.get("width")), number, "width"
            )
            height = _dimension(
                raw_page.get("pdf_height", raw_page.get("height")), number, "height"
            )
            image_value = raw_page.get("image", raw_page.get("image_path"))
            image_path = _resolve_path(manifest_dir, image_value, f"page {number} image")
            pages[number] = {
                "number": number,
                "width": width,
                "height": height,
                "image_path": str(image_path),
            }
        return pages

    @staticmethod
    def _load_visual_candidates(
        inspection: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
    ) -> tuple[Mapping[str, Any], ...]:
        raw_candidates = inspection.get("visual_candidates", [])
        if not isinstance(raw_candidates, list):
            raise ReviewStateError("inspection.visual_candidates must be a list")
        candidates: list[Mapping[str, Any]] = []
        seen_ids: set[str] = set()
        for index, candidate in enumerate(raw_candidates):
            if not isinstance(candidate, dict):
                raise ReviewStateError(f"visual candidate {index} must be an object")
            candidate_id = _candidate_id(candidate, f"visual candidate {index}")
            if candidate_id in seen_ids:
                raise ReviewStateError(f"duplicate visual candidate ID: {candidate_id}")
            seen_ids.add(candidate_id)
            page = _page_number(candidate.get("page"), f"visual candidate {candidate_id} page")
            if page not in pages:
                raise ReviewStateError(
                    f"visual candidate {candidate_id} references missing page {page}"
                )
            candidates.append(copy.deepcopy(candidate))
        return tuple(candidates)

    @staticmethod
    def _load_configured_visuals(
        config: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
        visual_candidates: tuple[Mapping[str, Any], ...],
    ) -> tuple[Mapping[str, Any], ...]:
        raw_visuals = config.get("visuals", [])
        if not isinstance(raw_visuals, list):
            raise ReviewStateError("config.visuals must be a list")

        candidates_by_id = {
            str(candidate["candidate_id"]): candidate
            for candidate in visual_candidates
        }
        visuals: list[Mapping[str, Any]] = []
        seen_visual_ids: set[str] = set()
        seen_candidate_ids: set[str] = set()
        for index, visual in enumerate(raw_visuals):
            if not isinstance(visual, dict):
                raise ReviewStateError(f"configured visual {index} must be an object")

            visual_id = visual.get("id")
            if not isinstance(visual_id, str) or not visual_id.strip():
                raise ReviewStateError(
                    f"configured visual {index} must have a non-empty id"
                )
            if visual_id in seen_visual_ids:
                raise ReviewStateError(f"duplicate configured visual ID: {visual_id}")
            seen_visual_ids.add(visual_id)

            page = _page_number(
                visual.get("page"),
                f"configured visual {visual_id} page",
            )
            if page not in pages:
                raise ReviewStateError(
                    f"configured visual {visual_id} references missing page {page}"
                )

            if "candidate_id" in visual:
                candidate_id = visual["candidate_id"]
                if not isinstance(candidate_id, str) or not candidate_id.strip():
                    raise ReviewStateError(
                        f"configured visual {visual_id} candidate_id must be a non-empty string"
                    )
                if candidate_id in seen_candidate_ids:
                    raise ReviewStateError(
                        f"duplicate configured visual candidate_id: {candidate_id}"
                    )
                seen_candidate_ids.add(candidate_id)
                candidate = candidates_by_id.get(candidate_id)
                if candidate is not None and candidate.get("page") != page:
                    raise ReviewStateError(
                        f"configured visual {visual_id} page must match candidate page"
                    )

            visuals.append(copy.deepcopy(visual))
        return tuple(visuals)

    @staticmethod
    def _load_structure_candidates(
        report: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
    ) -> tuple[Mapping[str, Any], ...]:
        raw_candidates = report.get("candidates", report.get("structure_candidates", []))
        if not isinstance(raw_candidates, list):
            raise ReviewStateError("structure report candidates must be a list")
        candidates: list[Mapping[str, Any]] = []
        seen_ids: set[str] = set()
        for index, candidate in enumerate(raw_candidates):
            if not isinstance(candidate, dict):
                raise ReviewStateError(f"structure candidate {index} must be an object")
            candidate_id = _candidate_id(candidate, f"structure candidate {index}")
            if candidate_id in seen_ids:
                raise ReviewStateError(f"duplicate structure candidate ID: {candidate_id}")
            seen_ids.add(candidate_id)
            source_pages = candidate.get("source_pages", [])
            if not isinstance(source_pages, list):
                raise ReviewStateError(
                    f"structure candidate {candidate_id} source_pages must be a list"
                )
            for page_value in source_pages:
                page = _page_number(
                    page_value,
                    f"structure candidate {candidate_id} source page",
                )
                if page not in pages:
                    raise ReviewStateError(
                        f"structure candidate {candidate_id} references missing page {page}"
                    )
            candidates.append(copy.deepcopy(candidate))
        return tuple(candidates)

    @staticmethod
    def _load_ocr_findings(
        report: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
    ) -> tuple[Mapping[str, Any], ...]:
        raw_findings = report.get("findings", report.get("ocr_findings", []))
        if not isinstance(raw_findings, list):
            raise ReviewStateError("OCR report findings must be a list")
        findings: list[Mapping[str, Any]] = []
        seen_ids: set[str] = set()
        for index, finding in enumerate(raw_findings):
            if not isinstance(finding, dict):
                raise ReviewStateError(f"OCR finding {index} must be an object")
            finding_id = finding.get("finding_id")
            if not isinstance(finding_id, str) or not finding_id:
                finding_id = finding.get("id")
            if not isinstance(finding_id, str) or not finding_id:
                raise ReviewStateError(
                    f"OCR finding {index} must have a non-empty finding_id or id"
                )
            if finding_id in seen_ids:
                raise ReviewStateError(f"duplicate OCR finding ID: {finding_id}")
            seen_ids.add(finding_id)
            page = _page_number(finding.get("page"), f"OCR finding {finding_id} page")
            if page not in pages:
                raise ReviewStateError(
                    f"OCR finding {finding_id} references missing page {page}"
                )
            findings.append(copy.deepcopy(finding))
        return tuple(findings)

    @staticmethod
    def _load_configured_articles(
        config: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
    ) -> tuple[Mapping[str, Any], ...]:
        raw_articles = config.get("articles", [])
        if not isinstance(raw_articles, list):
            raise ReviewStateError("config.articles must be a list")
        articles: list[Mapping[str, Any]] = []
        for index, article in enumerate(raw_articles):
            if not isinstance(article, dict):
                raise ReviewStateError(f"configured article {index} must be an object")
            start_page = _page_number(
                article.get("start_page"),
                f"configured article {index} start_page",
            )
            if start_page not in pages:
                raise ReviewStateError(
                    f"configured article {index} references missing page {start_page}"
                )
            articles.append(copy.deepcopy(article))
        return tuple(
            sorted(
                articles,
                key=lambda article: (
                    int(article["start_page"]),
                    _stable_value_key(article),
                ),
            )
        )

    @staticmethod
    def _load_configured_checks(
        config: Mapping[str, Any],
        pages: Mapping[int, Mapping[str, Any]],
    ) -> tuple[tuple[Any, ...], tuple[Any, ...], tuple[str, ...]]:
        raw_text_checks = config.get("text_checks", [])
        if not isinstance(raw_text_checks, list):
            raise ReviewStateError("config.text_checks must be a list")
        configured_text_checks: list[Any] = []
        global_text_checks: list[Any] = []
        for index, check in enumerate(raw_text_checks):
            if isinstance(check, dict) and "page" in check:
                page = _page_number(
                    check.get("page"),
                    f"configured text check {index} page",
                )
                if page not in pages:
                    raise ReviewStateError(
                        f"configured text check {index} references missing page {page}"
                    )
                configured_text_checks.append(copy.deepcopy(check))
            elif isinstance(check, (str, dict)):
                global_text_checks.append(copy.deepcopy(check))
            else:
                raise ReviewStateError(
                    f"configured text check {index} must be a string or object"
                )

        raw_forbidden_text = config.get("forbidden_text", [])
        if not isinstance(raw_forbidden_text, list):
            raise ReviewStateError("config.forbidden_text must be a list")
        forbidden_text: list[str] = []
        for index, value in enumerate(raw_forbidden_text):
            if not isinstance(value, str) or not value.strip():
                raise ReviewStateError(
                    f"configured forbidden text {index} must be a non-empty string"
                )
            forbidden_text.append(value)

        return (
            tuple(sorted(configured_text_checks, key=_stable_value_key)),
            tuple(sorted(global_text_checks, key=_stable_value_key)),
            tuple(sorted(forbidden_text)),
        )

    def _validate_visual(
        self,
        candidate_id: str,
        candidate: Mapping[str, Any],
        raw_visual: Any,
        *,
        inject_candidate_id: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(raw_visual, Mapping):
            raise ReviewStateError(f"visual decision {candidate_id} must include a visual object")
        visual = copy.deepcopy(dict(raw_visual))
        required = (
            "id",
            "kind",
            "page",
            "caption",
            "crop",
            "text_exclusion_boxes",
            "anchor_y",
        )
        missing = [field for field in required if field not in visual]
        if missing:
            raise ReviewStateError(
                f"visual decision {candidate_id} is missing {missing[0]}"
            )
        if "candidate_id" not in visual:
            if not inject_candidate_id:
                raise ReviewStateError(
                    f"visual decision {candidate_id} must include candidate_id"
                )
            visual["candidate_id"] = candidate_id
        elif visual["candidate_id"] != candidate_id:
            raise ReviewStateError(
                f"visual decision {candidate_id} candidate_id must match candidate ID"
            )
        if visual.get("enabled") is not True:
            raise ReviewStateError(
                f"visual decision {candidate_id} must be an enabled v2 visual"
            )
        candidate_page = candidate["page"]
        if visual.get("page") != candidate_page:
            raise ReviewStateError(
                f"visual decision {candidate_id} page must match candidate page"
            )

        try:
            normalize_visuals(
                {"schema_version": 2, "visuals": [visual]},
                self._geometry_pages,
            )
        except GeometryConfigError as error:
            raise ReviewStateError(str(error)) from error
        return visual

    def _stale_candidate_marker(self, visual_id: str) -> str | None:
        configured = self._configured_visuals_by_id.get(visual_id)
        if configured is None:
            return None
        candidate_id = configured.get("candidate_id")
        if (
            isinstance(candidate_id, str)
            and candidate_id
            and candidate_id not in self._visual_candidates_by_id
        ):
            return candidate_id
        return None

    def _validate_manual_visual(
        self,
        visual_id: str,
        raw_visual: Any,
    ) -> dict[str, Any]:
        if not isinstance(raw_visual, Mapping):
            raise ReviewStateError(
                f"manual visual {visual_id} must include a visual object"
            )
        visual = copy.deepcopy(dict(raw_visual))
        required = (
            "id",
            "enabled",
            "kind",
            "page",
            "caption",
            "crop",
            "text_exclusion_boxes",
            "anchor_y",
        )
        missing = [field for field in required if field not in visual]
        if missing:
            raise ReviewStateError(
                f"manual visual {visual_id} is missing {missing[0]}"
            )
        stale_candidate_id = self._stale_candidate_marker(visual_id)
        if stale_candidate_id is None:
            if "candidate_id" in visual:
                raise ReviewStateError(
                    f"manual visual {visual_id} must not include candidate_id"
                )
        else:
            if visual.get("candidate_id", stale_candidate_id) != stale_candidate_id:
                raise ReviewStateError(
                    f"manual visual {visual_id} candidate_id must match its stale candidate marker"
                )
            configured = self._configured_visuals_by_id[visual_id]
            merged = copy.deepcopy(dict(configured))
            merged.update(visual)
            if "text_exclusion_boxes" in visual:
                merged.pop("region", None)
            visual = merged
        if visual.get("id") != visual_id:
            raise ReviewStateError(
                f"manual visual {visual_id} visual id must match visual_id"
            )
        if visual.get("enabled") is not True:
            raise ReviewStateError(
                f"manual visual {visual_id} must be an enabled v2 visual"
            )
        page = _page_number(visual.get("page"), f"manual visual {visual_id} page")
        if page not in self._pages:
            raise ReviewStateError(
                f"manual visual {visual_id} references missing page {page}"
            )

        try:
            normalize_visuals(
                {"schema_version": 2, "visuals": [visual]},
                self._geometry_pages,
            )
        except GeometryConfigError as error:
            raise ReviewStateError(str(error)) from error
        return visual

    def _validate_decision(
        self,
        candidate_id: str,
        decision: Any,
        *,
        persisted: bool,
    ) -> None:
        if not isinstance(decision, Mapping):
            raise ReviewStateError(
                f"visual decision {candidate_id} must be an object"
            )

        decision_type = decision.get("decision")
        if decision_type == "ignore":
            reason = decision.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"visual candidate {candidate_id} ignore requires a non-empty reason"
                )
            return

        if decision_type == "accept":
            candidate = self._visual_candidates_by_id[candidate_id]
            self._validate_visual(
                candidate_id,
                candidate,
                decision.get("visual"),
                inject_candidate_id=not persisted,
            )
            return

        raise ReviewStateError(
            f"visual candidate {candidate_id} decision must be accept or ignore"
        )

    def _validate_manual_decision(
        self,
        visual_id: str,
        decision: Any,
    ) -> None:
        if not isinstance(decision, Mapping):
            raise ReviewStateError(
                f"manual visual decision {visual_id} must be an object"
            )
        decision_type = decision.get("decision")
        page = _page_number(
            decision.get("page"),
            f"manual visual decision {visual_id} page",
        )
        if page not in self._pages:
            raise ReviewStateError(
                f"manual visual decision {visual_id} references missing page {page}"
            )
        if decision_type == "upsert":
            visual = self._validate_manual_visual(visual_id, decision.get("visual"))
            if visual.get("page") != page:
                raise ReviewStateError(
                    f"manual visual decision {visual_id} page must match visual page"
                )
            return
        if decision_type == "remove":
            reason = decision.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"manual visual {visual_id} remove requires a non-empty reason"
                )
            return
        raise ReviewStateError(
            f"manual visual {visual_id} decision must be upsert or remove"
        )

    @staticmethod
    def _validate_structure_change(
        candidate_id: str,
        raw_change: Any,
    ) -> dict[str, Any]:
        if not isinstance(raw_change, Mapping):
            raise ReviewStateError(
                f"structure candidate {candidate_id} proposed_change must be an object"
            )
        change = copy.deepcopy(dict(raw_change))
        for field_name in ("field", "operation"):
            value = change.get(field_name)
            if not isinstance(value, str) or not value.strip():
                raise ReviewStateError(
                    f"structure candidate {candidate_id} proposed_change {field_name} must be a non-empty string"
                )
        if "value" not in change:
            raise ReviewStateError(
                f"structure candidate {candidate_id} proposed_change must contain value"
            )
        return change

    def _validate_structure_decision(
        self,
        candidate_id: str,
        decision: Any,
        *,
        persisted: bool,
    ) -> None:
        if not isinstance(decision, Mapping):
            raise ReviewStateError(
                f"structure decision {candidate_id} must be an object"
            )

        decision_type = decision.get("decision")
        if decision_type == "ignore":
            reason = decision.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"structure candidate {candidate_id} ignore requires a non-empty reason"
                )
            return

        if decision_type == "accept":
            candidate = self._structure_candidates_by_id[candidate_id]
            current_change = self._validate_structure_change(
                candidate_id,
                candidate.get("proposed_change"),
            )
            if persisted:
                persisted_change = self._validate_structure_change(
                    candidate_id,
                    decision.get("change"),
                )
                for field_name in ("field", "operation"):
                    if persisted_change[field_name] != current_change[field_name]:
                        raise ReviewStateError(
                            f"structure candidate {candidate_id} persisted change {field_name} does not match current proposal"
                        )
            return

        raise ReviewStateError(
            f"structure candidate {candidate_id} decision must be accept or ignore"
        )

    def _validate_page_article(
        self,
        page: int,
        raw_article: Any,
    ) -> dict[str, Any]:
        if not isinstance(raw_article, Mapping):
            raise ReviewStateError("page chapter upsert must include an article object")
        article = copy.deepcopy(dict(raw_article))
        title = article.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ReviewStateError("page chapter article title must be non-empty")

        start_page = _page_number(
            article.get("start_page"),
            "page chapter article start_page",
        )
        if start_page != page:
            raise ReviewStateError(
                "page chapter article start_page must match review page"
            )

        if "end_page" in article:
            end_page = _page_number(
                article.get("end_page"),
                "page chapter article end_page",
            )
            if end_page not in self._pages:
                raise ReviewStateError(
                    f"page chapter article references missing end page {end_page}"
                )
            if end_page < start_page:
                raise ReviewStateError(
                    "page chapter article end_page must not precede start_page"
                )

        if "date" in article and not isinstance(article.get("date"), str):
            raise ReviewStateError("page chapter article date must be a string")
        if "strip_opening" in article and not isinstance(
            article.get("strip_opening"), bool
        ):
            raise ReviewStateError(
                "page chapter article strip_opening must be a boolean"
            )
        return article

    def _validate_page_snapshot(
        self,
        page: int,
        raw_snapshot: Any,
        *,
        persisted: bool,
    ) -> dict[str, Any]:
        if not isinstance(raw_snapshot, Mapping):
            raise ReviewStateError("page review value must be an object")
        unknown = set(raw_snapshot) - set(_PAGE_SNAPSHOT_NAMES)
        if unknown:
            raise ReviewStateError(
                f"page review value contains unsupported category {next(iter(unknown))}"
            )
        if not raw_snapshot:
            raise ReviewStateError("page review value must contain a category")

        snapshot: dict[str, Any] = {}
        for category in _PAGE_SNAPSHOT_NAMES:
            if category not in raw_snapshot:
                continue
            section = raw_snapshot[category]
            if category == "chapter":
                if not isinstance(section, Mapping):
                    raise ReviewStateError("page chapter snapshot must be an object")
                normalized = copy.deepcopy(dict(section))
                decision = normalized.get("decision")
                if decision == "upsert":
                    if set(normalized) != {"decision", "article"}:
                        raise ReviewStateError(
                            "page chapter upsert only allows decision and article"
                        )
                    normalized["article"] = self._validate_page_article(
                        page,
                        normalized.get("article"),
                    )
                elif decision == "remove":
                    if set(normalized) != {"decision", "reason"}:
                        raise ReviewStateError(
                            "page chapter remove only allows decision and reason"
                        )
                    reason = normalized.get("reason")
                    if not isinstance(reason, str) or not reason.strip():
                        raise ReviewStateError(
                            "page chapter remove requires a non-empty reason"
                        )
                else:
                    raise ReviewStateError(
                        "page chapter decision must be upsert or remove"
                    )
                snapshot[category] = normalized
                continue

            if not isinstance(section, Mapping):
                raise ReviewStateError(
                    f"page {category} snapshot must be an object"
                )
            normalized = copy.deepcopy(dict(section))
            list_name = {
                "ocr": "finding_ids",
                "body": "text_checks",
                "leakage": "forbidden_text",
            }[category]
            if set(normalized) != {"status", "evidence", list_name}:
                raise ReviewStateError(
                    f"page {category} snapshot contains unsupported fields"
                )
            status = normalized.get("status")
            if not isinstance(status, str) or status not in _PAGE_STATUSES:
                raise ReviewStateError(
                    f"page {category} status must be pending, pass or review"
                )
            evidence = normalized.get("evidence")
            if not isinstance(evidence, str):
                raise ReviewStateError(f"page {category} evidence must be a string")
            if status in {"pass", "review"} and not evidence.strip():
                raise ReviewStateError(
                    f"page {category} {status} requires non-empty evidence"
                )

            normalized[list_name] = _normalized_string_list(
                normalized.get(list_name),
                f"page {category} {list_name}",
            )
            if category == "ocr":
                for finding_id in normalized[list_name]:
                    finding = self._ocr_findings_by_id.get(finding_id)
                    if finding is None:
                        if not persisted:
                            raise ReviewStateError(
                                f"OCR finding {finding_id} does not exist"
                            )
                        continue
                    finding_page = finding.get("page")
                    if finding_page != page:
                        raise ReviewStateError(
                            f"OCR finding {finding_id} belongs to page {finding_page}"
                        )
            snapshot[category] = normalized
        return snapshot

    def _validate_page_decision(
        self,
        page: int,
        decision: Any,
        *,
        persisted: bool,
    ) -> dict[str, Any]:
        if not isinstance(decision, Mapping):
            raise ReviewStateError(
                f"page decision {page} must be an object"
            )
        if set(decision) != {"decision", "page", "value"}:
            raise ReviewStateError(
                f"page decision {page} must contain only decision, page and value"
            )
        if decision.get("decision") != "review":
            raise ReviewStateError(
                f"page decision {page} decision must be review"
            )
        decision_page = _page_number(
            decision.get("page"),
            f"page decision {page} page",
        )
        if decision_page != page:
            raise ReviewStateError(
                f"page decision {page} page must match its key"
            )
        normalized = copy.deepcopy(dict(decision))
        normalized["value"] = self._validate_page_snapshot(
            page,
            normalized.get("value"),
            persisted=persisted,
        )
        return normalized

    @staticmethod
    def _latest_manual_upsert_before(
        visual_id: str,
        history: Iterable[Mapping[str, Any]],
    ) -> Mapping[str, Any] | None:
        entries = list(history)
        for entry in reversed(entries):
            if entry.get("kind") != "manual-visual" or entry.get("key") != visual_id:
                continue
            before = entry.get("before")
            if isinstance(before, Mapping) and before.get("decision") == "upsert":
                return before
        return None

    def _manual_remove_page(
        self,
        visual_id: str,
        history: Iterable[Mapping[str, Any]] = (),
        current: Mapping[str, Any] | None = None,
    ) -> int:
        configured = self._configured_visuals_by_id.get(visual_id)
        if (
            configured is not None
            and "candidate_id" in configured
            and self._stale_candidate_marker(visual_id) is None
        ):
            raise ReviewStateError(
                f"manual visual {visual_id} cannot edit a candidate-linked visual"
            )

        if isinstance(current, Mapping) and current.get("decision") == "upsert":
            page = current.get("page")
        else:
            previous_upsert = self._latest_manual_upsert_before(visual_id, history)
            if previous_upsert is not None:
                page = previous_upsert.get("page")
            elif configured is not None:
                page = configured.get("page")
            else:
                raise ReviewStateError(
                    f"manual visual {visual_id} remove target does not exist"
                )
        page = _page_number(page, f"manual visual {visual_id} page")
        if page not in self._pages:
            raise ReviewStateError(
                f"manual visual {visual_id} references missing page {page}"
            )
        return page

    def _validate_manual_target(
        self,
        visual_id: str,
        decision: Mapping[str, Any],
        history: Iterable[Mapping[str, Any]] = (),
        current: Mapping[str, Any] | None = None,
    ) -> None:
        configured = self._configured_visuals_by_id.get(visual_id)
        if (
            configured is not None
            and "candidate_id" in configured
            and self._stale_candidate_marker(visual_id) is None
        ):
            raise ReviewStateError(
                f"manual visual {visual_id} cannot edit a candidate-linked visual"
            )
        if decision.get("decision") == "remove":
            page = self._manual_remove_page(visual_id, history, current)
            if "page" in decision and decision.get("page") != page:
                raise ReviewStateError(
                    f"manual visual {visual_id} remove page does not match target"
                )

    def _ensure_unique_visual_ids(
        self,
        visuals: Mapping[str, Any],
        manual_visuals: Mapping[str, Any] | None = None,
    ) -> None:
        owners: dict[str, tuple[str, str | None]] = {
            str(visual["id"]): (
                "configured",
                visual.get("candidate_id")
                if isinstance(visual.get("candidate_id"), str)
                else None,
            )
            for visual in self._configured_visuals
        }
        for candidate_id, decision in visuals.items():
            if not isinstance(decision, Mapping) or decision.get("decision") != "accept":
                continue
            visual = decision.get("visual")
            if not isinstance(visual, Mapping):
                continue
            visual_id = visual.get("id")
            if not isinstance(visual_id, str):
                continue
            previous = owners.get(visual_id)
            if previous is not None:
                if previous[0] == "configured" and previous[1] == candidate_id:
                    continue
                raise ReviewStateError(
                    f"visual id {visual_id} is reused by candidate {candidate_id}"
                )
            owners[visual_id] = ("candidate", candidate_id)

        for manual_id, decision in (manual_visuals or {}).items():
            if not isinstance(decision, Mapping) or decision.get("decision") != "upsert":
                continue
            visual = decision.get("visual")
            if not isinstance(visual, Mapping):
                continue
            visual_id = visual.get("id")
            if not isinstance(visual_id, str):
                continue
            previous = owners.get(visual_id)
            if previous is not None:
                if previous[0] == "configured" and (
                    previous[1] is None
                    or self._stale_candidate_marker(manual_id) == previous[1]
                ):
                    continue
                raise ReviewStateError(
                    f"visual id {visual_id} is reused by manual visual {manual_id}"
                )
            owners[visual_id] = ("manual", manual_id)

    def _validate_persisted_state(self) -> None:
        visuals = self._state["decisions"]["visuals"]
        for candidate_id, decision in visuals.items():
            if candidate_id not in self._visual_candidates_by_id:
                raise ReviewStateError(
                    f"state visual decision key {candidate_id} is not a current visual candidate"
                )
            self._validate_decision(candidate_id, decision, persisted=True)

        manual_visuals = self._state["decisions"].get("manual_visuals", {})
        if not isinstance(manual_visuals, Mapping):
            raise ReviewStateError("state decisions.manual_visuals must be an object")
        for visual_id, decision in manual_visuals.items():
            if not isinstance(visual_id, str) or not visual_id.strip():
                raise ReviewStateError(
                    "state manual visual decision key must be a non-empty ID"
                )
            self._validate_manual_decision(visual_id, decision)
            self._validate_manual_target(
                visual_id,
                decision,
                self._state["history"],
                manual_visuals.get(visual_id),
            )

        structure = self._state["decisions"].get("structure", {})
        if not isinstance(structure, Mapping):
            raise ReviewStateError("state decisions.structure must be an object")
        for candidate_id, decision in structure.items():
            if not isinstance(candidate_id, str) or not candidate_id:
                raise ReviewStateError(
                    "state structure decision key must be a non-empty ID"
                )
            if candidate_id not in self._structure_candidates_by_id:
                raise ReviewStateError(
                    f"state structure decision key {candidate_id} is not a current structure candidate"
                )
            self._validate_structure_decision(
                candidate_id,
                decision,
                persisted=True,
            )

        pages = self._state["decisions"].get("pages", {})
        if not isinstance(pages, Mapping):
            raise ReviewStateError("state decisions.pages must be an object")
        normalized_pages: dict[str, dict[str, Any]] = {}
        for page_key, decision in pages.items():
            page, canonical_key = _canonical_page_key(
                page_key,
                "state page decision key",
            )
            if page not in self._pages:
                raise ReviewStateError(
                    f"state page decision references missing page {page}"
                )
            normalized_pages[canonical_key] = self._validate_page_decision(
                page,
                decision,
                persisted=True,
            )
        if "pages" in self._state["decisions"]:
            self._state["decisions"]["pages"] = {
                key: normalized_pages[key] for key in sorted(normalized_pages)
            }

        self._ensure_unique_visual_ids(visuals, manual_visuals)

        for index, entry in enumerate(self._state["history"]):
            if entry["kind"] == "visual":
                candidate_id = entry["key"]
                if candidate_id not in self._visual_candidates_by_id:
                    raise ReviewStateError(
                        f"state history item {index} key is not a current visual candidate"
                    )
                before = entry["before"]
                if before is not None:
                    self._validate_decision(candidate_id, before, persisted=True)
                continue
            if entry["kind"] == "structure":
                candidate_id = entry["key"]
                if candidate_id not in self._structure_candidates_by_id:
                    raise ReviewStateError(
                        f"state history item {index} key is not a current structure candidate"
                    )
                before = entry["before"]
                if before is not None:
                    self._validate_structure_decision(
                        candidate_id,
                        before,
                        persisted=True,
                    )
                continue
            if entry["kind"] == "page":
                page, _canonical_key = _canonical_page_key(
                    entry["key"],
                    f"state history item {index} key",
                )
                if page not in self._pages:
                    raise ReviewStateError(
                        f"state history item {index} references missing page {page}"
                    )
                before = entry["before"]
                if before is not None:
                    entry["before"] = self._validate_page_decision(
                        page,
                        before,
                        persisted=True,
                    )
                continue
            if entry["kind"] != "manual-visual":
                raise ReviewStateError(f"state history item {index} kind is unsupported")
            visual_id = entry["key"]
            configured = self._configured_visuals_by_id.get(visual_id)
            if (
                configured is not None
                and "candidate_id" in configured
                and self._stale_candidate_marker(visual_id) is None
            ):
                raise ReviewStateError(
                    f"state history item {index} key is candidate-linked"
                )
            before = entry["before"]
            if before is not None:
                self._validate_manual_decision(visual_id, before)
                self._validate_manual_target(
                    visual_id,
                    before,
                    self._state["history"][:index],
                )

    def _assert_write_base(self) -> None:
        config_exists, config_sha256 = _file_fingerprint(self._config_file, "config")
        if not config_exists or config_sha256 != self._config_sha256:
            raise ReviewStateError("config changed during review session")

        state_exists, state_sha256 = _file_fingerprint(self._state_file, "review state")
        if (
            state_exists != self._expected_state_exists
            or state_sha256 != self._expected_state_sha256
        ):
            raise ReviewStateError("review state changed during review session")

    def _persist_state(self, state: Mapping[str, Any]) -> None:
        with _state_write_lock(self._state_file):
            self._assert_write_base()
            state_sha256 = _write_state_atomic(self._state_file, state)
        self._state = copy.deepcopy(state)
        self._expected_state_exists = True
        self._expected_state_sha256 = state_sha256

    @staticmethod
    def _export_schema_version(config: Mapping[str, Any]) -> int:
        schema_version = config.get("schema_version")
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version not in _CONFIG_SCHEMA_VERSIONS
        ):
            raise ReviewStateError("config schema_version must be 1 or 2")
        return schema_version

    @staticmethod
    def _export_ignored_ids(
        config: Mapping[str, Any],
        field_name: str,
    ) -> list[str]:
        raw_values = config.get(field_name, [])
        if not isinstance(raw_values, list):
            raise ReviewStateError(f"config.{field_name} must be a string list")
        values: list[str] = []
        seen: set[str] = set()
        for index, value in enumerate(raw_values):
            if not isinstance(value, str) or not value.strip():
                raise ReviewStateError(
                    f"config.{field_name}[{index}] must be a non-empty string"
                )
            if value not in seen:
                seen.add(value)
                values.append(value)
        return values

    @staticmethod
    def _export_coordinate(
        value: Any,
        label: str,
    ) -> int | float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ReviewStateError(f"{label} must be a number")
        if not math.isfinite(value) or value < 0:
            raise ReviewStateError(f"{label} must be non-negative and finite")
        return value

    def _migrate_v1_visuals(self, config: dict[str, Any]) -> None:
        raw_visuals = config.get("visuals", [])
        if not isinstance(raw_visuals, list):
            raise ReviewStateError("config.visuals must be a list")

        for index, raw_visual in enumerate(raw_visuals):
            if not isinstance(raw_visual, dict):
                raise ReviewStateError(f"v1 visual {index} must be an object")
            if "region" not in raw_visual:
                continue
            if "text_exclusion_boxes" in raw_visual or "anchor_y" in raw_visual:
                raise ReviewStateError(
                    f"v1 visual {index} cannot combine region with v2 geometry"
                )

            caption = raw_visual.get("caption")
            if not isinstance(caption, str) or not caption.strip():
                raise ReviewStateError(
                    f"v1 visual {index} requires a non-empty caption for upgrade"
                )
            page = _page_number(raw_visual.get("page"), f"v1 visual {index} page")
            page_data = self._pages.get(page)
            if page_data is None:
                raise ReviewStateError(
                    f"v1 visual {index} references missing page {page}"
                )
            region = raw_visual.get("region")
            if not isinstance(region, list) or len(region) != 2:
                raise ReviewStateError(
                    f"v1 visual {index} region must contain top and bottom"
                )
            top = self._export_coordinate(
                region[0],
                f"v1 visual {index} region top",
            )
            bottom = self._export_coordinate(
                region[1],
                f"v1 visual {index} region bottom",
            )
            if bottom <= top or bottom > page_data["height"]:
                raise ReviewStateError(
                    f"v1 visual {index} region must be within page bounds"
                )
            raw_visual["text_exclusion_boxes"] = [
                [0, top, page_data["width"], bottom]
            ]
            raw_visual["anchor_y"] = top
            del raw_visual["region"]

        config["schema_version"] = 2

    def _export_visual_decisions(self, config: dict[str, Any]) -> None:
        decisions = self._state["decisions"]
        visual_decisions = decisions["visuals"]
        manual_decisions = decisions.get("manual_visuals", {})
        if not visual_decisions and not manual_decisions:
            return
        if not isinstance(visual_decisions, Mapping):
            raise ReviewStateError("state decisions.visuals must be an object")
        if not isinstance(manual_decisions, Mapping):
            raise ReviewStateError("state decisions.manual_visuals must be an object")

        raw_visuals = config.get("visuals", [])
        if not isinstance(raw_visuals, list):
            raise ReviewStateError("config.visuals must be a list")
        visuals = [copy.deepcopy(visual) for visual in raw_visuals]
        additions: list[tuple[str, str, dict[str, Any]]] = []
        had_visuals = "visuals" in config

        ignored_values = self._export_ignored_ids(
            config,
            "ignored_visual_candidates",
        )
        ignored = set(ignored_values)

        for candidate_id in sorted(visual_decisions):
            decision = visual_decisions[candidate_id]
            if not isinstance(decision, Mapping):
                raise ReviewStateError(
                    f"visual decision {candidate_id} must be an object"
                )
            decision_type = decision.get("decision")
            if decision_type == "ignore":
                visuals = [
                    visual
                    for visual in visuals
                    if not (
                        isinstance(visual, Mapping)
                        and visual.get("candidate_id") == candidate_id
                    )
                ]
                ignored.add(candidate_id)
                continue
            if decision_type != "accept":
                raise ReviewStateError(
                    f"visual candidate {candidate_id} decision must be accept or ignore"
                )
            visual = decision.get("visual")
            if not isinstance(visual, Mapping):
                raise ReviewStateError(
                    f"visual decision {candidate_id} must include a visual object"
                )
            exported_visual = copy.deepcopy(dict(visual))
            matching_index = next(
                (
                    index
                    for index, configured in enumerate(visuals)
                    if isinstance(configured, Mapping)
                    and configured.get("candidate_id") == candidate_id
                ),
                None,
            )
            if matching_index is None:
                additions.append((str(exported_visual["id"]), candidate_id, exported_visual))
            else:
                merged = copy.deepcopy(visuals[matching_index])
                if not isinstance(merged, dict):
                    raise ReviewStateError(
                        f"configured visual for candidate {candidate_id} must be an object"
                    )
                merged.update(exported_visual)
                if "text_exclusion_boxes" in exported_visual:
                    merged.pop("region", None)
                visuals[matching_index] = merged
            ignored.discard(candidate_id)

        for visual_id in sorted(manual_decisions):
            decision = manual_decisions[visual_id]
            if not isinstance(decision, Mapping):
                raise ReviewStateError(
                    f"manual visual decision {visual_id} must be an object"
                )
            decision_type = decision.get("decision")
            if decision_type == "remove":
                visuals = [
                    visual
                    for visual in visuals
                    if not (
                        isinstance(visual, Mapping)
                        and visual.get("id") == visual_id
                    )
                ]
                continue
            if decision_type != "upsert":
                raise ReviewStateError(
                    f"manual visual {visual_id} decision must be upsert or remove"
                )
            visual = decision.get("visual")
            if not isinstance(visual, Mapping):
                raise ReviewStateError(
                    f"manual visual {visual_id} must include a visual object"
                )
            exported_visual = copy.deepcopy(dict(visual))
            matching_index = next(
                (
                    index
                    for index, configured in enumerate(visuals)
                    if isinstance(configured, Mapping)
                    and configured.get("id") == visual_id
                ),
                None,
            )
            if matching_index is None:
                additions.append((str(exported_visual["id"]), visual_id, exported_visual))
            else:
                merged = copy.deepcopy(visuals[matching_index])
                if not isinstance(merged, dict):
                    raise ReviewStateError(
                        f"configured visual {visual_id} must be an object"
                    )
                merged.update(exported_visual)
                if "text_exclusion_boxes" in exported_visual:
                    merged.pop("region", None)
                visuals[matching_index] = merged

        additions.sort(key=lambda item: (item[0], item[1]))
        visuals.extend(visual for _visual_id, _source_id, visual in additions)
        has_visual_decision = any(
            isinstance(decision, Mapping)
            and decision.get("decision") in {"accept", "ignore"}
            for decision in visual_decisions.values()
        )
        has_manual_decision = any(
            isinstance(decision, Mapping)
            and decision.get("decision") in {"upsert", "remove"}
            for decision in manual_decisions.values()
        )
        if had_visuals or has_visual_decision or has_manual_decision:
            config["visuals"] = visuals

        ordered_ignored = [
            candidate_id
            for candidate_id in ignored_values
            if candidate_id in ignored
        ]
        ordered_ignored.extend(
            candidate_id
            for candidate_id in sorted(ignored)
            if candidate_id not in ordered_ignored
        )
        if "ignored_visual_candidates" in config or ignored != set(ignored_values):
            config["ignored_visual_candidates"] = ordered_ignored

    def _export_page_list(
        self,
        field_name: str,
        value: Any,
    ) -> list[int]:
        if not isinstance(value, list):
            raise ReviewStateError(f"structure field {field_name} must be a list")
        normalized: list[int] = []
        for index, item in enumerate(value):
            if isinstance(item, bool) or not isinstance(item, int):
                raise ReviewStateError(
                    f"structure field {field_name}[{index}] must be an integer"
                )
            if item not in self._pages:
                raise ReviewStateError(
                    f"structure field {field_name} references missing page {item}"
                )
            normalized.append(item)
        return normalized

    @staticmethod
    def _export_string_list(
        field_name: str,
        value: Any,
    ) -> list[str]:
        if not isinstance(value, list):
            raise ReviewStateError(f"structure field {field_name} must be a list")
        normalized: list[str] = []
        for index, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                raise ReviewStateError(
                    f"structure field {field_name}[{index}] must be a non-empty string"
                )
            normalized.append(item)
        return normalized

    @staticmethod
    def _page_text_check_key(value: Any) -> tuple[int, str] | None:
        if not isinstance(value, Mapping):
            return None
        page = value.get("page")
        contains = value.get("contains")
        if (
            isinstance(page, bool)
            or not isinstance(page, int)
            or not isinstance(contains, str)
        ):
            return None
        return page, contains

    @classmethod
    def _dedupe_page_text_checks(cls, values: list[Any]) -> list[Any]:
        result: list[Any] = []
        positions: dict[tuple[int, str], int] = {}
        for value in values:
            key = cls._page_text_check_key(value)
            if key is None or key not in positions:
                if key is not None:
                    positions[key] = len(result)
                result.append(value)
                continue

            position = positions[key]
            existing = result[position]
            if isinstance(existing, dict) and isinstance(value, Mapping):
                merged = copy.deepcopy(existing)
                for field_name, field_value in value.items():
                    if field_name not in merged:
                        merged[field_name] = copy.deepcopy(field_value)
                result[position] = merged
        return result

    def _finalize_export_articles(self, config: dict[str, Any]) -> None:
        if "articles" not in config:
            return
        articles = config["articles"]
        if not isinstance(articles, list):
            raise ReviewStateError("config.articles must be a list")
        seen: set[int] = set()
        for index, article in enumerate(articles):
            if not isinstance(article, Mapping):
                raise ReviewStateError(
                    f"config article {index} must be an object"
                )
            start_page = _page_number(
                article.get("start_page"),
                f"config article {index} start_page",
            )
            if start_page in seen:
                raise ReviewStateError(
                    f"duplicate article start_page {start_page}"
                )
            seen.add(start_page)
        config["articles"] = sorted(
            articles,
            key=lambda article: article["start_page"],
        )

    def _validate_export_visual_geometry(self, config: Mapping[str, Any]) -> None:
        try:
            normalize_visuals(config, self._geometry_pages)
        except GeometryConfigError as error:
            raise ReviewStateError(str(error)) from error

    def _validate_export_structure_change(
        self,
        candidate_id: str,
        change: Mapping[str, Any],
    ) -> dict[str, Any]:
        normalized = self._validate_structure_change(candidate_id, change)
        field_name = normalized["field"]
        operation = normalized["operation"]
        if operation not in _STRUCTURE_OPERATIONS:
            raise ReviewStateError(
                f"structure candidate {candidate_id} operation must be set, add or upsert"
            )
        if field_name not in _STRUCTURE_FIELDS:
            raise ReviewStateError(
                f"structure candidate {candidate_id} field is unsupported"
            )

        value = normalized["value"]
        if operation == "set":
            if field_name == "page_offset":
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ReviewStateError(
                        f"structure field {field_name} must be an integer"
                    )
            elif field_name == "skip_pages":
                self._export_page_list(field_name, value)
            elif field_name in {"running_headers", "footer_patterns"}:
                self._export_string_list(field_name, value)
            else:
                if not isinstance(value, list):
                    raise ReviewStateError(
                        f"structure field {field_name} must be a list"
                    )
                for index, article in enumerate(value):
                    if not isinstance(article, Mapping):
                        raise ReviewStateError(
                            f"structure field {field_name}[{index}] must be an article object"
                        )
                    start_page = _page_number(
                        article.get("start_page"),
                        f"structure article {index} start_page",
                    )
                    self._validate_page_article(start_page, article)
            return normalized

        if operation == "add":
            if field_name == "page_offset" or field_name == "articles":
                raise ReviewStateError(
                    f"structure field {field_name} does not support add"
                )
            if field_name == "skip_pages":
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ReviewStateError(
                        f"structure field {field_name} add value must be an integer"
                    )
                self._export_page_list(field_name, [value])
            elif not isinstance(value, str) or not value.strip():
                raise ReviewStateError(
                    f"structure field {field_name} add value must be a non-empty string"
                )
            return normalized

        if field_name != "articles" or not isinstance(value, Mapping):
            raise ReviewStateError(
                f"structure candidate {candidate_id} upsert must target an article"
            )
        start_page = _page_number(
            value.get("start_page"),
            f"structure candidate {candidate_id} article start_page",
        )
        normalized["value"] = self._validate_page_article(start_page, value)
        return normalized

    @staticmethod
    def _structure_changes_conflict(
        previous: Mapping[str, Any],
        current: Mapping[str, Any],
    ) -> bool:
        previous_operation = previous["operation"]
        current_operation = current["operation"]
        if previous_operation == "add" and current_operation == "add":
            return False
        if previous_operation == "upsert" and current_operation == "upsert":
            previous_value = previous["value"]
            current_value = current["value"]
            if not isinstance(previous_value, Mapping) or not isinstance(
                current_value, Mapping
            ):
                return True
            if previous_value.get("start_page") != current_value.get("start_page"):
                return False
            return previous_value != current_value
        if previous_operation == "set" and current_operation == "set":
            return previous["value"] != current["value"]
        return True

    def _apply_export_structure_change(
        self,
        config: dict[str, Any],
        change: Mapping[str, Any],
    ) -> None:
        field_name = change["field"]
        operation = change["operation"]
        value = copy.deepcopy(change["value"])

        if operation == "set":
            config[field_name] = value
            return

        if operation == "add":
            current = config.get(field_name, [])
            if not isinstance(current, list):
                raise ReviewStateError(f"structure field {field_name} must be a list")
            if value not in current:
                current.append(value)
            config[field_name] = current
            return

        articles = config.get("articles", [])
        if not isinstance(articles, list):
            raise ReviewStateError("config.articles must be a list")
        start_page = value["start_page"]
        matching = [
            index
            for index, article in enumerate(articles)
            if isinstance(article, Mapping) and article.get("start_page") == start_page
        ]
        if len(matching) > 1:
            raise ReviewStateError(
                f"structure article start_page {start_page} is not unique"
            )
        if matching:
            index = matching[0]
            original = articles[index]
            if not isinstance(original, dict):
                raise ReviewStateError(
                    f"config article start_page {start_page} must be an object"
                )
            merged = copy.deepcopy(original)
            merged.update(value)
            articles[index] = merged
        else:
            articles.append(value)
        config["articles"] = articles

    def _export_structure_decisions(self, config: dict[str, Any]) -> None:
        decisions = self._state["decisions"].get("structure", {})
        if not decisions:
            return
        if not isinstance(decisions, Mapping):
            raise ReviewStateError("state decisions.structure must be an object")

        ignored_values = self._export_ignored_ids(
            config,
            "ignored_structure_candidates",
        )
        ignored = set(ignored_values)
        accepted: list[dict[str, Any]] = []
        by_field: dict[str, list[dict[str, Any]]] = {}
        for candidate_id in sorted(decisions):
            decision = decisions[candidate_id]
            if not isinstance(decision, Mapping):
                raise ReviewStateError(
                    f"structure decision {candidate_id} must be an object"
                )
            decision_type = decision.get("decision")
            if decision_type == "ignore":
                ignored.add(candidate_id)
                continue
            if decision_type != "accept":
                raise ReviewStateError(
                    f"structure candidate {candidate_id} decision must be accept or ignore"
                )
            change = self._validate_export_structure_change(
                candidate_id,
                decision.get("change"),
            )
            for previous in by_field.setdefault(change["field"], []):
                if self._structure_changes_conflict(previous, change):
                    raise ReviewStateError(
                        f"conflicting structure decisions for field {change['field']}"
                    )
            by_field[change["field"]].append(change)
            accepted.append(change)
            ignored.discard(candidate_id)

        for change in accepted:
            self._apply_export_structure_change(config, change)

        ordered_ignored = [
            candidate_id
            for candidate_id in ignored_values
            if candidate_id in ignored
        ]
        ordered_ignored.extend(
            candidate_id
            for candidate_id in sorted(ignored)
            if candidate_id not in ordered_ignored
        )
        if "ignored_structure_candidates" in config or ignored != set(ignored_values):
            config["ignored_structure_candidates"] = ordered_ignored

    def _export_page_decisions(self, config: dict[str, Any]) -> None:
        decisions = self._state["decisions"].get("pages", {})
        if not decisions:
            return
        if not isinstance(decisions, Mapping):
            raise ReviewStateError("state decisions.pages must be an object")

        has_articles = "articles" in config
        has_text_checks = "text_checks" in config
        has_forbidden_text = "forbidden_text" in config
        articles = config.get("articles", [])
        text_checks = config.get("text_checks", [])
        forbidden_text = config.get("forbidden_text", [])
        if has_articles and not isinstance(articles, list):
            raise ReviewStateError("config.articles must be a list")
        if has_text_checks and not isinstance(text_checks, list):
            raise ReviewStateError("config.text_checks must be a list")
        if has_forbidden_text and not isinstance(forbidden_text, list):
            raise ReviewStateError("config.forbidden_text must be a list")
        text_check_keys: set[tuple[int, str]] = set()
        for check in text_checks:
            key = self._page_text_check_key(check)
            if key is not None:
                text_check_keys.add(key)
        text_checks_changed = False

        for page_key in sorted(decisions, key=lambda value: int(value)):
            page, _canonical_key = _canonical_page_key(
                page_key,
                "state page decision key",
            )
            decision = self._validate_page_decision(
                page,
                decisions[page_key],
                persisted=True,
            )
            value = decision["value"]

            chapter = value.get("chapter")
            if chapter is not None:
                if chapter["decision"] == "remove":
                    if has_articles:
                        articles[:] = [
                            article
                            for article in articles
                            if not (
                                isinstance(article, Mapping)
                                and article.get("start_page") == page
                            )
                        ]
                else:
                    if not has_articles:
                        articles = []
                        has_articles = True
                    article = copy.deepcopy(chapter["article"])
                    matching = [
                        index
                        for index, configured in enumerate(articles)
                        if isinstance(configured, Mapping)
                        and configured.get("start_page") == page
                    ]
                    if len(matching) > 1:
                        raise ReviewStateError(
                            f"page chapter start_page {page} is not unique"
                        )
                    if matching:
                        original = articles[matching[0]]
                        if not isinstance(original, dict):
                            raise ReviewStateError(
                                f"config article start_page {page} must be an object"
                            )
                        merged = copy.deepcopy(original)
                        merged.update(article)
                        articles[matching[0]] = merged
                    else:
                        articles.append(article)

            body = value.get("body")
            if body is not None and body["text_checks"]:
                if not has_text_checks:
                    text_checks = []
                    has_text_checks = True
                for text in body["text_checks"]:
                    key = (page, text)
                    if key in text_check_keys:
                        continue
                    check = {"page": page, "contains": text}
                    text_checks.append(check)
                    text_check_keys.add(key)
                    text_checks_changed = True

            leakage = value.get("leakage")
            if leakage is not None and leakage["forbidden_text"]:
                if not has_forbidden_text:
                    forbidden_text = []
                    has_forbidden_text = True
                for text in leakage["forbidden_text"]:
                    if text not in forbidden_text:
                        forbidden_text.append(text)

        if has_articles:
            config["articles"] = articles
        if has_text_checks:
            config["text_checks"] = (
                self._dedupe_page_text_checks(text_checks)
                if text_checks_changed
                else text_checks
            )
        if has_forbidden_text:
            config["forbidden_text"] = forbidden_text

    def _build_export_config(self, *, upgrade_v1: bool) -> dict[str, Any]:
        config = copy.deepcopy(self._config_snapshot)
        schema_version = self._export_schema_version(config)
        decisions = self._state["decisions"]
        visual_decisions = decisions["visuals"]
        manual_decisions = decisions.get("manual_visuals", {})
        if schema_version == 1 and (
            any(
                isinstance(decision, Mapping)
                and decision.get("decision") == "accept"
                for decision in visual_decisions.values()
            )
            or any(
                isinstance(decision, Mapping)
                and decision.get("decision") == "upsert"
                for decision in manual_decisions.values()
            )
        ) and not upgrade_v1:
            raise ReviewStateError(
                "v1 export with v2 visual decisions requires upgrade_v1=True"
            )
        self._export_visual_decisions(config)
        if schema_version == 1 and upgrade_v1:
            self._migrate_v1_visuals(config)
            self._validate_export_visual_geometry(config)
        had_articles = "articles" in config
        original_articles = copy.deepcopy(config.get("articles"))
        self._export_structure_decisions(config)
        self._export_page_decisions(config)
        if (
            had_articles != ("articles" in config)
            or original_articles != config.get("articles")
        ):
            self._finalize_export_articles(config)
        return config

    def _validate_export_destination(
        self,
        destination: Path,
        *,
        lexical_destination: Path,
        overwrite: bool,
    ) -> None:
        for directory, label in (
            (self._work_dir / "review", "review audit directory"),
            (self._work_dir / "config-history", "config-history audit directory"),
            (
                self._config_file.parent / "config-history",
                "config-history audit directory",
            ),
        ):
            if _path_is_within(lexical_destination, directory) or _path_is_within(
                destination, directory.resolve()
            ):
                raise ReviewStateError(
                    f"export destination is inside {label}"
                )

        protected = dict(self._protected_paths)
        protected[self._state_file] = "review state"
        protected[_state_lock_path(self._state_file)] = "review state lock"
        destination_keys = {
            _normalized_path(lexical_destination),
            _normalized_path(destination),
        }
        for path, label in protected.items():
            if _normalized_path(path) in destination_keys:
                raise ReviewStateError(
                    f"export destination collides with protected {label}"
                )
        if destination.exists():
            if not overwrite:
                raise ReviewStateError("export destination already exists")
            if destination.is_dir():
                raise ReviewStateError("export destination is a directory")

    def export(
        self,
        destination: str | Path,
        overwrite: bool = False,
        upgrade_v1: bool = False,
    ) -> Path:
        if not isinstance(overwrite, bool):
            raise ReviewStateError("overwrite must be a boolean")
        if not isinstance(upgrade_v1, bool):
            raise ReviewStateError("upgrade_v1 must be a boolean")
        lexical_destination = _normalize_unresolved_path(
            self._config_file.parent,
            destination,
            "destination",
        )
        destination_file = _resolve_path(
            self._config_file.parent,
            destination,
            "destination",
        )

        with _state_write_lock(self._state_file):
            self._assert_write_base()
            self._validate_export_destination(
                destination_file,
                lexical_destination=lexical_destination,
                overwrite=overwrite,
            )
            export_config = self._build_export_config(upgrade_v1=upgrade_v1)
            self._validate_export_destination(
                destination_file,
                lexical_destination=lexical_destination,
                overwrite=overwrite,
            )
            _write_export_atomic(
                destination_file,
                export_config,
                overwrite=overwrite,
            )
        return destination_file

    @staticmethod
    def _summary_candidate_state(
        candidate: Mapping[str, Any],
        decisions: Mapping[str, Any],
        *,
        ignored_ids: frozenset[str],
        enabled_candidate_ids: frozenset[str] = frozenset(),
    ) -> str:
        raw_id = candidate.get("candidate_id")
        candidate_id = (
            raw_id if isinstance(raw_id, str) and raw_id.strip() else None
        )
        if candidate_id is not None and candidate_id in decisions:
            decision = decisions[candidate_id]
            if isinstance(decision, Mapping):
                decision_name = decision.get("decision")
                if decision_name == "ignore":
                    return "ignored"
                if decision_name == "accept":
                    return "accepted"
        status = candidate.get("status")
        if isinstance(status, str):
            status_name = status.casefold()
            if status_name == "ignored":
                return "ignored"
            if status_name in {"configured", "accepted", "confirmed", "done"}:
                return "accepted"
        if candidate_id is not None and candidate_id in ignored_ids:
            return "ignored"
        if candidate_id is not None and candidate_id in enabled_candidate_ids:
            return "accepted"
        return "pending"

    def session_summary(
        self,
        ignored_visual_candidates: frozenset[str] = frozenset(),
        ignored_structure_candidates: frozenset[str] = frozenset(),
    ) -> tuple[list[dict[str, Any]], int, bool]:
        """Compute per-page candidate counts and deduplicated pending total without deepcopy."""
        decisions = self._state.get("decisions", {})
        visual_decisions = decisions.get("visuals", {})
        if not isinstance(visual_decisions, Mapping):
            visual_decisions = {}
        structure_decisions = decisions.get("structure", {})
        if not isinstance(structure_decisions, Mapping):
            structure_decisions = {}

        summaries: list[dict[str, Any]] = []
        pending_keys: set[tuple[str, str, str]] = set()
        for page in sorted(self._pages):
            visual_candidates = self._visual_candidates_by_page.get(page, ())
            structure_candidates = self._structure_candidates_by_page.get(page, ())
            configured_visuals = self._configured_visuals_by_page.get(page, ())
            enabled_candidate_ids = frozenset(
                str(visual["candidate_id"])
                for visual in configured_visuals
                if visual.get("enabled") is True
                and isinstance(visual.get("candidate_id"), str)
                and visual["candidate_id"].strip()
            )
            candidate_count = len(visual_candidates) + len(structure_candidates)
            pending_count = 0
            accepted_count = 0
            ignored_count = 0

            for index, candidate in enumerate(visual_candidates):
                state = self._summary_candidate_state(
                    candidate,
                    visual_decisions,
                    ignored_ids=ignored_visual_candidates,
                    enabled_candidate_ids=enabled_candidate_ids,
                )
                if state == "pending":
                    pending_count += 1
                    raw_id = candidate.get("candidate_id")
                    if isinstance(raw_id, str) and raw_id.strip():
                        pending_keys.add(("visuals", "candidate", raw_id))
                    else:
                        pending_keys.add(("visuals", "anonymous", f"{page}:{index}"))
                elif state == "accepted":
                    accepted_count += 1
                else:
                    ignored_count += 1

            for index, candidate in enumerate(structure_candidates):
                state = self._summary_candidate_state(
                    candidate,
                    structure_decisions,
                    ignored_ids=ignored_structure_candidates,
                )
                if state == "pending":
                    pending_count += 1
                    raw_id = candidate.get("candidate_id")
                    if isinstance(raw_id, str) and raw_id.strip():
                        pending_keys.add(("structure", "candidate", raw_id))
                    else:
                        pending_keys.add(("structure", "anonymous", f"{page}:{index}"))
                elif state == "accepted":
                    accepted_count += 1
                else:
                    ignored_count += 1

            if candidate_count == 0:
                status = "empty"
            elif pending_count:
                status = "pending"
            elif accepted_count:
                status = "accepted"
            elif ignored_count == candidate_count:
                status = "ignored"
            else:
                status = "accepted"
            summaries.append(
                {
                    "number": page,
                    "status": status,
                    "pending_count": pending_count,
                    "candidate_count": candidate_count,
                }
            )
        return summaries, len(pending_keys), self.can_undo

    def read(
        self,
        page: int,
        include: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if isinstance(page, bool) or not isinstance(page, int):
            raise ReviewStateError("page number is invalid")
        if page not in self._pages:
            raise ReviewStateError(f"page {page} does not exist")
        requested = _read_include(include)
        page_view: dict[str, Any] = {
            "page": copy.deepcopy(self._pages[page]),
        }
        if "visuals" in requested:
            page_view["visual_candidates"] = [
                copy.deepcopy(candidate)
                for candidate in self._visual_candidates_by_page.get(page, ())
            ]
            page_view["configured_visuals"] = [
                copy.deepcopy(visual)
                for visual in self._configured_visuals_by_page.get(page, ())
            ]
        if "structure" in requested:
            page_view["structure_candidates"] = [
                copy.deepcopy(candidate)
                for candidate in self._structure_candidates_by_page.get(page, ())
            ]
            page_view["configured_articles"] = [
                copy.deepcopy(article)
                for article in self._configured_articles_by_page.get(page, ())
            ]
        if "ocr" in requested:
            page_view["ocr_findings"] = [
                copy.deepcopy(finding)
                for finding in self._ocr_findings_by_page.get(page, ())
            ]
        if "checks" in requested:
            page_view["configured_text_checks"] = [
                copy.deepcopy(check)
                for check in self._configured_text_checks_by_page.get(page, ())
            ]
            page_view["global_text_checks"] = [
                copy.deepcopy(check) for check in self._global_text_checks
            ]
            page_view["configured_forbidden_text"] = [
                str(value) for value in self._configured_forbidden_text
            ]

        visual_decisions = self._state["decisions"]["visuals"]
        decisions_for_page = {
            candidate_id: copy.deepcopy(visual_decisions[candidate_id])
            for candidate_id in sorted(visual_decisions)
            if candidate_id in self._visual_candidates_by_id
            and self._visual_candidates_by_id[candidate_id].get("page") == page
        }
        decisions_view: dict[str, Any] = {}
        if decisions_for_page:
            decisions_view["visuals"] = decisions_for_page
        manual_visual_decisions = self._state["decisions"].get("manual_visuals", {})
        manual_decisions_for_page = {
            visual_id: copy.deepcopy(manual_visual_decisions[visual_id])
            for visual_id in sorted(manual_visual_decisions)
            if manual_visual_decisions[visual_id].get("page") == page
        }
        if manual_decisions_for_page:
            decisions_view["manual_visuals"] = manual_decisions_for_page
        structure_decisions = self._state["decisions"].get("structure", {})
        structure_decisions_for_page = {
            candidate_id: copy.deepcopy(structure_decisions[candidate_id])
            for candidate_id in sorted(structure_decisions)
            if candidate_id in self._structure_candidates_by_id
            and page in self._structure_candidates_by_id[candidate_id].get(
                "source_pages", []
            )
        }
        if structure_decisions_for_page:
            decisions_view["structure"] = structure_decisions_for_page
        page_decisions = self._state["decisions"].get("pages", {})
        if not isinstance(page_decisions, Mapping):
            raise ReviewStateError("state decisions.pages must be an object")
        page_key = str(page)
        if page_key in page_decisions:
            decisions_view["pages"] = {
                page_key: copy.deepcopy(page_decisions[page_key])
            }
        page_view["decisions"] = decisions_view
        return page_view

    def apply_batch(self, commands: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        if isinstance(commands, (str, bytes, Mapping)):
            raise ReviewStateError("commands must be a non-empty list of objects")
        command_list = list(commands)
        if not command_list:
            raise ReviewStateError("commands must be a non-empty list of objects")

        next_state = copy.deepcopy(self._state)
        results: list[dict[str, Any]] = []
        visuals = next_state["decisions"]["visuals"]
        structure = next_state["decisions"].setdefault("structure", {})

        for command in command_list:
            if not isinstance(command, Mapping):
                raise ReviewStateError("command must be an object")
            command_type = command.get("type")
            if command_type == "structure":
                candidate_id = command.get("candidate_id")
                if not isinstance(candidate_id, str) or not candidate_id:
                    raise ReviewStateError(
                        "structure command must have a non-empty candidate_id"
                    )
                candidate = self._structure_candidates_by_id.get(candidate_id)
                if candidate is None:
                    raise ReviewStateError(
                        f"structure candidate {candidate_id} does not exist"
                    )
                decision_type = command.get("decision")
                if decision_type == "ignore":
                    reason = command.get("reason")
                    if not isinstance(reason, str) or not reason.strip():
                        raise ReviewStateError(
                            f"structure candidate {candidate_id} ignore requires a non-empty reason"
                        )
                    decision: dict[str, Any] = {
                        "decision": "ignore",
                        "reason": reason,
                    }
                elif decision_type == "accept":
                    decision = {
                        "decision": "accept",
                        "change": self._validate_structure_change(
                            candidate_id,
                            candidate.get("proposed_change"),
                        ),
                    }
                else:
                    raise ReviewStateError(
                        f"structure candidate {candidate_id} decision must be accept or ignore"
                    )
                before = (
                    copy.deepcopy(structure.get(candidate_id))
                    if candidate_id in structure
                    else None
                )
                structure[candidate_id] = copy.deepcopy(decision)
                next_state["history"].append(
                    {"kind": "structure", "key": candidate_id, "before": before}
                )
                results.append(copy.deepcopy(decision))
            elif command_type == "visual":
                candidate_id = command.get("candidate_id")
                if not isinstance(candidate_id, str) or not candidate_id:
                    raise ReviewStateError(
                        "visual command must have a non-empty candidate_id"
                    )
                candidate = self._visual_candidates_by_id.get(candidate_id)
                if candidate is None:
                    raise ReviewStateError(
                        f"visual candidate {candidate_id} does not exist"
                    )
                decision_type = command.get("decision")
                if decision_type == "ignore":
                    reason = command.get("reason")
                    if not isinstance(reason, str) or not reason.strip():
                        raise ReviewStateError(
                            f"visual candidate {candidate_id} ignore requires a non-empty reason"
                        )
                    decision = {"decision": "ignore", "reason": reason}
                elif decision_type == "accept":
                    decision = {
                        "decision": "accept",
                        "visual": self._validate_visual(
                            candidate_id,
                            candidate,
                            command.get("visual"),
                        ),
                    }
                else:
                    raise ReviewStateError(
                        f"visual candidate {candidate_id} decision must be accept or ignore"
                    )
                before = (
                    copy.deepcopy(visuals.get(candidate_id))
                    if candidate_id in visuals
                    else None
                )
                visuals[candidate_id] = copy.deepcopy(decision)
                next_state["history"].append(
                    {"kind": "visual", "key": candidate_id, "before": before}
                )
                results.append(copy.deepcopy(decision))
            else:
                raise ReviewStateError(
                    "batch apply only supports structure and visual decisions"
                )

        next_state["revision"] = self._state["revision"] + 1
        self._ensure_unique_visual_ids(
            visuals,
            next_state["decisions"].get("manual_visuals", {}),
        )
        self._persist_state(next_state)
        return results

    def apply(self, command: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(command, Mapping):
            raise ReviewStateError("command must be an object")
        command_type = command.get("type")
        if command_type == "visual":
            return self._apply_visual_command(command)
        if command_type == "manual-visual":
            return self._apply_manual_visual_command(command)
        if command_type == "structure":
            return self._apply_structure_command(command)
        if command_type == "page":
            return self._apply_page_command(command)
        raise ReviewStateError(
            "only visual, manual-visual, structure and page decisions are supported"
        )

    def _apply_visual_command(self, command: Mapping[str, Any]) -> dict[str, Any]:

        candidate_id = command.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id:
            raise ReviewStateError("visual command must have a non-empty candidate_id")
        candidate = self._visual_candidates_by_id.get(candidate_id)
        if candidate is None:
            raise ReviewStateError(f"visual candidate {candidate_id} does not exist")

        decision_type = command.get("decision")
        if decision_type == "ignore":
            reason = command.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"visual candidate {candidate_id} ignore requires a non-empty reason"
                )
            decision: dict[str, Any] = {"decision": "ignore", "reason": reason}
        elif decision_type == "accept":
            decision = {
                "decision": "accept",
                "visual": self._validate_visual(
                    candidate_id,
                    candidate,
                    command.get("visual"),
                ),
            }
        else:
            raise ReviewStateError(
                f"visual candidate {candidate_id} decision must be accept or ignore"
            )

        next_state = copy.deepcopy(self._state)
        visuals = next_state["decisions"]["visuals"]
        before = copy.deepcopy(visuals.get(candidate_id)) if candidate_id in visuals else None
        visuals[candidate_id] = copy.deepcopy(decision)
        next_state["history"].append(
            {"kind": "visual", "key": candidate_id, "before": before}
        )
        next_state["revision"] = self._state["revision"] + 1
        self._ensure_unique_visual_ids(
            visuals,
            next_state["decisions"].get("manual_visuals", {}),
        )
        self._persist_state(next_state)
        return copy.deepcopy(decision)

    def _apply_manual_visual_command(
        self,
        command: Mapping[str, Any],
    ) -> dict[str, Any]:
        visual_id = command.get("visual_id")
        if not isinstance(visual_id, str) or not visual_id.strip():
            raise ReviewStateError(
                "manual-visual command must have a non-empty visual_id"
            )

        current_manual_visuals = self._state["decisions"].get("manual_visuals", {})
        if not isinstance(current_manual_visuals, Mapping):
            raise ReviewStateError("state decisions.manual_visuals must be an object")

        decision_type = command.get("decision")
        if decision_type == "upsert":
            visual = self._validate_manual_visual(visual_id, command.get("visual"))
            decision: dict[str, Any] = {
                "decision": "upsert",
                "page": visual["page"],
                "visual": visual,
            }
            self._validate_manual_target(visual_id, decision)
        elif decision_type == "remove":
            reason = command.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"manual visual {visual_id} remove requires a non-empty reason"
                )
            history = self._state["history"]
            current = current_manual_visuals.get(visual_id)
            self._validate_manual_target(
                visual_id,
                {"decision": "remove"},
                history=history,
                current=current,
            )
            page = self._manual_remove_page(
                visual_id,
                history=history,
                current=current,
            )
            decision = {
                "decision": "remove",
                "page": page,
                "reason": reason,
            }
        else:
            raise ReviewStateError(
                f"manual visual {visual_id} decision must be upsert or remove"
            )

        next_state = copy.deepcopy(self._state)
        manual_visuals = next_state["decisions"].setdefault("manual_visuals", {})
        before = (
            copy.deepcopy(manual_visuals.get(visual_id))
            if visual_id in manual_visuals
            else None
        )
        manual_visuals[visual_id] = copy.deepcopy(decision)
        next_state["history"].append(
            {"kind": "manual-visual", "key": visual_id, "before": before}
        )
        next_state["revision"] = self._state["revision"] + 1
        self._ensure_unique_visual_ids(
            next_state["decisions"]["visuals"],
            manual_visuals,
        )
        self._persist_state(next_state)
        return copy.deepcopy(decision)

    def _apply_structure_command(
        self,
        command: Mapping[str, Any],
    ) -> dict[str, Any]:
        candidate_id = command.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id:
            raise ReviewStateError(
                "structure command must have a non-empty candidate_id"
            )
        candidate = self._structure_candidates_by_id.get(candidate_id)
        if candidate is None:
            raise ReviewStateError(
                f"structure candidate {candidate_id} does not exist"
            )

        decision_type = command.get("decision")
        if decision_type == "ignore":
            reason = command.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ReviewStateError(
                    f"structure candidate {candidate_id} ignore requires a non-empty reason"
                )
            decision: dict[str, Any] = {
                "decision": "ignore",
                "reason": reason,
            }
        elif decision_type == "accept":
            decision = {
                "decision": "accept",
                "change": self._validate_structure_change(
                    candidate_id,
                    candidate.get("proposed_change"),
                ),
            }
        else:
            raise ReviewStateError(
                f"structure candidate {candidate_id} decision must be accept or ignore"
            )

        next_state = copy.deepcopy(self._state)
        structure = next_state["decisions"].setdefault("structure", {})
        before = (
            copy.deepcopy(structure.get(candidate_id))
            if candidate_id in structure
            else None
        )
        structure[candidate_id] = copy.deepcopy(decision)
        next_state["history"].append(
            {"kind": "structure", "key": candidate_id, "before": before}
        )
        next_state["revision"] = self._state["revision"] + 1
        self._persist_state(next_state)
        return copy.deepcopy(decision)

    def _apply_page_command(self, command: Mapping[str, Any]) -> dict[str, Any]:
        page = _page_number(command.get("page"), "page command page")
        if page not in self._pages:
            raise ReviewStateError(f"page {page} does not exist")
        if command.get("decision") != "review":
            raise ReviewStateError("page command decision must be review")
        snapshot = self._validate_page_snapshot(
            page,
            command.get("value"),
            persisted=False,
        )
        decision = {
            "decision": "review",
            "page": page,
            "value": snapshot,
        }

        next_state = copy.deepcopy(self._state)
        pages = next_state["decisions"].setdefault("pages", {})
        if not isinstance(pages, dict):
            raise ReviewStateError("state decisions.pages must be an object")
        key = str(page)
        before = copy.deepcopy(pages.get(key)) if key in pages else None
        pages[key] = copy.deepcopy(decision)
        next_state["history"].append(
            {"kind": "page", "key": key, "before": before}
        )
        next_state["revision"] = self._state["revision"] + 1
        self._persist_state(next_state)
        return copy.deepcopy(decision)

    def undo(self) -> dict[str, Any] | None:
        history = self._state["history"]
        if not history:
            raise ReviewStateError("history is empty")
        entry = history[-1]
        if entry["kind"] not in {"visual", "manual-visual", "structure", "page"}:
            raise ReviewStateError(
                "undo only supports visual, manual-visual, structure and page decisions"
            )

        next_state = copy.deepcopy(self._state)
        key = entry["key"]
        before = copy.deepcopy(entry["before"])
        if entry["kind"] == "visual":
            decisions = next_state["decisions"]["visuals"]
        elif entry["kind"] == "manual-visual":
            decisions = next_state["decisions"].setdefault("manual_visuals", {})
        elif entry["kind"] == "page":
            decisions = next_state["decisions"].setdefault("pages", {})
        else:
            decisions = next_state["decisions"].setdefault("structure", {})
        if before is None:
            decisions.pop(key, None)
        else:
            decisions[key] = copy.deepcopy(before)
        next_state["history"] = history[:-1]
        next_state["revision"] = self._state["revision"] + 1
        self._ensure_unique_visual_ids(
            next_state["decisions"]["visuals"],
            next_state["decisions"].get("manual_visuals", {}),
        )
        self._persist_state(next_state)
        return before

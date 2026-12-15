"""Serve the local scan review UI through a small, loopback-only HTTP API."""

from __future__ import annotations

import argparse
import json
import math
import mimetypes
import re
import socket
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePath
from typing import Any, Callable, Mapping
from urllib.parse import unquote_to_bytes, urlsplit

from review_state import Review, ReviewStateError


LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
PORT_PROBE_LIMIT = 100
MAX_BODY_BYTES = 1024 * 1024
BODY_DRAIN_CHUNK_BYTES = 64 * 1024
BODY_DRAIN_TIMEOUT_SECONDS = 1.0
UNFRAMED_BODY_DRAIN_TIMEOUT_SECONDS = 0.02
REVIEW_INCLUDES = ("visuals", "structure", "ocr", "checks")
SESSION_INCLUDES = ("visuals", "structure")
_DROP = object()
_CONTENT_LENGTH_RE = re.compile(r"(?:0|[1-9][0-9]*)\Z")
_WINDOWS_ABSOLUTE_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z]:[\\/]|\\\\)[^\s\"']*"
)
_POSIX_ABSOLUTE_RE = re.compile(
    r"(?<![A-Za-z0-9_./:\\-])/(?!/|api(?:/|$))(?=[^\s]+)"
)


class ServerConfigError(ValueError):
    """Raised when the service cannot load its startup metadata."""


class RequestError(Exception):
    """An expected request failure with an HTTP response shape."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PageInfo:
    number: int
    width: int | float
    height: int | float
    image_path: Path


@dataclass
class ReviewServerContext:
    config_path: Path
    state_path: Path | None
    title: str
    schema_version: int
    pages: tuple[PageInfo, ...]
    pages_by_number: dict[int, PageInfo]
    ignored_visual_candidates: frozenset[str]
    ignored_structure_candidates: frozenset[str]
    review: Any
    asset_dir: Path
    review_lock: threading.RLock = field(default_factory=threading.RLock)


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ServerConfigError(f"cannot read {label}") from error
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ServerConfigError(f"invalid JSON in {label}") from error
    if not isinstance(value, dict):
        raise ServerConfigError(f"{label} root must be an object")
    return value


def _resolve_reference(base_dir: Path, value: Any, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ServerConfigError(f"{label} must be a non-empty path")
    try:
        path = Path(value)
        return (path if path.is_absolute() else base_dir / path).resolve()
    except (OSError, RuntimeError, TypeError) as error:
        raise ServerConfigError(f"invalid {label}") from error


def _positive_dimension(value: Any, label: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ServerConfigError(f"{label} must be a positive number")
    if not math.isfinite(float(value)) or value <= 0:
        raise ServerConfigError(f"{label} must be a positive number")
    return value


def _string_id_set(value: Any, label: str) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, list):
        raise ServerConfigError(f"{label} must be a list")
    result: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ServerConfigError(f"{label}[{index}] must be a non-empty string")
        result.add(item)
    return frozenset(result)


def _title_from_config(config: Mapping[str, Any], manifest: Mapping[str, Any]) -> str:
    metadata = config.get("metadata")
    if isinstance(metadata, Mapping):
        title = metadata.get("title")
        if isinstance(title, str) and title.strip():
            return title
    for source in (config, manifest):
        title = source.get("title")
        if isinstance(title, str) and title.strip():
            return title
        metadata = source.get("metadata")
        if isinstance(metadata, Mapping):
            title = metadata.get("title")
            if isinstance(title, str) and title.strip():
                return title
    return "Scan review"


def _load_startup_metadata(
    config_path: str | Path,
) -> tuple[
    Path,
    str,
    int,
    tuple[PageInfo, ...],
    frozenset[str],
    frozenset[str],
]:
    try:
        config_file = Path(config_path).resolve()
    except (OSError, RuntimeError, TypeError) as error:
        raise ServerConfigError("config must be a path") from error
    config = _read_json(config_file, "config")

    schema_version = config.get("schema_version")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version <= 0
    ):
        raise ServerConfigError("config schema_version must be a positive integer")

    manifest_path = _resolve_reference(
        config_file.parent,
        config.get("manifest"),
        "config.manifest",
    )
    manifest = _read_json(manifest_path, "manifest")
    raw_pages = manifest.get("pages")
    if not isinstance(raw_pages, list):
        raise ServerConfigError("manifest.pages must be a list")

    pages: dict[int, PageInfo] = {}
    for index, raw_page in enumerate(raw_pages):
        if not isinstance(raw_page, Mapping):
            raise ServerConfigError(f"manifest page {index} must be an object")
        number = raw_page.get("page")
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            raise ServerConfigError(f"manifest page {index} number is invalid")
        if number in pages:
            raise ServerConfigError(f"duplicate manifest page {number}")
        width = _positive_dimension(
            raw_page.get("pdf_width", raw_page.get("width")),
            f"manifest page {number} width",
        )
        height = _positive_dimension(
            raw_page.get("pdf_height", raw_page.get("height")),
            f"manifest page {number} height",
        )
        image_path = _resolve_reference(
            manifest_path.parent,
            raw_page.get("image", raw_page.get("image_path")),
            f"manifest page {number} image",
        )
        pages[number] = PageInfo(number, width, height, image_path)

    ordered_pages = tuple(pages[number] for number in sorted(pages))
    ignored_visual_candidates = _string_id_set(
        config.get("ignored_visual_candidates"),
        "config.ignored_visual_candidates",
    )
    ignored_structure_candidates = _string_id_set(
        config.get("ignored_structure_candidates"),
        "config.ignored_structure_candidates",
    )
    return (
        config_file,
        _title_from_config(config, manifest),
        schema_version,
        ordered_pages,
        ignored_visual_candidates,
        ignored_structure_candidates,
    )


def _normalise_state_path(config_path: Path, state_path: str | Path | None) -> Path | None:
    if state_path is None:
        return None
    try:
        value = Path(state_path)
        return (value if value.is_absolute() else config_path.parent / value).resolve()
    except (OSError, RuntimeError, TypeError) as error:
        raise ServerConfigError("state must be a path") from error


def _open_review(
    review_factory: Callable[..., Any] | None,
    config_path: Path,
    state_path: Path | None,
) -> Any:
    try:
        if review_factory is None:
            return Review.open(config_path, state_path=state_path)
        return review_factory(config_path, state_path=state_path)
    except ReviewStateError:
        raise
    except (OSError, TypeError, ValueError) as error:
        raise ServerConfigError("cannot open review state") from error


class ReviewHTTPServer(ThreadingHTTPServer):
    """Threaded server carrying the immutable startup metadata and Review."""

    allow_reuse_address = False
    daemon_threads = True
    block_on_close = True

    def __init__(self, server_address: tuple[str, int], context: ReviewServerContext) -> None:
        self.context = context
        super().__init__(server_address, ReviewRequestHandler)
        self.base_url = f"http://{LOOPBACK_HOST}:{self.server_port}"


def create_server(
    config_path: str | Path,
    *,
    state_path: str | Path | None = None,
    port: int = 0,
    asset_dir: str | Path | None = None,
    review_factory: Callable[..., Any] | None = None,
    host: str = LOOPBACK_HOST,
) -> ReviewHTTPServer:
    """Create an unstarted loopback server for the given review config.

    ``review_factory`` receives ``(config_path, state_path=...)`` and is intended
    for external HTTP tests or an application-owned Review adapter.
    """

    if host != LOOPBACK_HOST:
        raise ValueError("review server only binds to 127.0.0.1")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")

    (
        config_file,
        title,
        schema_version,
        pages,
        ignored_visual_candidates,
        ignored_structure_candidates,
    ) = _load_startup_metadata(config_path)
    normalised_state_path = _normalise_state_path(config_file, state_path)
    review = _open_review(review_factory, config_file, normalised_state_path)
    if asset_dir is None:
        root = Path(__file__).resolve().parent.parent
        asset_root = root / "assets" / "review-ui"
    else:
        try:
            asset_root = Path(asset_dir).resolve()
        except (OSError, RuntimeError, TypeError) as error:
            raise ServerConfigError("asset directory is invalid") from error

    page_map = {page.number: page for page in pages}
    context = ReviewServerContext(
        config_path=config_file,
        state_path=normalised_state_path,
        title=title,
        schema_version=schema_version,
        pages=pages,
        pages_by_number=page_map,
        ignored_visual_candidates=ignored_visual_candidates,
        ignored_structure_candidates=ignored_structure_candidates,
        review=review,
        asset_dir=asset_root,
    )
    return ReviewHTTPServer((LOOPBACK_HOST, port), context)


def find_server(
    config_path: str | Path,
    *,
    state_path: str | Path | None = None,
    port: int = DEFAULT_PORT,
    asset_dir: str | Path | None = None,
    review_factory: Callable[..., Any] | None = None,
    attempts: int = PORT_PROBE_LIMIT,
) -> ReviewHTTPServer:
    """Bind the first available loopback port in a bounded range."""

    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts <= 0:
        raise ValueError("attempts must be a positive integer")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    candidates = [0] if port == 0 else range(port, min(65536, port + attempts))
    for candidate in candidates:
        try:
            return create_server(
                config_path,
                state_path=state_path,
                port=candidate,
                asset_dir=asset_dir,
                review_factory=review_factory,
            )
        except OSError:
            continue
    raise OSError("no available loopback port")


def _is_path_key(key: str) -> bool:
    normalised = key.casefold().replace("-", "_")
    return (
        normalised == "path"
        or normalised.endswith("_path")
        or normalised.endswith("path")
        or normalised.startswith("path_")
        or normalised in {"filepath", "filename_path"}
    )


def _looks_like_absolute_path(value: str) -> bool:
    if value.startswith("/api/"):
        return False
    return bool(
        _WINDOWS_ABSOLUTE_RE.search(value)
        or _POSIX_ABSOLUTE_RE.search(value)
    )


def _public_value(value: Any) -> Any:
    if isinstance(value, PurePath):
        return _DROP
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for raw_key, raw_value in value.items():
            if isinstance(raw_key, PurePath):
                continue
            key = str(raw_key)
            if _is_path_key(key):
                continue
            safe_value = _public_value(raw_value)
            if safe_value is not _DROP:
                result[key] = safe_value
        return result
    if isinstance(value, (list, tuple)):
        result = []
        for item in value:
            safe_item = _public_value(item)
            if safe_item is not _DROP:
                result.append(safe_item)
        return result
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and _looks_like_absolute_path(value):
            return "[redacted]"
        return value
    return _DROP


def _safe_message(error: BaseException, fallback: str) -> str:
    message = str(error).replace("\r", " ").replace("\n", " ").strip()
    if not message or "traceback" in message.casefold():
        return fallback
    if _looks_like_absolute_path(message) or _WINDOWS_ABSOLUTE_RE.search(message):
        return fallback
    return message[:300]


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


class ReviewRequestHandler(BaseHTTPRequestHandler):
    """HTTP boundary for the local Review application."""

    protocol_version = "HTTP/1.1"
    server_version = "ReviewServer"
    sys_version = ""

    @property
    def context(self) -> ReviewServerContext:
        return self.server.context  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def _dispatch(self, method: str) -> None:
        try:
            self._validate_host()
            self._validate_origin()
            path = self._decode_path()
            if method == "GET":
                self._get(path)
            elif method == "POST":
                self._post(path)
            else:
                raise RequestError(405, "method_not_allowed", "method not allowed")
        except RequestError as error:
            self._send_error(error.status, error.code, error.message)
        except ReviewStateError as error:
            self._send_error(
                422,
                "review_state_error",
                _safe_message(error, "review state rejected the request"),
            )
        except (ServerConfigError, ValueError, TypeError, KeyError) as error:
            self._send_error(
                422,
                "invalid_request",
                _safe_message(error, "request could not be processed"),
            )
        except Exception:
            self._send_error(500, "internal_error", "internal server error")

    def _validate_host(self) -> None:
        host_values = self.headers.get_all("Host") or []
        expected = f"{LOOPBACK_HOST}:{self.server.server_port}"
        if len(host_values) != 1 or host_values[0].strip() != expected:
            raise RequestError(400, "invalid_host", "Host must target the local server")

    def _validate_origin(self) -> None:
        origins = self.headers.get_all("Origin") or []
        if not origins:
            return
        expected = f"http://{LOOPBACK_HOST}:{self.server.server_port}"
        if len(origins) != 1 or origins[0].strip() != expected:
            raise RequestError(403, "origin_not_allowed", "Origin is not allowed")

    def _decode_path(self) -> str:
        try:
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc:
                raise ValueError
            decoded = unquote_to_bytes(parsed.path or "/").decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            raise RequestError(404, "not_found", "resource not found") from None
        if "\x00" in decoded or "\\" in decoded:
            raise RequestError(404, "not_found", "resource not found")
        for _ in range(3):
            try:
                next_path = unquote_to_bytes(decoded).decode("utf-8")
            except UnicodeDecodeError:
                raise RequestError(404, "not_found", "resource not found") from None
            if next_path == decoded:
                break
            decoded = next_path
        if "\\" in decoded or any(part in {".", ".."} for part in decoded.split("/")):
            raise RequestError(404, "not_found", "resource not found")
        return decoded

    def _get(self, path: str) -> None:
        if path == "/api/session":
            self._send_json(self._session(), no_store=True)
            return
        match = re.fullmatch(r"/api/pages/([0-9]+)", path)
        if match:
            self._send_json(self._page(int(match.group(1))), no_store=True)
            return
        match = re.fullmatch(r"/api/pages/([0-9]+)/image", path)
        if match:
            self._send_image(int(match.group(1)))
            return
        if path.startswith("/api/") or path == "/api":
            raise RequestError(404, "not_found", "resource not found")
        self._send_static(path)

    def _post(self, path: str) -> None:
        if path not in {"/api/apply", "/api/apply-batch", "/api/undo", "/api/export"}:
            raise RequestError(404, "not_found", "resource not found")
        payload = self._read_json_body()
        if path == "/api/apply":
            with self.context.review_lock:
                decision = self.context.review.apply(payload)
            self._send_json({"decision": _public_value(decision)})
            return
        if path == "/api/apply-batch":
            commands = payload.get("commands")
            if not isinstance(commands, list) or not commands:
                raise RequestError(
                    400, "invalid_batch", "commands must be a non-empty list"
                )
            with self.context.review_lock:
                apply_batch = getattr(self.context.review, "apply_batch", None)
                if callable(apply_batch):
                    decisions = apply_batch(commands)
                else:
                    decisions = [
                        self.context.review.apply(command) for command in commands
                    ]
            self._send_json({"decisions": _public_value(decisions)})
            return
        if path == "/api/undo":
            with self.context.review_lock:
                restored = self.context.review.undo()
            self._send_json({"restored": _public_value(restored)})
            return

        destination = payload.get("destination")
        if not isinstance(destination, str) or not destination.strip():
            raise RequestError(400, "invalid_destination", "destination must be a non-empty string")
        overwrite = payload.get("overwrite", False)
        upgrade_v1 = payload.get("upgrade_v1", False)
        if not isinstance(overwrite, bool) or not isinstance(upgrade_v1, bool):
            raise RequestError(400, "invalid_export_options", "export options must be boolean")
        with self.context.review_lock:
            export = getattr(self.context.review, "export", None)
            if not callable(export):
                raise RequestError(501, "export_unavailable", "export is unavailable")
            export(destination, overwrite=overwrite, upgrade_v1=upgrade_v1)
        # This is the only response that intentionally echoes the user destination.
        self._send_json({"destination": destination}, no_store=True, sanitize=False)

    def _read_json_body(self) -> dict[str, Any]:
        content_types = self.headers.get_all("Content-Type") or []
        if len(content_types) != 1:
            raise RequestError(415, "unsupported_media_type", "Content-Type must be application/json")
        media_type = content_types[0].split(";", 1)[0].strip().casefold()
        if media_type != "application/json":
            raise RequestError(415, "unsupported_media_type", "Content-Type must be application/json")

        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            self._drain_unframed_request_body()
            raise RequestError(400, "invalid_content_length", "Content-Length is required")
        raw_length = lengths[0].strip()
        if not _CONTENT_LENGTH_RE.fullmatch(raw_length):
            self._drain_unframed_request_body()
            raise RequestError(400, "invalid_content_length", "Content-Length is invalid")
        length = int(raw_length)
        if length > MAX_BODY_BYTES:
            self._drain_request_body(length)
            raise RequestError(413, "body_too_large", "request body is too large")
        body = self.rfile.read(length)
        if len(body) != length:
            raise RequestError(400, "incomplete_body", "request body is incomplete")
        try:
            payload = json.loads(
                body.decode("utf-8"),
                parse_constant=_reject_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            raise RequestError(400, "invalid_json", "request body must be valid JSON") from None
        if not isinstance(payload, dict):
            raise RequestError(400, "invalid_json_root", "JSON root must be an object")
        return payload

    def _drain_unframed_request_body(self) -> None:
        self._drain_request_body(
            MAX_BODY_BYTES + 1,
            timeout_seconds=UNFRAMED_BODY_DRAIN_TIMEOUT_SECONDS,
            read_available=True,
        )

    def _drain_request_body(
        self,
        length: int,
        *,
        timeout_seconds: float = BODY_DRAIN_TIMEOUT_SECONDS,
        read_available: bool = False,
    ) -> None:
        """Consume a rejected body when possible so Windows can close cleanly."""

        connection = self.connection
        deadline = time.monotonic() + timeout_seconds
        previous_timeout = connection.gettimeout()
        remaining = length
        read = self.rfile.read1 if read_available else self.rfile.read
        try:
            while remaining > 0:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
                connection.settimeout(timeout)
                try:
                    chunk = read(min(remaining, BODY_DRAIN_CHUNK_BYTES))
                except (OSError, TimeoutError, socket.timeout):
                    break
                if not chunk:
                    break
                remaining -= len(chunk)
        finally:
            try:
                connection.settimeout(previous_timeout)
            except OSError:
                pass

    def _page_view(self, page: PageInfo) -> dict[str, Any]:
        with self.context.review_lock:
            view = self.context.review.read(page.number, include=REVIEW_INCLUDES)
        if not isinstance(view, Mapping):
            raise ReviewStateError("review page view must be an object")
        safe_view = _public_value(view)
        if not isinstance(safe_view, dict):
            raise ReviewStateError("review page view is not serializable")
        safe_view["page"] = {
            "number": page.number,
            "width": page.width,
            "height": page.height,
            "image_url": f"/api/pages/{page.number}/image",
        }
        return safe_view

    def _page(self, page_number: int) -> dict[str, Any]:
        page = self.context.pages_by_number.get(page_number)
        if page is None:
            raise RequestError(404, "page_not_found", "page not found")
        return self._page_view(page)

    @staticmethod
    def _decision_map(view: Mapping[str, Any], group: str) -> Mapping[str, Any]:
        decisions = view.get("decisions")
        if not isinstance(decisions, Mapping):
            return {}
        selected = decisions.get(group)
        return selected if isinstance(selected, Mapping) else {}

    @staticmethod
    def _candidate_id(candidate: Mapping[str, Any]) -> str | None:
        candidate_id = candidate.get("candidate_id")
        if isinstance(candidate_id, str) and candidate_id.strip():
            return candidate_id
        return None

    @classmethod
    def _candidate_state(
        cls,
        candidate: Mapping[str, Any],
        view: Mapping[str, Any],
        *,
        group: str,
        ignored_ids: frozenset[str],
    ) -> str:
        candidate_id = cls._candidate_id(candidate)
        decisions = cls._decision_map(view, group)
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
        if group == "visuals":
            configured = view.get("configured_visuals", [])
            if isinstance(configured, list) and any(
                isinstance(visual, Mapping)
                and visual.get("enabled") is True
                and candidate_id is not None
                and cls._candidate_id(visual) == candidate_id
                for visual in configured
            ):
                return "accepted"
        return "pending"

    def _pending_candidate_keys(
        self,
        view: Mapping[str, Any],
        *,
        page_number: int,
    ) -> set[tuple[str, str, str]]:
        pending_keys: set[tuple[str, str, str]] = set()
        for group, ignored_ids, view_key in (
            (
                "visuals",
                self.context.ignored_visual_candidates,
                "visual_candidates",
            ),
            (
                "structure",
                self.context.ignored_structure_candidates,
                "structure_candidates",
            ),
        ):
            candidates = view.get(view_key, [])
            if not isinstance(candidates, list):
                continue
            for index, candidate in enumerate(candidates):
                state = (
                    self._candidate_state(
                        candidate,
                        view,
                        group=group,
                        ignored_ids=ignored_ids,
                    )
                    if isinstance(candidate, Mapping)
                    else "pending"
                )
                if state != "pending":
                    continue
                candidate_id = (
                    self._candidate_id(candidate)
                    if isinstance(candidate, Mapping)
                    else None
                )
                if candidate_id is None:
                    pending_keys.add((group, "anonymous", f"{page_number}:{index}"))
                else:
                    pending_keys.add((group, "candidate", candidate_id))
        return pending_keys

    def _page_counts(self, view: Mapping[str, Any]) -> tuple[int, int, int, int]:
        visual_candidates = view.get("visual_candidates", [])
        structure_candidates = view.get("structure_candidates", [])
        if not isinstance(visual_candidates, list):
            visual_candidates = []
        if not isinstance(structure_candidates, list):
            structure_candidates = []
        candidate_count = len(visual_candidates) + len(structure_candidates)
        pending_count = 0
        accepted_count = 0
        ignored_count = 0
        for candidate in visual_candidates:
            state = (
                self._candidate_state(
                    candidate,
                    view,
                    group="visuals",
                    ignored_ids=self.context.ignored_visual_candidates,
                )
                if isinstance(candidate, Mapping)
                else "pending"
            )
            if state == "pending":
                pending_count += 1
            elif state == "accepted":
                accepted_count += 1
            else:
                ignored_count += 1
        for candidate in structure_candidates:
            state = (
                self._candidate_state(
                    candidate,
                    view,
                    group="structure",
                    ignored_ids=self.context.ignored_structure_candidates,
                )
                if isinstance(candidate, Mapping)
                else "pending"
            )
            if state == "pending":
                pending_count += 1
            elif state == "accepted":
                accepted_count += 1
            else:
                ignored_count += 1
        return candidate_count, pending_count, accepted_count, ignored_count

    def _can_undo(self, views: list[Mapping[str, Any]]) -> bool:
        del views
        try:
            value = getattr(self.context.review, "can_undo", _DROP)
        except Exception:
            return False
        if value is not _DROP:
            try:
                return bool(value() if callable(value) else value)
            except Exception:
                return False
        return False

    def _session(self) -> dict[str, Any]:
        with self.context.review_lock:
            session_summary = getattr(self.context.review, "session_summary", None)
            if callable(session_summary):
                summaries, pending_total, can_undo = session_summary(
                    self.context.ignored_visual_candidates,
                    self.context.ignored_structure_candidates,
                )
            else:
                views = []
                for page in self.context.pages:
                    view = self.context.review.read(page.number, include=SESSION_INCLUDES)
                    if not isinstance(view, Mapping):
                        raise ReviewStateError("review page view must be an object")
                    views.append(view)
                summaries = []
                pending_keys: set[tuple[str, str, str]] = set()
                for page, view in zip(self.context.pages, views):
                    (
                        candidate_count,
                        pending_count,
                        accepted_count,
                        ignored_count,
                    ) = self._page_counts(view)
                    pending_keys.update(
                        self._pending_candidate_keys(view, page_number=page.number)
                    )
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
                            "number": page.number,
                            "status": status,
                            "pending_count": pending_count,
                            "candidate_count": candidate_count,
                        }
                    )
                pending_total = len(pending_keys)
                can_undo = self._can_undo(views)
        return {
            "title": self.context.title,
            "schema_version": self.context.schema_version,
            "pages": summaries,
            "totals": {"pages": len(self.context.pages), "pending": pending_total},
            "can_undo": can_undo,
        }

    def _send_image(self, page_number: int) -> None:
        page = self.context.pages_by_number.get(page_number)
        if page is None:
            raise RequestError(404, "page_not_found", "page not found")
        try:
            if not page.image_path.is_file():
                raise OSError
            body = page.image_path.read_bytes()
        except OSError:
            raise RequestError(404, "image_not_found", "page image not found") from None
        content_type = mimetypes.guess_type(str(page.image_path))[0] or "application/octet-stream"
        self._send_bytes(body, content_type, no_store=True)

    def _static_path(self, path: str) -> Path:
        if path == "/":
            relative_parts = ["index.html"]
        else:
            relative_parts = path.lstrip("/").split("/")
        if not relative_parts or any(not part or part in {".", ".."} for part in relative_parts):
            raise RequestError(404, "not_found", "resource not found")
        candidate = self.context.asset_dir.joinpath(*relative_parts)
        try:
            resolved = candidate.resolve()
            resolved.relative_to(self.context.asset_dir)
        except (OSError, RuntimeError, ValueError):
            raise RequestError(404, "not_found", "resource not found") from None
        if not resolved.is_file():
            raise RequestError(404, "not_found", "resource not found")
        return resolved

    def _send_static(self, path: str) -> None:
        file_path = self._static_path(path)
        try:
            body = file_path.read_bytes()
        except OSError:
            raise RequestError(404, "not_found", "resource not found") from None
        content_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        if content_type.startswith("text/"):
            content_type += "; charset=utf-8"
        self._send_bytes(body, content_type, no_store=True)

    def _send_error(self, status: int, code: str, message: str) -> None:
        safe_message = _safe_message(ValueError(message), "request failed")
        self.close_connection = True
        self._send_json(
            {"error": {"code": code, "message": safe_message}},
            no_store=True,
            sanitize=False,
            status=status,
        )

    def _send_json(
        self,
        payload: Any,
        *,
        no_store: bool = True,
        sanitize: bool = True,
        status: int = 200,
    ) -> None:
        value = _public_value(payload) if sanitize else payload
        if value is _DROP:
            value = None
        try:
            body = json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeError):
            self._send_error(500, "internal_error", "internal server error")
            return
        self._send_bytes(
            body,
            "application/json; charset=utf-8",
            no_store=no_store,
            status=status,
        )

    def _send_bytes(
        self,
        body: bytes,
        content_type: str,
        *,
        no_store: bool,
        status: int = 200,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if no_store else "public, max-age=0")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Serve the local scan review UI on the loopback interface."
    )
    parser.add_argument("config", type=Path, help="book-config.json")
    parser.add_argument("--state", type=Path, default=None, help="review state JSON path")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="starting port")
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="do not open the local URL in a browser",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        server = find_server(args.config, state_path=args.state, port=args.port)
    except (OSError, ServerConfigError, ReviewStateError, ValueError) as error:
        parser.error(_safe_message(error, "could not start review server"))
        return 2

    url = f"http://{LOOPBACK_HOST}:{server.server_port}/"
    print(url, flush=True)
    try:
        if not args.no_open:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

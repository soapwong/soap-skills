from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import review_state as review_state_module
from review_state import Review, ReviewStateError


_PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c6360a0000000020001e221bc330000000049454e44ae426082"
)


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _build_review_fixture(
    tmp_path: Path,
    *,
    write_reports: bool = True,
    write_state: bool = True,
    configured_visuals: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path, dict[Path, bytes]]:
    root = tmp_path / "脱敏复核书"
    work_dir = root / "work"
    pages_dir = work_dir / "pages"
    text_dir = work_dir / "text"
    review_dir = work_dir / "review"
    pages_dir.mkdir(parents=True)
    text_dir.mkdir(parents=True)
    if write_reports:
        review_dir.mkdir(parents=True)

    image_paths = [pages_dir / "page-001.png", pages_dir / "page-002.png"]
    text_paths = [text_dir / "page-001.json", text_dir / "page-002.json"]
    for image_path in image_paths:
        image_path.write_bytes(_PNG_1X1)
    for page_number, text_path in enumerate(text_paths, start=1):
        _write_json(text_path, {"page": page_number, "lines": []})

    source_pdf = work_dir / "source.pdf"
    source_pdf.write_bytes(b"%PDF-1.4 synthetic source\n")
    output_epub = root / "book.epub"
    output_txt = root / "book.txt"
    output_epub.write_bytes(b"synthetic epub output")
    output_txt.write_bytes(b"synthetic txt output")

    manifest_path = work_dir / "manifest.json"
    _write_json(
        manifest_path,
        {
            "schema_version": 1,
            "source_pdf": "source.pdf",
            "work_dir": ".",
            "page_count": 2,
            "pages": [
                {
                    "page": 1,
                    "image": "pages/page-001.png",
                    "text": "text/page-001.json",
                    "pdf_width": 600,
                    "pdf_height": 800,
                },
                {
                    "page": 2,
                    "image": "pages/page-002.png",
                    "text": "text/page-002.json",
                    "pdf_width": 600,
                    "pdf_height": 800,
                },
            ],
        },
    )

    inspection_path = work_dir / "inspection.json"
    _write_json(
        inspection_path,
        {
            "schema_version": 2,
            "visual_candidates": [
                {"candidate_id": "visual-z", "page": 1, "kind": "figure"},
                {"candidate_id": "visual-a", "page": 1, "kind": "table"},
                {"candidate_id": "visual-page-2", "page": 2, "kind": "figure"},
            ],
        },
    )

    if write_reports:
        _write_json(
            review_dir / "structure-suggestions.json",
            {
                "schema_version": 1,
                "candidates": [
                    {
                        "candidate_id": "structure-z",
                        "source_pages": [2],
                        "kind": "article",
                    },
                    {
                        "candidate_id": "structure-a",
                        "source_pages": [1, 2],
                        "kind": "article",
                    },
                    {
                        "candidate_id": "structure-other",
                        "source_pages": [1],
                        "kind": "footer_pattern",
                    },
                ],
            },
        )
        _write_json(
            review_dir / "ocr-quality.json",
            {
                "schema_version": 1,
                "findings": [
                    {"finding_id": "finding-z", "page": 1, "rule": "rare_character"},
                    {"finding_id": "finding-a", "page": 1, "rule": "low_confidence"},
                    {"finding_id": "finding-page-2", "page": 2, "rule": "garbled_text"},
                ],
            },
        )

    config_path = root / "book-config.json"
    _write_json(
        config_path,
        {
            "schema_version": 2,
            "manifest": "work/manifest.json",
            "inspection": "work/inspection.json",
            "output_epub": "book.epub",
            "output_txt": "book.txt",
            "visuals": configured_visuals or [],
            "unknown_field": {"must_survive": True},
        },
    )

    input_paths = [
        config_path,
        manifest_path,
        inspection_path,
        source_pdf,
        output_epub,
        output_txt,
        *image_paths,
        *text_paths,
    ]
    if write_reports:
        structure_markdown = review_dir / "structure-suggestions.md"
        ocr_markdown = review_dir / "ocr-quality.md"
        structure_markdown.write_text("synthetic structure report\n", encoding="utf-8")
        ocr_markdown.write_text("synthetic OCR report\n", encoding="utf-8")
        input_paths.extend(
            [
                review_dir / "structure-suggestions.json",
                structure_markdown,
                review_dir / "ocr-quality.json",
                ocr_markdown,
            ]
        )
    input_bytes = {path: path.read_bytes() for path in input_paths}

    if write_state:
        state_path = config_path.parent / "review-decisions.json"
        _write_json(
            state_path,
            {
                "schema_version": 1,
                "config_sha256": hashlib.sha256(input_bytes[config_path]).hexdigest(),
                "decisions": {},
            },
        )
    return config_path, root, input_bytes


def _accepted_visual(
    candidate_id: str = "visual-a",
    page: int = 1,
    *,
    include_candidate_id: bool = True,
) -> dict[str, Any]:
    visual = {
        "id": "table-revenue",
        "enabled": True,
        "kind": "table",
        "page": page,
        "caption": "Revenue table",
        "crop": [50, 100, 350, 400],
        "text_exclusion_boxes": [[50, 100, 350, 400]],
        "anchor_y": 100,
        "order": 1,
        "unknown_visual_field": {"must_survive": ["review"]},
    }
    if include_candidate_id:
        visual["candidate_id"] = candidate_id
    return visual


def _sample_b_visual(
    visual_id: str,
    page: int = 1,
    *,
    candidate_id: str | None = None,
    enabled: bool = True,
    crop: list[int] | None = None,
    anchor_y: int = 100,
) -> dict[str, Any]:
    visual: dict[str, Any] = {
        "id": visual_id,
        "enabled": enabled,
        "kind": "figure",
        "page": page,
        "caption": "Sample B figure",
        "crop": crop or [80, 120, 300, 360],
        "text_exclusion_boxes": [[80, 120, 300, 360]],
        "anchor_y": anchor_y,
        "unknown_visual_field": {"source": "sample-b-review"},
    }
    if candidate_id is not None:
        visual["candidate_id"] = candidate_id
    return visual


def _set_structure_change(
    root: Path,
    candidate_id: str,
    change: dict[str, Any],
) -> None:
    report_path = root / "work" / "review" / "structure-suggestions.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    for candidate in report["candidates"]:
        if candidate["candidate_id"] == candidate_id:
            candidate["proposed_change"] = json.loads(json.dumps(change))
            _write_json(report_path, report)
            return
    raise AssertionError(f"missing structure candidate {candidate_id}")


def _protected_paths(root: Path) -> dict[str, Path]:
    work_dir = root / "work"
    review_dir = work_dir / "review"
    return {
        "config": root / "book-config.json",
        "manifest": work_dir / "manifest.json",
        "inspection": work_dir / "inspection.json",
        "source_pdf": work_dir / "source.pdf",
        "page_image": work_dir / "pages" / "page-001.png",
        "page_text": work_dir / "text" / "page-001.json",
        "output_epub": root / "book.epub",
        "output_txt": root / "book.txt",
        "structure_json": review_dir / "structure-suggestions.json",
        "structure_markdown": review_dir / "structure-suggestions.md",
        "ocr_json": review_dir / "ocr-quality.json",
        "ocr_markdown": review_dir / "ocr-quality.md",
    }


def _write_review_state(
    config_path: Path,
    state_path: Path,
    *,
    decisions: dict[str, Any],
    history: list[dict[str, Any]] | None = None,
    revision: int = 1,
) -> None:
    _write_json(
        state_path,
        {
            "schema_version": 1,
            "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
            "revision": revision,
            "decisions": decisions,
            "history": history or [],
        },
    )


def test_review_reads_a_deterministic_full_page_view_without_mutating_inputs(
    tmp_path: Path,
) -> None:
    config_path, _root, input_bytes = _build_review_fixture(tmp_path)

    review = Review.open(config_path)
    view = review.read(1)

    assert view == {
        "page": {
            "number": 1,
            "width": 600,
            "height": 800,
            "image_path": str((config_path.parent / "work/pages/page-001.png").resolve()),
        },
        "visual_candidates": [
            {"candidate_id": "visual-a", "page": 1, "kind": "table"},
            {"candidate_id": "visual-z", "page": 1, "kind": "figure"},
        ],
        "configured_visuals": [],
        "configured_articles": [],
        "structure_candidates": [
            {
                "candidate_id": "structure-a",
                "source_pages": [1, 2],
                "kind": "article",
            },
            {
                "candidate_id": "structure-other",
                "source_pages": [1],
                "kind": "footer_pattern",
            },
        ],
        "ocr_findings": [
            {"finding_id": "finding-a", "page": 1, "rule": "low_confidence"},
            {"finding_id": "finding-z", "page": 1, "rule": "rare_character"},
        ],
        "configured_text_checks": [],
        "global_text_checks": [],
        "configured_forbidden_text": [],
        "decisions": {},
    }
    assert json.loads(json.dumps(view, ensure_ascii=False)) == view
    assert {path: path.read_bytes() for path in input_bytes} == input_bytes


def test_review_filters_requested_evidence_and_treats_missing_reports_as_empty(
    tmp_path: Path,
) -> None:
    config_path, _root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_reports=False,
        write_state=False,
    )

    review = Review.open(config_path)

    assert review.read(2, include=("visuals",)) == {
        "page": {
            "number": 2,
            "width": 600,
            "height": 800,
            "image_path": str((config_path.parent / "work/pages/page-002.png").resolve()),
        },
        "visual_candidates": [
            {"candidate_id": "visual-page-2", "page": 2, "kind": "figure"}
        ],
        "configured_visuals": [],
        "decisions": {},
    }
    assert review.read(2, include={"structure", "ocr"}) == {
        "page": {
            "number": 2,
            "width": 600,
            "height": 800,
            "image_path": str((config_path.parent / "work/pages/page-002.png").resolve()),
            },
            "structure_candidates": [],
            "configured_articles": [],
            "ocr_findings": [],
            "decisions": {},
    }


def test_review_rejects_invalid_page_include_and_stale_state_baseline(
    tmp_path: Path,
) -> None:
    config_path, _root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = config_path.parent / "review-decisions.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["config_sha256"] = "0" * 64
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ReviewStateError, match="state.*config") as error:
        Review.open(config_path)
    assert str(config_path.resolve()) not in str(error.value)

    state["config_sha256"] = hashlib.sha256(config_path.read_bytes()).hexdigest()
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    review = Review.open(config_path)
    with pytest.raises(ReviewStateError, match=r"page 99"):
        review.read(99)
    with pytest.raises(ReviewStateError, match="include"):
        review.read(1, include=("unknown",))


def test_review_open_supports_state_keyword_and_rejects_mixed_state_arguments(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "state" / "review-decisions.json"

    review = Review.open(config_path, state=state_path)
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "state keyword",
        }
    )
    assert state_path.exists()
    assert json.loads(state_path.read_text(encoding="utf-8"))["decisions"] == {
        "visuals": {
            "visual-z": {
                "decision": "ignore",
                "reason": "state keyword",
            }
        }
    }

    legacy_state_path = root / "legacy" / "review-decisions.json"
    assert Review.open(config_path, state_path=legacy_state_path).read(1)[
        "decisions"
    ] == {}

    with pytest.raises(ReviewStateError, match="state") as error:
        Review.open(
            config_path,
            state=state_path,
            state_path=state_path,
        )
    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)


def test_review_open_supports_config_and_state_keywords(tmp_path: Path) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "keyword-state" / "review-decisions.json"

    review = Review.open(config=config_path, state=state_path)
    assert review.read(1)["decisions"] == {}

    decision = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "config and state keywords",
        }
    )

    assert state_path.exists()
    assert Review.open(config=config_path, state=state_path).read(1)[
        "decisions"
    ] == {"visuals": {"visual-z": decision}}


def test_review_accepts_legacy_ocr_finding_id_field(tmp_path: Path) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path, write_state=False)
    report_path = root / "work" / "review" / "ocr-quality.json"
    _write_json(
        report_path,
        {
            "findings": [
                {"id": "finding-z", "page": 1},
                {"id": "finding-a", "page": 1},
            ]
        },
    )

    assert [
        finding["id"] for finding in Review.open(config_path).read(1)["ocr_findings"]
    ] == ["finding-a", "finding-z"]


def test_review_persists_visual_decisions_and_exposes_them_by_page(
    tmp_path: Path,
) -> None:
    config_path, root, input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "nested" / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    visual = _accepted_visual()
    accepted = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": visual,
        }
    )
    ignored = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "decorative frame",
        }
    )

    assert accepted == {"decision": "accept", "visual": visual}
    assert ignored == {"decision": "ignore", "reason": "decorative frame"}
    assert review.read(1)["decisions"] == {
        "visuals": {
            "visual-a": accepted,
            "visual-z": ignored,
        }
    }
    assert review.read(2)["decisions"] == {}

    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert set(state) == {
        "schema_version",
        "config_sha256",
        "revision",
        "decisions",
        "history",
    }
    assert state["schema_version"] == 1
    assert state["config_sha256"] == hashlib.sha256(
        config_path.read_bytes()
    ).hexdigest()
    assert state["revision"] == 2
    assert state["decisions"] == {
        "visuals": {
            "visual-a": accepted,
            "visual-z": ignored,
        }
    }
    assert state["history"] == [
        {"kind": "visual", "key": "visual-a", "before": None},
        {"kind": "visual", "key": "visual-z", "before": None},
    ]
    assert state_path.parent.is_dir()

    accepted["visual"]["caption"] = "mutated return value"
    review.read(1)["decisions"]["visuals"]["visual-a"]["visual"][
        "caption"
    ] = "mutated page view"
    assert json.loads(state_path.read_text(encoding="utf-8"))["decisions"][
        "visuals"
    ]["visual-a"]["visual"]["caption"] == "Revenue table"
    assert {path: path.read_bytes() for path in input_bytes} == input_bytes


def test_review_injects_candidate_id_into_semantic_visual_identity(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    visual = _accepted_visual(include_candidate_id=False)

    accepted = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": visual,
        }
    )

    expected_visual = {**visual, "candidate_id": "visual-a"}
    assert accepted == {"decision": "accept", "visual": expected_visual}
    assert review.read(1)["decisions"] == {
        "visuals": {"visual-a": accepted},
    }
    assert json.loads(state_path.read_text(encoding="utf-8"))["decisions"] == {
        "visuals": {"visual-a": accepted},
    }
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "visuals": {"visual-a": accepted},
    }


def test_review_rejects_mismatched_visual_candidate_id_without_partial_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    original_state = state_path.read_bytes()

    visual = _accepted_visual()
    visual["candidate_id"] = "visual-z"
    with pytest.raises(ReviewStateError) as error:
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "accept",
                "visual": visual,
            }
        )

    assert "candidate" in str(error.value).lower()
    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


@pytest.mark.parametrize(
    "visuals",
    [
        {"missing": {"decision": "ignore", "reason": "not current"}},
        {"visual-a": {"decision": "ignore", "reason": "   "}},
        {"visual-a": {"decision": "accept"}},
        {
            "visual-a": {
                "decision": "accept",
                "visual": {**_accepted_visual(), "candidate_id": "visual-z"},
            }
        },
        {
            "visual-a": {
                "decision": "accept",
                "visual": {**_accepted_visual(), "id": "bad id"},
            }
        },
        {
            "visual-a": {
                "decision": "accept",
                "visual": {**_accepted_visual(), "page": 2},
            }
        },
        {
            "visual-a": {
                "decision": "accept",
                "visual": {**_accepted_visual(), "crop": [0, 0, 600, 800]},
            }
        },
    ],
    ids=[
        "unknown-key",
        "blank-ignore-reason",
        "incomplete-accept",
        "candidate-id-mismatch",
        "invalid-visual-id",
        "candidate-page-mismatch",
        "invalid-geometry",
    ],
)
def test_review_rejects_invalid_persisted_visual_decisions_without_mutating_state(
    tmp_path: Path,
    visuals: dict[str, Any],
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    _write_json(
        state_path,
        {
            "schema_version": 1,
            "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
            "revision": 4,
            "decisions": {"visuals": visuals},
            "history": [],
        },
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError) as error:
        Review.open(config_path, state_path=state_path)

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


@pytest.mark.parametrize(
    "history",
    [
        [{"kind": "structure", "key": "visual-a", "before": None}],
        [{"kind": "visual", "key": "missing", "before": None}],
        [
            {
                "kind": "visual",
                "key": "visual-a",
                "before": {"decision": "ignore", "reason": "   "},
            }
        ],
        [
            {
                "kind": "visual",
                "key": "visual-a",
                "before": {
                    "decision": "accept",
                    "visual": {**_accepted_visual(), "candidate_id": "visual-z"},
                },
            }
        ],
        [
            {
                "kind": "visual",
                "key": "visual-a",
                "before": {
                    "decision": "accept",
                    "visual": {**_accepted_visual(), "id": "bad id"},
                },
            }
        ],
    ],
    ids=[
        "unsupported-kind",
        "unknown-key",
        "blank-before-ignore-reason",
        "before-candidate-id-mismatch",
        "before-invalid-visual",
    ],
)
def test_review_rejects_invalid_persisted_history_without_mutating_state(
    tmp_path: Path,
    history: list[dict[str, Any]],
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    _write_json(
        state_path,
        {
            "schema_version": 1,
            "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
            "revision": 4,
            "decisions": {"visuals": {}},
            "history": history,
        },
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError) as error:
        Review.open(config_path, state_path=state_path)

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


def test_review_rejects_lost_update_between_open_instances_without_overwriting_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    first = Review.open(config_path, state_path=state_path)
    second = Review.open(config_path, state_path=state_path)

    second.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "already reviewed",
        }
    )
    state_after_second = state_path.read_bytes()

    with pytest.raises(ReviewStateError, match="changed") as error:
        first.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "ignore",
                "reason": "stale review instance",
            }
        )

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == state_after_second
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "visuals": {
            "visual-z": {
                "decision": "ignore",
                "reason": "already reviewed",
            }
        }
    }


def test_review_serializes_concurrent_apply_without_losing_a_decision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    reviews = [
        Review.open(config_path, state_path=state_path),
        Review.open(config_path, state_path=state_path),
    ]
    commands = [
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "first concurrent review",
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "ignore",
            "reason": "second concurrent review",
        },
    ]
    gate = threading.Barrier(2, timeout=1.0)
    serial_write = threading.Lock()
    write_state_atomic = review_state_module._write_state_atomic

    def gated_write_state_atomic(path: Path, state: dict[str, Any]) -> str:
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            pass
        with serial_write:
            return write_state_atomic(path, state)

    monkeypatch.setattr(
        review_state_module,
        "_write_state_atomic",
        gated_write_state_atomic,
    )
    results: list[dict[str, Any] | None] = [None, None]
    errors: list[BaseException | None] = [None, None]

    def apply_from(index: int) -> None:
        try:
            results[index] = reviews[index].apply(commands[index])
        except BaseException as error:  # pragma: no cover - assertion below reports it
            errors[index] = error

    threads = [
        threading.Thread(target=apply_from, args=(index,))
        for index in range(len(reviews))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)
        assert not thread.is_alive()

    assert sum(result is not None for result in results) == 1
    assert sum(isinstance(error, ReviewStateError) for error in errors) == 1
    error = next(error for error in errors if error is not None)
    assert "changed" in str(error) or "locked" in str(error)
    assert str(config_path.resolve()) not in str(error)
    assert str(state_path.resolve()) not in str(error)

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    persisted_visuals = persisted["decisions"]["visuals"]
    assert len(persisted_visuals) == 1
    winner_index = next(
        index for index, result in enumerate(results) if result is not None
    )
    winner_candidate_id = commands[winner_index]["candidate_id"]
    assert persisted_visuals == {winner_candidate_id: results[winner_index]}
    assert len(persisted["history"]) == 1


def test_review_preserves_apply_error_when_unlock_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    def fail_write_state_atomic(path: Path, state: dict[str, Any]) -> str:
        del path, state
        raise ReviewStateError("review state changed during review session")

    def fail_release_advisory_lock(stream: object) -> None:
        del stream
        raise OSError("unlock failure")

    monkeypatch.setattr(
        review_state_module,
        "_write_state_atomic",
        fail_write_state_atomic,
    )
    monkeypatch.setattr(
        review_state_module,
        "_release_advisory_lock",
        fail_release_advisory_lock,
    )

    with pytest.raises(ReviewStateError, match="review state changed") as error:
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-z",
                "decision": "ignore",
                "reason": "preserve body error",
            }
        )

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert not state_path.exists()


def test_review_rejects_stale_undo_without_overwriting_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    writer = Review.open(config_path, state_path=state_path)
    writer.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "ignore",
            "reason": "keep for now",
        }
    )
    stale = Review.open(config_path, state_path=state_path)
    current = Review.open(config_path, state_path=state_path)
    current.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "decorative",
        }
    )
    state_after_current = state_path.read_bytes()

    with pytest.raises(ReviewStateError, match="changed"):
        stale.undo()

    assert state_path.read_bytes() == state_after_current


def test_review_rejects_external_state_rewrite_without_overwriting_it(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    external_state = state_path.read_bytes() + b"\n"
    state_path.write_bytes(external_state)

    with pytest.raises(ReviewStateError, match="changed"):
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "ignore",
                "reason": "external rewrite",
            }
        )

    assert state_path.read_bytes() == external_state


def test_review_rejects_external_state_deletion_without_recreating_it(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    state_path.unlink()

    with pytest.raises(ReviewStateError, match="changed"):
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "ignore",
                "reason": "external deletion",
            }
        )

    assert not state_path.exists()


def test_review_rejects_config_change_during_session_without_overwriting_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    original_state = state_path.read_bytes()
    changed_config = config_path.read_bytes() + b"\n"
    config_path.write_bytes(changed_config)

    with pytest.raises(ReviewStateError, match="config.*changed") as error:
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "ignore",
                "reason": "config changed",
            }
        )

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state
    assert config_path.read_bytes() == changed_config


def test_review_undoes_the_last_visual_decision_after_reopening(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    accepted = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": _accepted_visual(),
        }
    )
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "ignore",
            "reason": "needs manual confirmation",
        }
    )

    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.undo() == accepted
    restored_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert restored_state["revision"] == 3
    assert restored_state["decisions"] == {"visuals": {"visual-a": accepted}}
    assert restored_state["history"] == [
        {"kind": "visual", "key": "visual-a", "before": None}
    ]
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "visuals": {"visual-a": accepted}
    }

    reopened_again = Review.open(config_path, state_path=state_path)
    assert reopened_again.undo() is None
    empty_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert empty_state["revision"] == 4
    assert empty_state["decisions"] == {"visuals": {}}
    assert empty_state["history"] == []
    state_bytes = state_path.read_bytes()
    with pytest.raises(ReviewStateError, match="history"):
        reopened_again.undo()
    assert state_path.read_bytes() == state_bytes


def test_review_can_undo_reflects_history_without_side_effects(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    def files() -> list[str]:
        return sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file()
        )

    before_files = files()
    assert review.can_undo is False
    assert files() == before_files
    assert not state_path.exists()

    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "ignore",
            "reason": "not needed",
        }
    )
    after_apply_state = state_path.read_bytes()
    after_apply_files = files()
    assert review.can_undo is True
    assert files() == after_apply_files
    assert state_path.read_bytes() == after_apply_state

    reopened = Review.open(config_path, state_path=state_path)
    before_reopened_read = state_path.read_bytes()
    before_reopened_files = files()
    assert reopened.can_undo is True
    assert files() == before_reopened_files
    assert state_path.read_bytes() == before_reopened_read

    reopened.undo()
    after_undo_state = state_path.read_bytes()
    after_undo_files = files()
    assert reopened.can_undo is False
    assert files() == after_undo_files
    assert state_path.read_bytes() == after_undo_state

    with pytest.raises(AttributeError):
        reopened.can_undo = True  # type: ignore[misc]


def test_review_normalizes_legacy_empty_state_before_persisting(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "not a visual",
        }
    )

    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["revision"] == 1
    assert state["decisions"] == {
        "visuals": {
            "visual-z": {"decision": "ignore", "reason": "not a visual"}
        }
    }
    assert state["history"] == [
        {"kind": "visual", "key": "visual-z", "before": None}
    ]


def test_review_treats_decisions_mapping_as_authoritative_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    current = {
        "decision": "ignore",
        "reason": "authoritative current value",
    }
    _write_json(
        state_path,
        {
            "schema_version": 1,
            "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
            "revision": 7,
            "decisions": {"visuals": {"visual-a": current}},
            "history": [
                {"kind": "visual", "key": "visual-a", "before": None}
            ],
        },
    )

    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "visuals": {"visual-a": current}
    }


def test_review_rejects_invalid_visual_commands_without_partial_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": _accepted_visual(),
        }
    )
    original_state = state_path.read_bytes()

    invalid_commands = [
        {"type": "visual", "candidate_id": "missing", "decision": "ignore", "reason": "x"},
        {"type": "structure", "candidate_id": "visual-a", "decision": "ignore", "reason": "x"},
        {"type": "visual", "candidate_id": "visual-a", "decision": "accept"},
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "ignore",
            "reason": "   ",
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "enabled": False},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "id": "Visual-a"},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "kind": "chart"},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "caption": "   "},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "crop": [0, 0, 600, 800]},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {
                **_accepted_visual(),
                "text_exclusion_boxes": [[0, 0, 600, 800]],
            },
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "anchor_y": -1},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "crop": [-1, 100, 350, 400]},
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {
                **_accepted_visual(),
                "text_exclusion_boxes": [[50, 100, 350]],
            },
        },
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {**_accepted_visual(), "page": 2},
        },
    ]

    for command in invalid_commands:
        with pytest.raises(ReviewStateError) as error:
            review.apply(command)
        assert str(config_path.resolve()) not in str(error.value)
        assert state_path.read_bytes() == original_state


@pytest.mark.parametrize(
    "protected_name",
    [
        "config",
        "manifest",
        "inspection",
        "source_pdf",
        "page_image",
        "page_text",
        "output_epub",
        "output_txt",
        "structure_json",
        "structure_markdown",
        "ocr_json",
        "ocr_markdown",
    ],
)
def test_review_rejects_custom_state_path_colliding_with_book_files(
    tmp_path: Path,
    protected_name: str,
) -> None:
    config_path, root, input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    protected_path = _protected_paths(root)[protected_name]

    with pytest.raises(ReviewStateError, match="state") as error:
        Review.open(config_path, state_path=protected_path)
    assert str(protected_path.resolve()) not in str(error.value)
    assert {path: path.read_bytes() for path in input_bytes} == input_bytes


@pytest.mark.parametrize("evidence", ["visual", "structure", "ocr"])
def test_review_rejects_duplicate_stable_ids_at_open(
    tmp_path: Path,
    evidence: str,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    if evidence == "visual":
        path = root / "work" / "inspection.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["visual_candidates"].append(dict(report["visual_candidates"][0]))
        duplicate_id = "visual-z"
    elif evidence == "structure":
        path = root / "work" / "review" / "structure-suggestions.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["candidates"].append(dict(report["candidates"][0]))
        duplicate_id = "structure-z"
    else:
        path = root / "work" / "review" / "ocr-quality.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["findings"].append(dict(report["findings"][0]))
        duplicate_id = "finding-z"
    _write_json(path, report)

    with pytest.raises(ReviewStateError, match="duplicate") as error:
        Review.open(config_path)
    assert duplicate_id in str(error.value)
    assert str(config_path.resolve()) not in str(error.value)


@pytest.mark.parametrize("evidence", ["visual", "structure", "ocr"])
def test_review_rejects_evidence_referencing_missing_pages(
    tmp_path: Path,
    evidence: str,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    if evidence == "visual":
        path = root / "work" / "inspection.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["visual_candidates"][0]["page"] = 99
    elif evidence == "structure":
        path = root / "work" / "review" / "structure-suggestions.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["candidates"][0]["source_pages"] = [99]
    else:
        path = root / "work" / "review" / "ocr-quality.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        report["findings"][0]["page"] = 99
    _write_json(path, report)

    with pytest.raises(ReviewStateError, match="page 99"):
        Review.open(config_path)


def test_review_reads_configured_visuals_by_page_as_stable_deep_copies(
    tmp_path: Path,
) -> None:
    disabled = {
        "id": "configured-disabled",
        "enabled": False,
        "page": 2,
        "crop": [0, 0, 9999],
        "unknown_disabled_field": {"source": "sample-b-review"},
    }
    configured = [
        _sample_b_visual("configured-z", page=1),
        _sample_b_visual("configured-a", page=1),
        disabled,
    ]
    config_path, root, input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured,
    )
    state_path = root / "review-decisions.json"

    review = Review.open(config_path, state_path=state_path)
    page_one = review.read(1, include=("visuals",))
    page_two = review.read(2, include=("visuals",))

    assert [visual["id"] for visual in page_one["configured_visuals"]] == [
        "configured-a",
        "configured-z",
    ]
    assert page_one["configured_visuals"] == [configured[1], configured[0]]
    assert page_two["configured_visuals"] == [disabled]

    page_one["configured_visuals"][0]["unknown_visual_field"]["source"] = "changed"
    assert review.read(1, include=("visuals",))["configured_visuals"][0][
        "unknown_visual_field"
    ]["source"] == "sample-b-review"
    assert not state_path.exists()
    assert {path: path.read_bytes() for path in input_bytes} == input_bytes


def test_review_keeps_configured_visual_with_stale_candidate_source_marker(
    tmp_path: Path,
) -> None:
    configured = _sample_b_visual(
        "configured-stale-source",
        page=1,
        candidate_id="historical-candidate",
    )
    config_path, _root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=[configured],
    )

    review = Review.open(config_path)

    assert review.read(1, include=("visuals",))["configured_visuals"] == [configured]


def test_review_edits_stale_candidate_linked_visual_through_manual_lifecycle(
    tmp_path: Path,
) -> None:
    configured = _sample_b_visual(
        "configured-stale-source",
        page=1,
        candidate_id="historical-candidate",
    )
    configured["unknown_stale_field"] = {"keep": ["baseline"]}
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=[configured],
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    updated = _sample_b_visual(
        "configured-stale-source",
        page=1,
        anchor_y=240,
    )
    updated.pop("unknown_visual_field")
    expected_visual = {**configured, **updated}
    upserted = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "configured-stale-source",
            "decision": "upsert",
            "visual": updated,
        }
    )
    expected_upsert = {
        "decision": "upsert",
        "page": 1,
        "visual": expected_visual,
    }

    assert upserted == expected_upsert
    assert review.read(1)["decisions"] == {
        "manual_visuals": {"configured-stale-source": expected_upsert}
    }
    assert expected_visual["candidate_id"] == "historical-candidate"
    assert expected_visual["unknown_stale_field"] == {"keep": ["baseline"]}

    removed = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "configured-stale-source",
            "decision": "remove",
            "reason": "confirmed stale visual removal",
        }
    )
    assert removed == {
        "decision": "remove",
        "page": 1,
        "reason": "confirmed stale visual removal",
    }

    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.read(1)["decisions"] == {
        "manual_visuals": {"configured-stale-source": removed}
    }
    assert reopened.undo() == upserted

    reopened_again = Review.open(config_path, state_path=state_path)
    assert reopened_again.read(1)["decisions"] == {
        "manual_visuals": {"configured-stale-source": expected_upsert}
    }
    destination = reopened_again.export("stale-candidate-export.json")
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert exported["visuals"] == [expected_visual]


def test_review_rejects_unsafe_candidate_markers_for_manual_visuals_without_partial_state(
    tmp_path: Path,
) -> None:
    configured = [
        _sample_b_visual(
            "configured-stale-source",
            page=1,
            candidate_id="historical-candidate",
        ),
        _sample_b_visual(
            "configured-current-source",
            page=1,
            candidate_id="visual-a",
        ),
    ]
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    invalid_commands = [
        {
            "type": "manual-visual",
            "visual_id": "new-manual",
            "decision": "upsert",
            "visual": _sample_b_visual(
                "new-manual",
                page=1,
                candidate_id="historical-candidate",
            ),
        },
        {
            "type": "manual-visual",
            "visual_id": "configured-stale-source",
            "decision": "upsert",
            "visual": _sample_b_visual(
                "configured-stale-source",
                page=1,
                candidate_id="tampered-marker",
            ),
        },
        {
            "type": "manual-visual",
            "visual_id": "configured-current-source",
            "decision": "upsert",
            "visual": _sample_b_visual(
                "configured-current-source",
                page=1,
                candidate_id="visual-a",
            ),
        },
    ]

    for command in invalid_commands:
        with pytest.raises(ReviewStateError):
            review.apply(command)
        assert not state_path.exists()
        assert review.can_undo is False
        assert review.read(1)["decisions"] == {}


@pytest.mark.parametrize(
    ("configured_visuals", "case_id"),
    [
        ([_sample_b_visual("", page=1)], "empty visual id"),
        (
            [_sample_b_visual("same-id", page=1), _sample_b_visual("same-id", page=2)],
            "duplicate visual id",
        ),
        (
            [{**_sample_b_visual("empty-candidate", page=1), "candidate_id": ""}],
            "empty candidate id",
        ),
        (
            [{**_sample_b_visual("non-string-candidate", page=1), "candidate_id": 7}],
            "non-string candidate id",
        ),
        (
            [
                _sample_b_visual("candidate-one", page=1, candidate_id="visual-a"),
                _sample_b_visual("candidate-two", page=1, candidate_id="visual-a"),
            ],
            "duplicate candidate id",
        ),
        ([_sample_b_visual("missing-page", page=99)], "missing page"),
        (
            [_sample_b_visual("candidate-page-mismatch", page=2, candidate_id="visual-a")],
            "candidate page mismatch",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else str(value),
)
def test_review_validates_configured_visual_identity_and_page(
    tmp_path: Path,
    configured_visuals: list[dict[str, Any]],
    case_id: str,
) -> None:
    del case_id
    config_path, _root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured_visuals,
    )

    with pytest.raises(ReviewStateError):
        Review.open(config_path)


def test_review_upserts_an_existing_unlinked_configured_visual(
    tmp_path: Path,
) -> None:
    configured = _sample_b_visual("configured-figure", page=1)
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=[configured],
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    updated = _sample_b_visual("configured-figure", page=2, anchor_y=240)
    updated["caption"] = "Updated sample B figure"

    result = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "configured-figure",
            "decision": "upsert",
            "visual": updated,
        }
    )
    expected = {"decision": "upsert", "page": 2, "visual": updated}

    assert result == expected
    assert review.read(1)["decisions"] == {}
    assert review.read(2)["decisions"] == {
        "manual_visuals": {"configured-figure": expected}
    }
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["decisions"]["visuals"] == {}
    assert state["decisions"]["manual_visuals"] == {"configured-figure": expected}
    assert state["history"] == [
        {"kind": "manual-visual", "key": "configured-figure", "before": None}
    ]
    assert result["visual"]["unknown_visual_field"] == {
        "source": "sample-b-review"
    }


def test_review_creates_a_new_manual_visual_with_persistent_page_evidence(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    visual = _sample_b_visual("manual-figure", page=2, anchor_y=300)

    result = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-figure",
            "decision": "upsert",
            "visual": visual,
        }
    )
    expected = {"decision": "upsert", "page": 2, "visual": visual}

    assert result == expected
    assert review.read(2)["decisions"] == {
        "manual_visuals": {"manual-figure": expected}
    }
    assert review.read(1)["decisions"] == {}
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["decisions"]["manual_visuals"] == {"manual-figure": expected}


def test_review_can_remove_a_new_manual_visual_repeatedly_after_reopening(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    visual = _sample_b_visual("manual-repeat", page=2)

    upserted = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-repeat",
            "decision": "upsert",
            "visual": visual,
        }
    )
    first_removed = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-repeat",
            "decision": "remove",
            "reason": "first removal",
        }
    )
    second_removed = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-repeat",
            "decision": "remove",
            "reason": "second removal",
        }
    )

    assert upserted["page"] == 2
    assert first_removed["page"] == 2
    assert second_removed == {
        "decision": "remove",
        "page": 2,
        "reason": "second removal",
    }
    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.read(1)["decisions"] == {}
    assert reopened.read(2)["decisions"] == {
        "manual_visuals": {"manual-repeat": second_removed}
    }


def test_review_removes_an_original_unlinked_configured_visual(
    tmp_path: Path,
) -> None:
    configured = _sample_b_visual("configured-remove", page=2)
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=[configured],
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    result = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "configured-remove",
            "decision": "remove",
            "reason": "confirmed decorative sample",
        }
    )
    expected = {
        "decision": "remove",
        "page": 2,
        "reason": "confirmed decorative sample",
    }

    assert result == expected
    assert review.read(2)["decisions"] == {
        "manual_visuals": {"configured-remove": expected}
    }
    assert review.read(1)["decisions"] == {}
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["decisions"]["manual_visuals"] == {
        "configured-remove": expected
    }


def test_review_undoes_manual_remove_after_reopening(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    visual = _sample_b_visual("manual-reopen", page=2)
    upserted = review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-reopen",
            "decision": "upsert",
            "visual": visual,
        }
    )
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-reopen",
            "decision": "remove",
            "reason": "recheck later",
        }
    )

    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.undo() == upserted

    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["revision"] == 3
    assert state["decisions"]["manual_visuals"] == {
        "manual-reopen": upserted
    }
    assert state["history"] == [
        {"kind": "manual-visual", "key": "manual-reopen", "before": None}
    ]
    assert Review.open(config_path, state_path=state_path).read(2)["decisions"] == {
        "manual_visuals": {"manual-reopen": upserted}
    }


def test_review_validates_manual_history_against_each_historical_prefix(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    visual_id = "manual-history-prefix"
    page_one_visual = _sample_b_visual(visual_id, page=1)
    page_one_upsert = review.apply(
        {
            "type": "manual-visual",
            "visual_id": visual_id,
            "decision": "upsert",
            "visual": page_one_visual,
        }
    )
    page_one_remove = review.apply(
        {
            "type": "manual-visual",
            "visual_id": visual_id,
            "decision": "remove",
            "reason": "remove before moving to the next page",
        }
    )
    page_two_visual = _sample_b_visual(visual_id, page=2, anchor_y=240)
    page_two_upsert = review.apply(
        {
            "type": "manual-visual",
            "visual_id": visual_id,
            "decision": "upsert",
            "visual": page_two_visual,
        }
    )

    assert page_one_upsert["page"] == 1
    assert review.read(2)["decisions"] == {
        "manual_visuals": {visual_id: page_two_upsert}
    }

    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.undo() == page_one_remove
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "manual_visuals": {visual_id: page_one_remove}
    }
    assert Review.open(config_path, state_path=state_path).read(2)["decisions"] == {}


def test_review_enforces_book_wide_visual_identity_and_manual_targets(
    tmp_path: Path,
) -> None:
    configured = [
        _sample_b_visual("base-visual", page=1),
        _sample_b_visual("candidate-visual", page=1, candidate_id="visual-a"),
    ]
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    base_conflict = _accepted_visual("visual-a")
    base_conflict["id"] = "base-visual"
    with pytest.raises(ReviewStateError):
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "accept",
                "visual": base_conflict,
            }
        )
    assert not state_path.exists()

    linked_visual = _accepted_visual("visual-a")
    linked_visual["id"] = "candidate-visual"
    accepted = review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": linked_visual,
        }
    )
    assert accepted["visual"]["id"] == "candidate-visual"
    manual_visual = _sample_b_visual("manual-only", page=1)
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-only",
            "decision": "upsert",
            "visual": manual_visual,
        }
    )
    state_after_manual = state_path.read_bytes()

    duplicate_candidate = _accepted_visual("visual-z")
    duplicate_candidate["id"] = "candidate-visual"
    with pytest.raises(ReviewStateError):
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-z",
                "decision": "accept",
                "visual": duplicate_candidate,
            }
        )
    assert state_path.read_bytes() == state_after_manual

    manual_conflict = _accepted_visual("visual-z")
    manual_conflict["id"] = "manual-only"
    with pytest.raises(ReviewStateError):
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-z",
                "decision": "accept",
                "visual": manual_conflict,
            }
        )
    assert state_path.read_bytes() == state_after_manual

    for command in (
        {
            "type": "manual-visual",
            "visual_id": "candidate-visual",
            "decision": "upsert",
            "visual": _sample_b_visual("candidate-visual", page=1),
        },
        {
            "type": "manual-visual",
            "visual_id": "candidate-visual",
            "decision": "remove",
            "reason": "manual target check",
        },
    ):
        with pytest.raises(ReviewStateError):
            review.apply(command)
        assert state_path.read_bytes() == state_after_manual


def test_review_rejects_invalid_manual_visual_commands_without_partial_state(
    tmp_path: Path,
) -> None:
    configured = [
        _sample_b_visual("configured-figure", page=1),
        _sample_b_visual("candidate-figure", page=1, candidate_id="visual-a"),
    ]
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "configured-figure",
            "decision": "upsert",
            "visual": _sample_b_visual("configured-figure", page=1),
        }
    )
    original_state = state_path.read_bytes()
    original_decisions = review.read(1)["decisions"]

    with_candidate_id = _sample_b_visual("manual-new", page=1)
    with_candidate_id["candidate_id"] = "visual-a"
    disabled = _sample_b_visual("manual-new", page=1, enabled=False)
    invalid_commands = [
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
        },
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": _sample_b_visual("other-id", page=1),
        },
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": with_candidate_id,
        },
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": disabled,
        },
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": _sample_b_visual("manual-new", page=99),
        },
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": {
                **_sample_b_visual("manual-new", page=1),
                "crop": [0, 0, 600, 800],
            },
        },
        {
            "type": "manual-visual",
            "visual_id": "configured-figure",
            "decision": "remove",
            "reason": "   ",
        },
        {
            "type": "manual-visual",
            "visual_id": "missing-manual",
            "decision": "remove",
            "reason": "unknown target",
        },
        {
            "type": "manual-visual",
            "visual_id": "candidate-figure",
            "decision": "remove",
            "reason": "candidate linked",
        },
    ]

    for command in invalid_commands:
        with pytest.raises(ReviewStateError):
            review.apply(command)
        assert state_path.read_bytes() == original_state
        assert review.read(1)["decisions"] == original_decisions


@pytest.mark.parametrize(
    ("configured_visuals", "manual_visuals", "history", "case_id"),
    [
        ([], [], [], "manual mapping is not an object"),
        (
            [],
            {"manual-id": {"decision": "upsert", "visual": _sample_b_visual("manual-id")}},
            [],
            "upsert missing page",
        ),
        (
            [],
            {
                "manual-id": {
                    "decision": "upsert",
                    "page": 1,
                    "visual": {
                        **_sample_b_visual("manual-id"),
                        "candidate_id": "visual-a",
                    },
                }
            },
            [],
            "upsert candidate id",
        ),
        (
            [],
            {
                "manual-id": {
                    "decision": "upsert",
                    "page": 1,
                    "visual": _sample_b_visual("other-id"),
                }
            },
            [],
            "upsert id mismatch",
        ),
        (
            [],
            {
                "manual-id": {
                    "decision": "upsert",
                    "page": 1,
                    "visual": {
                        **_sample_b_visual("manual-id"),
                        "crop": [0, 0, 600, 800],
                    },
                }
            },
            [],
            "upsert invalid geometry",
        ),
        (
            [],
            {"manual-id": {"decision": "remove", "page": 1}},
            [],
            "remove missing reason",
        ),
        (
            [],
            {
                "manual-id": {
                    "decision": "remove",
                    "page": 1,
                    "reason": "unknown target",
                }
            },
            [],
            "remove unknown target",
        ),
        (
            [_sample_b_visual("candidate-figure", page=1, candidate_id="visual-a")],
            {
                "candidate-figure": {
                    "decision": "remove",
                    "page": 1,
                    "reason": "candidate linked",
                }
            },
            [],
            "remove candidate linked target",
        ),
        (
            [],
            {
                "manual-id": {
                    "decision": "upsert",
                    "page": 1,
                    "visual": _sample_b_visual("manual-id"),
                }
            },
            [
                {
                    "kind": "manual-visual",
                    "key": "manual-id",
                    "before": {
                        "decision": "upsert",
                        "page": 1,
                        "visual": {
                            **_sample_b_visual("bad id"),
                        },
                    },
                }
            ],
            "invalid manual history before",
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else str(value),
)
def test_review_rejects_invalid_persisted_manual_visual_state_without_mutation(
    tmp_path: Path,
    configured_visuals: list[dict[str, Any]],
    manual_visuals: Any,
    history: list[dict[str, Any]],
    case_id: str,
) -> None:
    del case_id
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured_visuals,
    )
    state_path = root / "review-decisions.json"
    _write_review_state(
        config_path,
        state_path,
        decisions={"visuals": {}, "manual_visuals": manual_visuals},
        history=history,
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError):
        Review.open(config_path, state_path=state_path)

    assert state_path.read_bytes() == original_state


def test_review_accepts_structure_candidate_on_each_source_page_and_copies_change(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    change = {
        "field": "chapter_start_pages",
        "operation": "replace",
        "value": [1, 7],
        "evidence": {"source": "structure-report"},
    }
    _set_structure_change(root, "structure-a", change)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    accepted = review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    expected = {"decision": "accept", "change": change}

    assert accepted == expected
    accepted["change"]["value"].append(99)
    accepted["change"]["evidence"]["source"] = "caller"
    for page in (1, 2):
        assert review.read(page)["decisions"] == {
            "structure": {"structure-a": expected}
        }

    candidate_view = review.read(1)
    next(
        candidate
        for candidate in candidate_view["structure_candidates"]
        if candidate["candidate_id"] == "structure-a"
    )["proposed_change"]["value"].append(42)
    assert review.read(1)["decisions"] == {
        "structure": {"structure-a": expected}
    }
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["decisions"]["structure"] == {"structure-a": expected}
    assert persisted["history"] == [
        {"kind": "structure", "key": "structure-a", "before": None}
    ]


def test_review_ignores_structure_candidate_with_reason_on_its_source_page(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    ignored = review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-z",
            "decision": "ignore",
            "reason": "confirmed running footer",
        }
    )

    assert ignored == {
        "decision": "ignore",
        "reason": "confirmed running footer",
    }
    assert review.read(1)["decisions"] == {}
    assert review.read(2)["decisions"] == {
        "structure": {"structure-z": ignored}
    }


def test_review_undoes_structure_decision_after_reopening(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    change = {
        "field": "chapter_start_pages",
        "operation": "replace",
        "value": [1, 7],
    }
    _set_structure_change(root, "structure-a", change)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    accepted = review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "ignore",
            "reason": "temporary review choice",
        }
    )

    reopened = Review.open(config_path, state_path=state_path)

    assert reopened.undo() == accepted
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "structure": {"structure-a": accepted}
    }
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["history"] == [
        {"kind": "structure", "key": "structure-a", "before": None}
    ]


def test_review_rejects_invalid_structure_commands_without_mutating_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    invalid_commands = [
        {
            "type": "structure",
            "candidate_id": "missing-structure",
            "decision": "ignore",
            "reason": "unknown candidate",
        },
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "ignore",
            "reason": "   ",
        },
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "replace",
        },
    ]

    for command in invalid_commands:
        with pytest.raises(ReviewStateError) as error:
            review.apply(command)
        assert str(config_path.resolve()) not in str(error.value)
        assert str(state_path.resolve()) not in str(error.value)
        assert not state_path.exists()
        assert review.read(1)["decisions"] == {}


def test_review_rejects_structure_accept_with_invalid_proposed_change(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {"field": " ", "operation": "replace"},
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    with pytest.raises(ReviewStateError) as error:
        review.apply(
            {
                "type": "structure",
                "candidate_id": "structure-a",
                "decision": "accept",
            }
        )

    assert str(config_path.resolve()) not in str(error.value)
    assert not state_path.exists()
    assert review.read(1)["decisions"] == {}


def test_review_reopens_frozen_structure_value_when_identity_matches(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    current_change = {
        "field": "chapter_start_pages",
        "operation": "replace",
        "value": [1, 7],
    }
    _set_structure_change(root, "structure-a", current_change)
    frozen_decision = {
        "decision": "accept",
        "change": {
            "field": "chapter_start_pages",
            "operation": "replace",
            "value": [1, 3],
        },
    }
    state_path = root / "review-decisions.json"
    _write_review_state(
        config_path,
        state_path,
        decisions={"structure": {"structure-a": frozen_decision}},
    )

    review = Review.open(config_path, state_path=state_path)

    assert review.read(1)["decisions"] == {
        "structure": {"structure-a": frozen_decision}
    }


def test_review_rejects_structure_state_with_changed_field_or_operation(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "chapter_start_pages",
            "operation": "replace",
            "value": [1, 7],
        },
    )
    state_path = root / "review-decisions.json"
    invalid_state = {
        "decision": "accept",
        "change": {
            "field": "other_field",
            "operation": "replace",
            "value": [1, 3],
        },
    }
    _write_review_state(
        config_path,
        state_path,
        decisions={"structure": {"structure-a": invalid_state}},
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError) as error:
        Review.open(config_path, state_path=state_path)

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


def test_review_rejects_invalid_structure_history_before_without_mutation(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "chapter_start_pages",
            "operation": "replace",
            "value": [1, 7],
        },
    )
    state_path = root / "review-decisions.json"
    _write_review_state(
        config_path,
        state_path,
        decisions={
            "structure": {
                "structure-a": {
                    "decision": "ignore",
                    "reason": "current decision",
                }
            }
        },
        history=[
            {
                "kind": "structure",
                "key": "structure-a",
                "before": {
                    "decision": "accept",
                    "change": {
                        "field": "different_field",
                        "operation": "replace",
                        "value": [1, 3],
                    },
                },
            }
        ],
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError) as error:
        Review.open(config_path, state_path=state_path)

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


def test_review_persists_a_page_review_snapshot_by_canonical_page_key(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    snapshot = {
        "body": {
            "status": "review",
            "evidence": "body needs a second pass",
            "text_checks": ["body-z", "body-a", "body-z"],
        }
    }

    applied = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": snapshot,
        }
    )

    expected = {
        "decision": "review",
        "page": 1,
        "value": {
            "body": {
                "status": "review",
                "evidence": "body needs a second pass",
                "text_checks": ["body-a", "body-z"],
            }
        },
    }
    assert applied == expected
    assert review.read(1)["decisions"] == {"pages": {"1": expected}}
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted["decisions"] == {"visuals": {}, "pages": {"1": expected}}
    assert persisted["history"] == [{"kind": "page", "key": "1", "before": None}]


def test_review_persists_all_page_snapshot_categories_as_stable_deep_copies(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    snapshot = {
        "chapter": {
            "decision": "upsert",
            "article": {
                "title": "A chapter",
                "date": "",
                "start_page": 1,
                "end_page": 2,
                "strip_opening": True,
                "unknown_article_field": {"keep": ["this"]},
            },
        },
        "ocr": {
            "status": "review",
            "evidence": "two OCR findings need review",
            "finding_ids": ["finding-z", "finding-a", "finding-z"],
        },
        "body": {
            "status": "pass",
            "evidence": "body checks are present",
            "text_checks": ["body-z", "body-a", "body-a"],
        },
        "leakage": {
            "status": "pending",
            "evidence": "",
            "forbidden_text": ["leak-z", "leak-a", "leak-z"],
        },
    }

    applied = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": snapshot,
        }
    )

    expected = {
        "decision": "review",
        "page": 1,
        "value": {
            "chapter": {
                "decision": "upsert",
                "article": {
                    "title": "A chapter",
                    "date": "",
                    "start_page": 1,
                    "end_page": 2,
                    "strip_opening": True,
                    "unknown_article_field": {"keep": ["this"]},
                },
            },
            "ocr": {
                "status": "review",
                "evidence": "two OCR findings need review",
                "finding_ids": ["finding-a", "finding-z"],
            },
            "body": {
                "status": "pass",
                "evidence": "body checks are present",
                "text_checks": ["body-a", "body-z"],
            },
            "leakage": {
                "status": "pending",
                "evidence": "",
                "forbidden_text": ["leak-a", "leak-z"],
            },
        },
    }
    assert applied == expected
    applied["value"]["chapter"]["article"]["unknown_article_field"]["keep"].append(
        "return mutation"
    )
    snapshot["body"]["text_checks"].append("caller mutation")
    page_view = review.read(1)
    page_view["decisions"]["pages"]["1"]["value"]["ocr"]["finding_ids"].append(
        "view mutation"
    )
    assert review.read(1)["decisions"]["pages"]["1"] == expected
    assert json.loads(state_path.read_text(encoding="utf-8"))["decisions"]["pages"] == {
        "1": expected
    }


def test_review_allows_optional_article_fields_and_empty_page_check_lists(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    applied = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "upsert",
                    "article": {"title": "A chapter", "start_page": 1},
                },
                "ocr": {"status": "pending", "evidence": "", "finding_ids": []},
                "body": {"status": "pass", "evidence": "checked", "text_checks": []},
                "leakage": {
                    "status": "pass",
                    "evidence": "no leakage",
                    "forbidden_text": [],
                },
            },
        }
    )

    assert applied["value"] == {
        "chapter": {
            "decision": "upsert",
            "article": {"title": "A chapter", "start_page": 1},
        },
        "ocr": {"status": "pending", "evidence": "", "finding_ids": []},
        "body": {"status": "pass", "evidence": "checked", "text_checks": []},
        "leakage": {
            "status": "pass",
            "evidence": "no leakage",
            "forbidden_text": [],
        },
    }


def test_review_records_a_page_chapter_removal(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    applied = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "remove",
                    "reason": "confirmed continuation of the previous chapter",
                }
            },
        }
    )

    assert applied == {
        "decision": "review",
        "page": 1,
        "value": {
            "chapter": {
                "decision": "remove",
                "reason": "confirmed continuation of the previous chapter",
            }
        },
    }
    assert review.read(1)["decisions"] == {"pages": {"1": applied}}


def test_review_rejects_unknown_page_snapshot_section_fields_without_mutation(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    valid_article = {"title": "A chapter", "start_page": 1}
    invalid_values = [
        {
            "chapter": {
                "decision": "upsert",
                "article": valid_article,
                "reason": "unexpected",
            }
        },
        {
            "chapter": {
                "decision": "remove",
                "reason": "remove it",
                "article": valid_article,
            }
        },
        {
            "chapter": {
                "decision": "upsert",
                "article": {
                    "title": "A chapter",
                    "start_page": 1,
                    "date": 2026,
                },
            }
        },
        {
            "chapter": {
                "decision": "upsert",
                "article": {
                    "title": "A chapter",
                    "start_page": 1,
                    "strip_opening": 1,
                },
            }
        },
        {
            "body": {
                "status": "pending",
                "evidence": "",
                "text_checks": [],
                "text_check": [],
            }
        },
        {
            "ocr": {
                "status": "pending",
                "evidence": "",
                "finding_ids": [],
                "finding_id": "finding-a",
            }
        },
    ]

    for value in invalid_values:
        with pytest.raises(ReviewStateError):
            review.apply(
                {
                    "type": "page",
                    "page": 1,
                    "decision": "review",
                    "value": value,
                }
            )
        assert not state_path.exists()


def test_review_undoes_page_snapshot_after_reopening(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    first = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "body": {
                    "status": "pending",
                    "evidence": "",
                    "text_checks": ["first"],
                }
            },
        }
    )
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "body": {
                    "status": "review",
                    "evidence": "second pass",
                    "text_checks": ["second"],
                }
            },
        }
    )

    reopened = Review.open(config_path, state_path=state_path)
    assert reopened.undo() == first
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {
        "pages": {"1": first}
    }
    assert json.loads(state_path.read_text(encoding="utf-8"))["history"] == [
        {"kind": "page", "key": "1", "before": None}
    ]
    reopened_again = Review.open(config_path, state_path=state_path)
    assert reopened_again.undo() is None
    assert Review.open(config_path, state_path=state_path).read(1)["decisions"] == {}


def test_review_reads_configured_structure_and_check_evidence_by_page(
    tmp_path: Path,
) -> None:
    config_path, _root, input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    configured_articles = [
        {
            "title": "Chapter Z",
            "date": "",
            "start_page": 2,
            "end_page": 2,
            "strip_opening": True,
            "unknown_article_field": {"keep": "z"},
        },
        {
            "title": "Chapter A",
            "date": "2026",
            "start_page": 1,
            "strip_opening": False,
            "unknown_article_field": {"keep": "a"},
        },
    ]
    config["articles"] = configured_articles
    config["text_checks"] = [
        {"page": 2, "contains": "page two"},
        {"page": 1, "contains": "page z"},
        {"page": 1, "contains": "page a"},
        {"contains": "global z"},
        {"contains": "global a"},
    ]
    config["forbidden_text"] = ["forbidden z", "forbidden a"]
    _write_json(config_path, config)
    input_bytes[config_path] = config_path.read_bytes()

    review = Review.open(config_path)
    page_one = review.read(1, include=("structure", "checks"))
    page_two = review.read(2, include=("structure", "checks"))

    assert page_one["configured_articles"] == [configured_articles[1]]
    assert page_two["configured_articles"] == [configured_articles[0]]
    assert page_one["configured_text_checks"] == [
        {"page": 1, "contains": "page a"},
        {"page": 1, "contains": "page z"},
    ]
    assert page_one["global_text_checks"] == [
        {"contains": "global a"},
        {"contains": "global z"},
    ]
    assert page_one["configured_forbidden_text"] == [
        "forbidden a",
        "forbidden z",
    ]
    assert page_two["configured_text_checks"] == [
        {"page": 2, "contains": "page two"}
    ]
    assert page_two["global_text_checks"] == page_one["global_text_checks"]
    assert page_two["configured_forbidden_text"] == page_one[
        "configured_forbidden_text"
    ]

    page_one["configured_articles"][0]["unknown_article_field"]["keep"] = "changed"
    page_one["configured_text_checks"][0]["contains"] = "changed"
    page_one["global_text_checks"].append({"contains": "changed"})
    page_one["configured_forbidden_text"].append("changed")
    assert review.read(1, include=("structure", "checks"))[
        "configured_articles"
    ] == [configured_articles[1]]
    assert review.read(1, include=("structure", "checks"))["configured_text_checks"] == [
        {"page": 1, "contains": "page a"},
        {"page": 1, "contains": "page z"},
    ]
    assert not (config_path.parent / "review-decisions.json").exists()
    assert {path: path.read_bytes() for path in input_bytes} == input_bytes


def test_review_returns_empty_configured_check_evidence_for_legacy_config(
    tmp_path: Path,
) -> None:
    config_path, _root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_reports=False,
        write_state=False,
    )

    view = Review.open(config_path).read(1, include=("structure", "checks"))

    assert view["configured_articles"] == []
    assert view["configured_text_checks"] == []
    assert view["global_text_checks"] == []
    assert view["configured_forbidden_text"] == []


def test_review_keeps_persisted_ocr_finding_when_report_rerun_drops_it(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    decision = review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "ocr": {
                    "status": "review",
                    "evidence": "finding-a needs review",
                    "finding_ids": ["finding-a"],
                }
            },
        }
    )
    report_path = root / "work" / "review" / "ocr-quality.json"
    _write_json(
        report_path,
        {"findings": [{"finding_id": "finding-z", "page": 1}]},
    )

    reopened = Review.open(config_path, state_path=state_path)

    assert reopened.read(1)["decisions"] == {"pages": {"1": decision}}


def test_review_rejects_persisted_ocr_finding_that_moves_to_another_page(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "ocr": {
                    "status": "review",
                    "evidence": "finding-a needs review",
                    "finding_ids": ["finding-a"],
                }
            },
        }
    )
    report_path = root / "work" / "review" / "ocr-quality.json"
    _write_json(
        report_path,
        {"findings": [{"finding_id": "finding-a", "page": 2}]},
    )
    original_state = state_path.read_bytes()

    with pytest.raises(ReviewStateError, match="finding-a.*page 2") as error:
        Review.open(config_path, state_path=state_path)

    assert str(config_path.resolve()) not in str(error.value)
    assert str(state_path.resolve()) not in str(error.value)
    assert state_path.read_bytes() == original_state


def test_review_requires_new_ocr_findings_to_belong_to_the_review_page(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    with pytest.raises(ReviewStateError, match="finding-a.*page 1"):
        review.apply(
            {
                "type": "page",
                "page": 2,
                "decision": "review",
                "value": {
                    "ocr": {
                        "status": "review",
                        "evidence": "wrong page",
                        "finding_ids": ["finding-a"],
                    }
                },
            }
        )
    assert not state_path.exists()


def test_review_rejects_invalid_page_commands_without_partial_state(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    valid_body = {"status": "pending", "evidence": "", "text_checks": []}
    valid_article = {"title": "A chapter", "start_page": 1}
    invalid_commands = [
        {"type": "page", "page": True, "decision": "review", "value": {"body": valid_body}},
        {"type": "page", "page": 99, "decision": "review", "value": {"body": valid_body}},
        {"type": "page", "page": 1, "decision": "accept", "value": {"body": valid_body}},
        {"type": "page", "page": 1, "decision": "review", "value": {}},
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {"unknown": valid_body},
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {"decision": "upsert", "article": valid_article},
                "ocr": {"status": "pass", "evidence": "", "finding_ids": []},
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "upsert",
                    "article": {"title": "A chapter", "start_page": 2},
                }
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "upsert",
                    "article": {
                        "title": "A chapter",
                        "start_page": 1,
                        "end_page": 0,
                    },
                }
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {"chapter": {"decision": "remove", "reason": "   "}},
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "ocr": {
                    "status": "done",
                    "evidence": "invalid status",
                    "finding_ids": [],
                }
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "ocr": {
                    "status": "review",
                    "evidence": "missing finding",
                    "finding_ids": ["missing"],
                }
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "body": {
                    "status": "pass",
                    "evidence": "body checked",
                    "text_checks": ["ok", ""],
                }
            },
        },
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "leakage": {
                    "status": "pass",
                    "evidence": "leakage checked",
                    "forbidden_text": "not a list",
                }
            },
        },
    ]

    for command in invalid_commands:
        with pytest.raises(ReviewStateError) as error:
            review.apply(command)
        assert str(config_path.resolve()) not in str(error.value)
        assert str(state_path.resolve()) not in str(error.value)
        assert not state_path.exists()
        assert review.read(1)["decisions"] == {}


def test_review_rejects_invalid_persisted_page_state_without_mutation(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    valid_page = {
        "decision": "review",
        "page": 1,
        "value": {
            "body": {"status": "pending", "evidence": "", "text_checks": []}
        },
    }
    invalid_states = [
        ({"visuals": {}, "pages": []}, [], "pages mapping"),
        ({"visuals": {}, "pages": {"01": valid_page}}, [], "non-canonical current key"),
        ({"visuals": {}, "pages": {"99": valid_page}}, [], "missing current page"),
        (
            {
                "visuals": {},
                "pages": {
                    "1": {**valid_page, "page": 2},
                },
            },
            [],
            "current page mismatch",
        ),
        (
            {
                "visuals": {},
                "pages": {
                    "1": {**valid_page, "extra": True},
                },
            },
            [],
            "extra current field",
        ),
        (
            {
                "visuals": {},
                "pages": {
                    "1": {
                        "decision": "review",
                        "page": 1,
                        "value": {
                            "body": {
                                "status": "pass",
                                "evidence": "",
                                "text_checks": [],
                            }
                        },
                    }
                },
            },
            [],
            "invalid current snapshot",
        ),
        ({"visuals": {}, "pages": {"1": valid_page}}, [{"kind": "page", "key": "01", "before": None}], "non-canonical history key"),
        ({"visuals": {}, "pages": {"1": valid_page}}, [{"kind": "page", "key": "99", "before": None}], "missing history page"),
        (
            {"visuals": {}, "pages": {"1": valid_page}},
            [
                {
                    "kind": "page",
                    "key": "1",
                    "before": {**valid_page, "page": 2},
                }
            ],
            "invalid history before",
        ),
        (
            {"visuals": {}, "pages": {"1": valid_page}},
            [
                {
                    "kind": "page",
                    "key": "1",
                    "before": {
                        "decision": "review",
                        "page": 1,
                        "value": {
                            "ocr": {
                                "status": "review",
                                "evidence": "historical finding",
                                "finding_ids": ["finding-page-2"],
                            }
                        },
                    },
                }
            ],
            "history finding moved",
        ),
    ]

    for index, (decisions, history, _case_id) in enumerate(invalid_states):
        state_path = root / f"review-decisions-{index}.json"
        _write_review_state(
            config_path,
            state_path,
            decisions=decisions,
            history=history,
        )
        original_state = state_path.read_bytes()

        with pytest.raises(ReviewStateError) as error:
            Review.open(config_path, state_path=state_path)

        assert str(config_path.resolve()) not in str(error.value)
        assert str(state_path.resolve()) not in str(error.value)
        assert state_path.read_bytes() == original_state


def test_review_export_merges_review_decisions_without_mutating_inputs(
    tmp_path: Path,
) -> None:
    configured_visuals = [
        {
            **_sample_b_visual(
                "candidate-original",
                page=1,
                candidate_id="visual-z",
            ),
            "unknown_original": {"keep": ["candidate"]},
        },
        {
            **_sample_b_visual("manual-existing", page=2),
            "unknown_original": {"keep": ["manual"]},
        },
        _sample_b_visual("manual-remove", page=2),
    ]
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
        configured_visuals=configured_visuals,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.update(
        {
            "articles": [
                {
                    "title": "Original title",
                    "start_page": 1,
                    "unknown_article": {"keep": True},
                }
            ],
            "skip_pages": [2],
            "text_checks": [
                {"contains": "base check"},
                {"page": 1, "contains": "body-a"},
            ],
            "forbidden_text": ["base forbidden"],
            "ignored_visual_candidates": ["visual-a"],
            "ignored_structure_candidates": ["structure-z"],
            "unknown_nested": {"items": [{"preserve": "yes"}]},
        }
    )
    _write_json(config_path, config)
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "articles",
            "operation": "upsert",
            "value": {
                "title": "Suggested title",
                "start_page": 1,
                "end_page": 2,
                "strip_opening": True,
                "unknown_structure": {"keep": "suggestion"},
            },
        },
    )
    _set_structure_change(
        root,
        "structure-z",
        {"field": "skip_pages", "operation": "add", "value": 2},
    )
    _set_structure_change(
        root,
        "structure-other",
        {"field": "page_offset", "operation": "set", "value": 8},
    )

    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {
                **_sample_b_visual("candidate-new", page=1),
                "candidate_id": "visual-a",
                "unknown_decision": {"keep": "candidate"},
            },
        }
    )
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "confirmed decorative candidate",
        }
    )
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-existing",
            "decision": "upsert",
            "visual": {
                **_sample_b_visual("manual-existing", page=2, anchor_y=240),
                "caption": "Updated manual visual",
                "unknown_decision": {"keep": "manual"},
            },
        }
    )
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-new",
            "decision": "upsert",
            "visual": _sample_b_visual("manual-new", page=2),
        }
    )
    review.apply(
        {
            "type": "manual-visual",
            "visual_id": "manual-remove",
            "decision": "remove",
            "reason": "confirmed not a visual",
        }
    )
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-z",
            "decision": "accept",
        }
    )
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-other",
            "decision": "ignore",
            "reason": "confirmed no offset change",
        }
    )
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "upsert",
                    "article": {
                        "title": "Manual title",
                        "start_page": 1,
                        "unknown_page": {"keep": "page"},
                    },
                },
                "ocr": {
                    "status": "review",
                    "evidence": "finding reviewed",
                    "finding_ids": ["finding-a"],
                },
                "body": {
                    "status": "pass",
                    "evidence": "body checked",
                    "text_checks": ["body-z", "body-a"],
                },
                "leakage": {
                    "status": "pass",
                    "evidence": "leakage checked",
                    "forbidden_text": ["base forbidden", "leak-a"],
                },
            },
        }
    )

    original_config_bytes = config_path.read_bytes()
    original_state_bytes = state_path.read_bytes()
    destination = review.export("exports/result.json")

    assert destination == (root / "exports" / "result.json").resolve()
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert exported["unknown_nested"] == {"items": [{"preserve": "yes"}]}
    assert exported["skip_pages"] == [2]
    assert exported["ignored_visual_candidates"] == ["visual-z"]
    assert exported["ignored_structure_candidates"] == ["structure-other"]
    assert exported["articles"] == [
        {
            "title": "Manual title",
            "start_page": 1,
            "unknown_article": {"keep": True},
            "end_page": 2,
            "strip_opening": True,
            "unknown_structure": {"keep": "suggestion"},
            "unknown_page": {"keep": "page"},
        }
    ]
    assert [visual["id"] for visual in exported["visuals"]] == [
        "manual-existing",
        "candidate-new",
        "manual-new",
    ]
    assert exported["visuals"][0]["unknown_original"] == {"keep": ["manual"]}
    assert exported["visuals"][0]["unknown_decision"] == {"keep": "manual"}
    assert exported["text_checks"] == [
        {"contains": "base check"},
        {"page": 1, "contains": "body-a"},
        {"page": 1, "contains": "body-z"},
    ]
    assert exported["forbidden_text"] == ["base forbidden", "leak-a"]
    assert "ocr" not in exported
    assert "finding_ids" not in json.dumps(exported, ensure_ascii=False)
    assert config_path.read_bytes() == original_config_bytes
    assert state_path.read_bytes() == original_state_bytes
    assert review.read(1)["decisions"]["pages"]["1"]["value"]["ocr"][
        "finding_ids"
    ] == ["finding-a"]

    first_bytes = destination.read_bytes()
    assert review.export(destination, overwrite=True) == destination
    assert destination.read_bytes() == first_bytes


def test_review_export_applies_set_and_rejects_conflicting_structure_decisions(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "page_offset",
            "operation": "set",
            "value": 7,
            "unknown_change": {"keep": True},
        },
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    destination = review.export("set.json")
    assert json.loads(destination.read_text(encoding="utf-8"))["page_offset"] == 7

    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / "conflict",
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {"field": "page_offset", "operation": "set", "value": 7},
    )
    _set_structure_change(
        root,
        "structure-other",
        {"field": "page_offset", "operation": "set", "value": 8},
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    for candidate_id in ("structure-a", "structure-other"):
        review.apply(
            {
                "type": "structure",
                "candidate_id": candidate_id,
                "decision": "accept",
            }
        )
    with pytest.raises(ReviewStateError, match="conflicting structure"):
        review.export("conflict.json")
    assert not (root / "conflict.json").exists()


def test_review_export_materializes_missing_lists_only_when_decisions_need_them(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    for field_name in (
        "visuals",
        "articles",
        "skip_pages",
        "text_checks",
        "forbidden_text",
        "ignored_visual_candidates",
        "ignored_structure_candidates",
    ):
        config.pop(field_name, None)
    _write_json(config_path, config)
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "articles",
            "operation": "upsert",
            "value": {"title": "New article", "start_page": 1},
        },
    )
    _set_structure_change(
        root,
        "structure-z",
        {"field": "skip_pages", "operation": "add", "value": 2},
    )

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": _accepted_visual("visual-a"),
        }
    )
    for candidate_id in ("structure-a", "structure-z"):
        review.apply(
            {
                "type": "structure",
                "candidate_id": candidate_id,
                "decision": "accept",
            }
        )
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "body": {
                    "status": "pass",
                    "evidence": "body checked",
                    "text_checks": ["missing body check"],
                },
                "leakage": {
                    "status": "pass",
                    "evidence": "leakage checked",
                    "forbidden_text": ["missing forbidden text"],
                },
            },
        }
    )

    destination = review.export("missing-fields.json")
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert [visual["id"] for visual in exported["visuals"]] == ["table-revenue"]
    assert exported["articles"] == [{"title": "New article", "start_page": 1}]
    assert exported["skip_pages"] == [2]
    assert exported["text_checks"] == [
        {"page": 1, "contains": "missing body check"}
    ]
    assert exported["forbidden_text"] == ["missing forbidden text"]
    assert "ignored_visual_candidates" not in exported
    assert "ignored_structure_candidates" not in exported


@pytest.mark.parametrize("decision_mode", ["none", "ocr-only"])
def test_review_export_preserves_unrelated_articles_and_text_checks(
    tmp_path: Path,
    decision_mode: str,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / decision_mode,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    articles = [
        {
            "title": "Later article",
            "start_page": 2,
            "unknown_article": {"position": "first"},
        },
        {
            "title": "Earlier article",
            "start_page": 1,
            "unknown_article": {"position": "second"},
        },
    ]
    text_checks = [
        {
            "page": 1,
            "contains": "unchanged check",
            "unknown_first": {"keep": True},
        },
        {
            "page": 1,
            "contains": "unchanged check",
            "unknown_second": {"keep": True},
        },
    ]
    config["articles"] = articles
    config["text_checks"] = text_checks
    _write_json(config_path, config)

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    if decision_mode == "ocr-only":
        review.apply(
            {
                "type": "page",
                "page": 1,
                "decision": "review",
                "value": {
                    "ocr": {
                        "status": "review",
                        "evidence": "finding reviewed",
                        "finding_ids": ["finding-a"],
                    }
                },
            }
        )

    destination = review.export(f"preserved-{decision_mode}.json")
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert {
        "articles": exported["articles"],
        "text_checks": exported["text_checks"],
    } == {
        "articles": articles,
        "text_checks": text_checks,
    }


def test_review_export_keeps_v1_without_upgrade_and_migrates_only_explicitly(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    legacy_visual = _sample_b_visual(
        "legacy-visual",
        page=1,
        candidate_id="visual-a",
    )
    legacy_visual.pop("text_exclusion_boxes")
    legacy_visual.pop("anchor_y")
    legacy_visual["region"] = [100, 300]
    legacy_visual["legacy_unknown"] = {"preserve": True}
    config["schema_version"] = 1
    config["visuals"] = [legacy_visual]
    _write_json(config_path, config)

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    unchanged = review.export("legacy.json")
    unchanged_config = json.loads(unchanged.read_text(encoding="utf-8"))
    assert unchanged_config["schema_version"] == 1
    assert unchanged_config["visuals"][0]["region"] == [100, 300]

    migrated_only = review.export("migrated-only.json", upgrade_v1=True)
    migrated_only_config = json.loads(migrated_only.read_text(encoding="utf-8"))
    assert migrated_only_config["schema_version"] == 2
    migrated_only_visual = migrated_only_config["visuals"][0]
    assert migrated_only_visual["text_exclusion_boxes"] == [[0, 100, 600, 300]]
    assert migrated_only_visual["anchor_y"] == 100
    assert "region" not in migrated_only_visual

    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-a",
            "decision": "accept",
            "visual": {
                **_accepted_visual("visual-a"),
                "id": "migrated-visual",
            },
        }
    )
    with pytest.raises(ReviewStateError, match="upgrade_v1"):
        review.export("blocked-v1.json")
    assert not (root / "blocked-v1.json").exists()

    upgraded = review.export("upgraded.json", upgrade_v1=True)
    upgraded_config = json.loads(upgraded.read_text(encoding="utf-8"))
    assert upgraded_config["schema_version"] == 2
    migrated = upgraded_config["visuals"][0]
    assert migrated["id"] == "migrated-visual"
    assert migrated["text_exclusion_boxes"] == [[50, 100, 350, 400]]
    assert migrated["anchor_y"] == 100
    assert "region" not in migrated
    assert migrated["legacy_unknown"] == {"preserve": True}


def test_review_export_rejects_v1_blank_caption_during_explicit_upgrade(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    legacy_visual = _sample_b_visual("legacy-blank", page=1)
    legacy_visual.pop("text_exclusion_boxes")
    legacy_visual.pop("anchor_y")
    legacy_visual["region"] = [100, 300]
    legacy_visual["caption"] = "   "
    config["schema_version"] = 1
    config["visuals"] = [legacy_visual]
    _write_json(config_path, config)

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    with pytest.raises(ReviewStateError, match="caption"):
        review.export("blank-upgrade.json", upgrade_v1=True)
    assert not (root / "blank-upgrade.json").exists()


def test_review_export_protects_inputs_and_cleans_failed_atomic_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)

    existing = root / "existing.json"
    existing.write_bytes(b"sentinel")
    with pytest.raises(ReviewStateError, match="already exists"):
        review.export(existing)
    assert existing.read_bytes() == b"sentinel"

    protected = _protected_paths(root)
    protected["state"] = state_path
    protected["state_lock"] = root / ".review-decisions.json.lock"
    for protected_path in protected.values():
        with pytest.raises(ReviewStateError):
            review.export(protected_path, overwrite=True)
    assert existing.read_bytes() == b"sentinel"

    destination = root / "atomic.json"

    def fail_replace(_source: str, _destination: str) -> None:
        raise OSError("synthetic replace failure")

    monkeypatch.setattr(review_state_module.os, "replace", fail_replace)
    with pytest.raises(ReviewStateError, match="cannot write export"):
        review.export(destination, overwrite=True)
    assert not destination.exists()
    assert not list(root.glob(".atomic.json.*.tmp"))


@pytest.mark.parametrize(
    "destination",
    [
        Path("work/review"),
        Path("work/review/deep/missing/result.json"),
        Path("work/config-history"),
        Path("work/config-history/deep/missing/result.json"),
        Path("config-history/deep/result.json"),
    ],
)
def test_review_export_rejects_audit_directory_targets_but_allows_state_file(
    tmp_path: Path,
    destination: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    state_path = root / "work" / "review" / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "audit directory protection",
        }
    )
    assert state_path.exists()

    destination_path = root / destination
    with pytest.raises(ReviewStateError, match="audit directory") as error:
        review.export(destination_path, overwrite=True)
    assert str(destination_path.resolve()) not in str(error.value)
    if destination_path.name == "review" and destination_path.exists():
        assert destination_path.is_dir()
    else:
        assert not destination_path.exists()


def test_review_export_rejects_audit_symlink_path_before_writing_outside(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    review = Review.open(config_path)
    review_dir = root / "work" / "review"
    outside_dir = root / "external-exports"
    outside_dir.mkdir()
    link = review_dir / "out-link"
    try:
        link.symlink_to(outside_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symbolic links are unavailable")

    destination = link / "result.json"
    with pytest.raises(ReviewStateError, match="audit directory") as error:
        review.export(destination)

    assert str(root.resolve()) not in str(error.value)
    assert not (outside_dir / "result.json").exists()


def test_review_export_rejects_real_symlink_target_inside_audit_directory(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(tmp_path)
    review = Review.open(config_path)
    review_dir = root / "work" / "review"
    link = root / "external-review-link"
    try:
        link.symlink_to(review_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symbolic links are unavailable")

    destination = link / "result.json"
    with pytest.raises(ReviewStateError, match="audit directory") as error:
        review.export(destination)

    assert str(root.resolve()) not in str(error.value)
    assert not (review_dir / "result.json").exists()


def test_review_export_rejects_config_or_state_fingerprint_drift(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["unknown_field"]["must_survive"] = False
    _write_json(config_path, config)
    with pytest.raises(ReviewStateError, match="config changed"):
        review.export("config-drift.json")
    assert not (root / "config-drift.json").exists()

    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / "state-drift",
        write_state=False,
    )
    state_path = root / "review-decisions.json"
    review = Review.open(config_path, state_path=state_path)
    review.apply(
        {
            "type": "visual",
            "candidate_id": "visual-z",
            "decision": "ignore",
            "reason": "state drift setup",
        }
    )
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["revision"] += 1
    _write_json(state_path, state)
    with pytest.raises(ReviewStateError, match="review state changed"):
        review.export("state-drift.json")
    assert not (root / "state-drift.json").exists()


def test_review_export_rejects_unknown_structure_operations_and_bad_types(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {"field": "skip_pages", "operation": "replace", "value": 3},
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    with pytest.raises(ReviewStateError, match="operation"):
        review.export("bad-operation.json")
    assert not (root / "bad-operation.json").exists()

    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / "bad-type",
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["skip_pages"] = "not a list"
    _write_json(config_path, config)
    _set_structure_change(
        root,
        "structure-a",
        {"field": "skip_pages", "operation": "add", "value": 2},
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    with pytest.raises(ReviewStateError, match="list"):
        review.export("bad-type.json")
    assert not (root / "bad-type.json").exists()


def test_review_export_sorts_articles_after_all_merges_and_rejects_duplicate_starts(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "articles",
            "operation": "upsert",
            "value": {
                "title": "Later article",
                "start_page": 2,
            },
        },
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "chapter": {
                    "decision": "upsert",
                    "article": {"title": "Earlier article", "start_page": 1},
                }
            },
        }
    )
    destination = review.export("sorted-articles.json")
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert [article["start_page"] for article in exported["articles"]] == [1, 2]

    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / "duplicate",
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["articles"] = [
        {"title": "First", "start_page": 1},
        {"title": "Duplicate", "start_page": 1},
    ]
    _write_json(config_path, config)
    _set_structure_change(
        root,
        "structure-a",
        {
            "field": "articles",
            "operation": "upsert",
            "value": {"title": "Added article", "start_page": 2},
        },
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "structure",
            "candidate_id": "structure-a",
            "decision": "accept",
        }
    )
    with pytest.raises(ReviewStateError, match="duplicate.*start_page|not unique"):
        review.export("duplicate-articles.json")
    assert not (root / "duplicate-articles.json").exists()


def test_review_export_dedupes_page_body_by_page_and_text_and_keeps_unknown_fields(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["text_checks"] = [
        {
            "page": 1,
            "contains": "body check",
            "unknown_first": {"keep": True},
        },
        {
            "page": 1,
            "contains": "body check",
            "unknown_second": {"keep": True},
        },
    ]
    _write_json(config_path, config)
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "page",
            "page": 1,
            "decision": "review",
            "value": {
                "body": {
                    "status": "pass",
                    "evidence": "body checked",
                    "text_checks": ["new body check"],
                }
            },
        }
    )

    destination = review.export("semantic-body-check.json")
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert exported["text_checks"] == [
        {
            "page": 1,
            "contains": "body check",
            "unknown_first": {"keep": True},
            "unknown_second": {"keep": True},
        },
        {"page": 1, "contains": "new body check"},
    ]


@pytest.mark.parametrize("mode", ["candidate", "manual"])
def test_review_export_allows_non_empty_v1_caption_completion_by_review_decision(
    tmp_path: Path,
    mode: str,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / mode,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if mode == "candidate":
        legacy_visual = _sample_b_visual(
            "legacy-candidate",
            page=1,
            candidate_id="visual-a",
        )
    else:
        legacy_visual = _sample_b_visual("legacy-manual", page=1)
    legacy_visual.pop("text_exclusion_boxes")
    legacy_visual.pop("anchor_y")
    legacy_visual["region"] = [100, 300]
    legacy_visual["caption"] = ""
    config["schema_version"] = 1
    config["visuals"] = [legacy_visual]
    _write_json(config_path, config)

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    if mode == "candidate":
        review.apply(
            {
                "type": "visual",
                "candidate_id": "visual-a",
                "decision": "accept",
                "visual": _accepted_visual("visual-a"),
            }
        )
    else:
        review.apply(
            {
                "type": "manual-visual",
                "visual_id": "legacy-manual",
                "decision": "upsert",
                "visual": _sample_b_visual("legacy-manual", page=1),
            }
        )

    destination = review.export("completed-v1.json", upgrade_v1=True)
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert exported["visuals"][0]["caption"] == (
        "Revenue table" if mode == "candidate" else "Sample B figure"
    )
    assert "region" not in exported["visuals"][0]
    assert exported["visuals"][0]["text_exclusion_boxes"]


def test_review_export_false_never_replaces_target_created_after_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    destination = root / "raced.json"

    def reserve_raced_target(_source: str, target: str) -> None:
        Path(target).write_bytes(b"raced target")
        raise FileExistsError(target)

    monkeypatch.setattr(review_state_module.os, "link", reserve_raced_target)
    with pytest.raises(ReviewStateError, match="already exists"):
        review.export(destination)
    assert destination.read_bytes() == b"raced target"
    assert not list(root.glob(".raced.json.*.tmp"))


@pytest.mark.parametrize(
    ("candidate_id", "operation", "value"),
    [
        ("structure-z", "add", 3),
        ("structure-a", "set", [3]),
    ],
)
def test_review_export_rejects_structure_skip_pages_outside_manifest(
    tmp_path: Path,
    candidate_id: str,
    operation: str,
    value: Any,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path / operation,
        write_state=False,
    )
    _set_structure_change(
        root,
        candidate_id,
        {"field": "skip_pages", "operation": operation, "value": value},
    )
    review = Review.open(config_path, state_path=root / "review-decisions.json")
    review.apply(
        {
            "type": "structure",
            "candidate_id": candidate_id,
            "decision": "accept",
        }
    )
    with pytest.raises(ReviewStateError, match="page 3"):
        review.export("outside-page.json")
    assert not (root / "outside-page.json").exists()


def test_review_export_rejects_v1_upgrade_when_migrated_region_exceeds_v2_limit(
    tmp_path: Path,
) -> None:
    config_path, root, _input_bytes = _build_review_fixture(
        tmp_path,
        write_state=False,
    )
    config = json.loads(config_path.read_text(encoding="utf-8"))
    legacy_visual = _sample_b_visual("legacy-wide", page=1)
    legacy_visual.pop("text_exclusion_boxes")
    legacy_visual.pop("anchor_y")
    legacy_visual["region"] = [0, 700]
    config["schema_version"] = 1
    config["visuals"] = [legacy_visual]
    _write_json(config_path, config)

    review = Review.open(config_path, state_path=root / "review-decisions.json")
    with pytest.raises(ReviewStateError, match="75%"):
        review.export("wide-upgrade.json", upgrade_v1=True)
    assert not (root / "wide-upgrade.json").exists()

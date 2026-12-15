from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from ebooklib import epub
from PIL import Image, ImageDraw
import pymupdf

from tests.support.end_to_end_book import create_end_to_end_book
from tests.support.fixture_factory import build_fixture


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

import prepare_scan  # noqa: E402
from review_server import ReviewRequestHandler, create_server  # noqa: E402
from review_state import Review  # noqa: E402
import visual_detection  # noqa: E402


def _python() -> str:
    return os.environ.get("SCAN_PDF_EPUB_PYTHON", sys.executable)


def _run(
    command: list[str], cwd: Path = REPO_ROOT, expect_ok: bool = True
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    if expect_ok:
        assert result.returncode == 0, result.stderr or result.stdout
    return result


def test_prepare_scan_cli_flags_and_blank_detection(tmp_path: Path) -> None:
    help_result = _run([_python(), str(SCRIPTS_DIR / "prepare_scan.py"), "--help"])
    assert "--workers" in help_result.stdout
    assert "--use-cls" in help_result.stdout
    assert "--no-cls" in help_result.stdout
    assert "--intra-threads" in help_result.stdout

    blank = Image.new("RGB", (400, 600), "white")
    non_blank = Image.new("RGB", (400, 600), "white")
    for x in range(50, 250):
        for y in range(50, 250):
            non_blank.putpixel((x, y), (0, 0, 0))
    assert prepare_scan._is_blank_image(blank) is True
    assert prepare_scan._is_blank_image(non_blank) is False

    # Verify deterministic manifest on a multi-page PDF with --workers 1 vs 2
    pdf_path = tmp_path / "sample.pdf"
    pages_img = [Image.new("RGB", (400, 600), "white") for _ in range(4)]
    pages_img[0].save(pdf_path, save_all=True, append_images=pages_img[1:])

    work1 = tmp_path / "work1"
    work2 = tmp_path / "work2"
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "prepare_scan.py"),
            str(pdf_path),
            "--work-dir",
            str(work1),
            "--ocr-mode",
            "embedded",
            "--workers",
            "1",
            "--no-cls",
        ]
    )
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "prepare_scan.py"),
            str(pdf_path),
            "--work-dir",
            str(work2),
            "--ocr-mode",
            "embedded",
            "--workers",
            "2",
            "--use-cls",
        ]
    )
    m1 = json.loads((work1 / "manifest.json").read_text(encoding="utf-8"))
    m2 = json.loads((work2 / "manifest.json").read_text(encoding="utf-8"))
    assert m1["page_count"] == 4
    assert m2["page_count"] == 4
    assert [p["page"] for p in m1["pages"]] == [1, 2, 3, 4]
    assert [p["page"] for p in m2["pages"]] == [1, 2, 3, 4]


def test_inspect_scan_with_reports_and_parallel_workers(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    result = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "inspect_scan.py"),
            str(bundle.manifest_path),
            "--workers",
            "2",
            "--with-reports",
        ],
        cwd=bundle.root,
    )
    assert "visual candidates:" in result.stdout
    assert (bundle.root / "inspection.json").is_file()
    assert (bundle.root / "book-config.json").is_file()
    assert (bundle.root / "review" / "ocr-quality.json").is_file()
    assert (bundle.root / "review" / "ocr-quality.md").is_file()
    assert (bundle.root / "review" / "structure-suggestions.json").is_file()
    assert (bundle.root / "review" / "structure-suggestions.md").is_file()
    assert list((bundle.root / "review" / "all-pages").glob("pages-*.png"))


def test_review_session_summary_matches_read_fallback(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "inspect_scan.py"),
            str(bundle.manifest_path),
            "--with-reports",
        ],
        cwd=bundle.root,
    )
    config_path = bundle.root / "book-config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    ignored_visual = frozenset(config.get("ignored_visual_candidates", []))
    ignored_structure = frozenset(config.get("ignored_structure_candidates", []))

    review = Review.open(config_path, state_path=bundle.root / "review" / "state.json")

    def assert_matches() -> None:
        summaries, pending_total, can_undo = review.session_summary(
            ignored_visual, ignored_structure
        )
        assert can_undo == review.can_undo

        class _Dummy:
            class _Ctx:
                ignored_visual_candidates = ignored_visual
                ignored_structure_candidates = ignored_structure

            context = _Ctx()
            _candidate_state = classmethod(ReviewRequestHandler._candidate_state.__func__)
            _decision_map = staticmethod(ReviewRequestHandler._decision_map)
            _candidate_id = staticmethod(ReviewRequestHandler._candidate_id)

        dummy = _Dummy()
        expected_summaries = []
        expected_pending: set[tuple[str, str, str]] = set()
        for page_num in sorted(review._pages):
            view = review.read(page_num, include=("visuals", "structure"))
            cand_count, pend_count, acc_count, ign_count = ReviewRequestHandler._page_counts(
                dummy, view  # type: ignore[arg-type]
            )
            expected_pending.update(
                ReviewRequestHandler._pending_candidate_keys(
                    dummy, view, page_number=page_num  # type: ignore[arg-type]
                )
            )
            if cand_count == 0:
                status = "empty"
            elif pend_count:
                status = "pending"
            elif acc_count:
                status = "accepted"
            elif ign_count == cand_count:
                status = "ignored"
            else:
                status = "accepted"
            expected_summaries.append(
                {
                    "number": page_num,
                    "status": status,
                    "pending_count": pend_count,
                    "candidate_count": cand_count,
                }
            )
        assert summaries == expected_summaries
        assert pending_total == len(expected_pending)

    assert_matches()

    first_candidate = review._visual_candidates[0]["candidate_id"]
    review.apply(
        {
            "type": "visual",
            "candidate_id": first_candidate,
            "decision": "ignore",
            "reason": "test ignore",
        }
    )
    assert_matches()


def test_build_epub_crop_cache_and_invalidation(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    epub_path = book.output_epub
    cache_path = book.root / "visuals" / ".crop-cache.json"

    _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(book.config)])
    assert cache_path.is_file()
    first_sha = hashlib.sha256(epub_path.read_bytes()).hexdigest()

    # Second build should hit cache and produce identical bytes
    _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(book.config)])
    second_sha = hashlib.sha256(epub_path.read_bytes()).hexdigest()
    assert first_sha == second_sha

    # Modify a crop coordinate and verify cache invalidates and rebuilds cleanly
    config = json.loads(book.config.read_text(encoding="utf-8"))
    for visual in config["visuals"]:
        if visual.get("enabled"):
            visual["crop"][2] = max(visual["crop"][0] + 220, visual["crop"][2] - 2)
            break
    book.config.write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(book.config)])
    third_sha = hashlib.sha256(epub_path.read_bytes()).hexdigest()
    assert third_sha != first_sha


def test_validate_epub_skip_external_flag(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(book.config)])

    ok_result = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "validate_epub.py"),
            str(book.config),
            "--skip-external",
        ]
    )
    assert "external validation skipped (--skip-external)" in ok_result.stdout

    conflict_result = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "validate_epub.py"),
            str(book.config),
            "--skip-external",
            "--require-epubcheck",
        ],
        expect_ok=False,
    )
    assert conflict_result.returncode != 0


def test_prepare_scan_ocr_backend_and_gpu_worker_defaults() -> None:
    help_result = _run([_python(), str(SCRIPTS_DIR / "prepare_scan.py"), "--help"])
    assert "--ocr-backend" in help_result.stdout
    for choice in ("auto", "cpu", "cuda", "directml", "openvino"):
        assert choice in help_result.stdout
    assert prepare_scan._resolve_workers(0, backend="cuda") == 1
    assert prepare_scan._resolve_workers(0, backend="directml") == 1
    assert prepare_scan._resolve_workers(2, backend="cuda") == 2


def test_build_epub_emits_page_list_and_supports_visual_dpi(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    # Create a real matching source PDF so --visual-dpi 240 renders on demand
    pdf_path = book.root / "source.pdf"
    doc = pymupdf.open()
    for idx in range(len(book.page_images)):
        page = doc.new_page(width=600, height=800)
        page.insert_text((72, 100), f"Synthetic PDF page {idx + 1}")
        if idx == 0:
            page.draw_rect(pymupdf.Rect(100, 300, 500, 500), color=(0, 0, 0), fill=(0.2, 0.4, 0.7))
    doc.save(pdf_path)
    doc.close()

    manifest = json.loads(book.manifest.read_text(encoding="utf-8"))
    manifest["source_pdf"] = "source.pdf"
    manifest["dpi"] = 144
    book.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    config = json.loads(book.config.read_text(encoding="utf-8"))
    config["visual_dpi"] = 240
    book.config.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(book.config), "--visual-dpi", "240"])
    _run([_python(), str(SCRIPTS_DIR / "validate_epub.py"), str(book.config), "--skip-external"])

    import zipfile

    with zipfile.ZipFile(book.output_epub) as zf:
        nav = zf.read("EPUB/nav.xhtml").decode("utf-8")
        assert "epub:type='page-list'" in nav
        assert "#page-0001" in nav
    parsed = epub.read_epub(str(book.output_epub))
    assert list(parsed.get_items_of_type(9))


def test_review_apply_batch_and_undo(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    _run(
        [
            _python(),
            str(SCRIPTS_DIR / "inspect_scan.py"),
            str(bundle.manifest_path),
            "--with-reports",
        ],
        cwd=bundle.root,
    )
    config_path = bundle.root / "book-config.json"
    state_path = bundle.root / "review" / "state.json"

    review = Review.open(config_path, state_path=state_path)
    struct_ids = [c["candidate_id"] for c in review._structure_candidates]
    visual_ids = [c["candidate_id"] for c in review._visual_candidates[:2]]
    assert len(struct_ids) >= 1 and len(visual_ids) >= 2
    batch_commands = [
        {"type": "structure", "candidate_id": cid, "decision": "accept"}
        for cid in struct_ids
    ] + [
        {"type": "visual", "candidate_id": cid, "decision": "ignore", "reason": "batch test"}
        for cid in visual_ids
    ]

    server = create_server(config_path, state_path=state_path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"{server.base_url}/api/apply-batch",
            data=json.dumps({"commands": batch_commands}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert len(payload["decisions"]) == len(batch_commands)
    finally:
        server.shutdown()
        server.server_close()

    reopened = Review.open(config_path, state_path=state_path)
    assert len(reopened._state["decisions"]["structure"]) == len(struct_ids)
    assert len(reopened._state["decisions"]["visuals"]) == len(visual_ids)
    reopened.undo()
    assert len(reopened._state["decisions"]["visuals"]) == len(visual_ids) - 1


def test_visual_detection_numpy_matches_pillow_fallback(tmp_path: Path, monkeypatch) -> None:
    img_path = tmp_path / "page.png"
    img = Image.new("RGB", (600, 800), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((120, 220, 480, 520), fill=(40, 90, 140), outline="black", width=3)
    img.save(img_path)

    page = {"page": 1, "image": str(img_path)}
    payload = {"pdf_width": 600.0, "pdf_height": 800.0, "lines": []}

    fast_candidates = visual_detection.detect_visual_candidates(page, payload)
    monkeypatch.setattr(visual_detection, "np", None)
    monkeypatch.setattr(visual_detection, "ndi", None)
    fallback_candidates = visual_detection.detect_visual_candidates(page, payload)

    assert len(fast_candidates) == len(fallback_candidates) == 1
    assert fast_candidates[0]["box"] == fallback_candidates[0]["box"]
    assert fast_candidates[0]["kind"] == fallback_candidates[0]["kind"]


def test_build_epub_rejects_invalid_front_matter_and_unordered_articles(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    base_config = json.loads(book.config.read_text(encoding="utf-8"))

    bad_front = json.loads(json.dumps(base_config))
    bad_front["content_start_page"] = 2
    bad_front["front_matter"] = [{"title": "序", "start_page": 1, "end_page": 2}]
    bad_front_path = tmp_path / "bad_front.json"
    bad_front_path.write_text(json.dumps(bad_front, ensure_ascii=False, indent=2), encoding="utf-8")
    front_res = _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(bad_front_path)], expect_ok=False)
    assert front_res.returncode != 0
    assert "front_matter" in front_res.stderr

    bad_articles = json.loads(json.dumps(base_config))
    bad_articles["articles"] = [
        {"title": "第二篇", "start_page": 2},
        {"title": "第一篇", "start_page": 1},
    ]
    bad_articles_path = tmp_path / "bad_articles.json"
    bad_articles_path.write_text(json.dumps(bad_articles, ensure_ascii=False, indent=2), encoding="utf-8")
    art_res = _run([_python(), str(SCRIPTS_DIR / "build_epub.py"), str(bad_articles_path)], expect_ok=False)
    assert art_res.returncode != 0
    assert "articles" in art_res.stderr


def test_build_epub_verify_reproducible_flag(tmp_path: Path) -> None:
    book = create_end_to_end_book(tmp_path / "book")
    res = _run(
        [
            _python(),
            str(SCRIPTS_DIR / "build_epub.py"),
            str(book.config),
            "--verify-reproducible",
        ]
    )
    assert "reproducible OK" in res.stdout

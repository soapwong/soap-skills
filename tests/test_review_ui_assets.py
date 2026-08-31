from __future__ import annotations

import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "assets"
    / "review-ui"
)


def _read(name: str) -> str:
    return (UI_DIR / name).read_text(encoding="utf-8")


def test_production_review_ui_has_only_the_declared_offline_assets() -> None:
    assert {path.name for path in UI_DIR.iterdir()} == {
        "index.html",
        "app.js",
        "styles.css",
        "lucide-icons.js",
        "LICENSE-lucide.txt",
    }


def test_review_ui_is_chinese_semantic_and_has_the_three_workspaces() -> None:
    html = _read("index.html")

    assert '<html lang="zh-CN">' in html
    assert '<main id="app"' in html
    for marker in (
        'id="page-list"',
        'id="page-canvas"',
        'id="inspector"',
        'id="inspector-tabs"',
        'id="tab-visual"',
        'id="tab-structure"',
        'id="tab-checks"',
        'id="workspace-tabs"',
        'id="export-dialog"',
        'id="export-form"',
    ):
        assert marker in html
    assert 'data-workspace="pages"' in html
    assert 'data-workspace="canvas"' in html
    assert 'data-workspace="review"' in html
    assert 'id="destination"' in html
    assert 'name="overwrite"' in html
    assert 'name="upgrade_v1"' in html
    assert 'aria-live="polite"' in html
    assert 'aria-live="assertive"' in html


def test_review_ui_does_not_promote_the_prototype_or_private_book_data() -> None:
    source = "\n".join(_read(name) for name in ("index.html", "app.js", "styles.css"))
    lowered = source.lower()

    for forbidden in (
        "prototype",
        "mock",
        "synthetic",
        "variant",
        "a/b/c",
        "private-book-title",
        "private-source-marker",
        "private-ocr-sentence",
        "c:/users/",
        "c:\\users\\",
        "/users/",
        "/home/",
        "image_path",
    ):
        assert forbidden.lower() not in lowered


def test_review_ui_is_offline_and_uses_only_same_origin_api_calls() -> None:
    html = _read("index.html")
    app = _read("app.js")

    assert 'href="styles.css"' in html
    assert 'src="lucide-icons.js"' in html
    assert re.search(r"fetch\(\s*['\"]/(?:api/)", app)
    assert 'fetch("/api/session"' in app or "fetch('/api/session'" in app
    for endpoint in ("/api/pages/", "/api/apply", "/api/undo", "/api/export"):
        assert endpoint in app
    assert "https://" not in html + app
    assert "http://" not in html + app
    assert "unpkg" not in (html + app).lower()
    assert "cdn." not in (html + app).lower()
    for forbidden in ("localStorage", "sessionStorage", "indexedDB", "WebSocket"):
        assert forbidden not in app


def test_review_ui_carries_the_review_apply_command_shapes() -> None:
    app = _read("app.js")

    for command_type in ("visual", "manual-visual", "structure", "page"):
        assert f'type: "{command_type}"' in app
    for decision in ("accept", "ignore", "upsert", "remove", "review"):
        assert f'decision: "{decision}"' in app
    for field in (
        "candidate_id",
        "visual_id",
        "proposed_change",
        "text_exclusion_boxes",
        "anchor_y",
        "finding_ids",
        "text_checks",
        "forbidden_text",
    ):
        assert field in app
    assert "overwrite" in app and "upgrade_v1" in app
    assert "JSON.stringify" in app


def test_review_ui_has_geometry_editing_and_keyboard_contracts() -> None:
    app = _read("app.js")

    for marker in (
        "pointerdown",
        "pointermove",
        "pointerup",
        "data-handle",
        "crop",
        "exclude",
        "select",
        "Delete",
        "Escape",
        "ArrowLeft",
        "ArrowRight",
        "ctrlKey",
        "metaKey",
        "ZoomIn",
        "ZoomOut",
    ):
        assert marker in app
    assert "70" in app and "160" in app
    assert "page.width" in app or "pageData.width" in app
    assert "page.height" in app or "pageData.height" in app


def test_review_ui_exposes_required_review_fields_and_evidence_states() -> None:
    source = _read("app.js")

    for field in (
        "caption",
        "crop",
        "text_exclusion_boxes",
        "anchor_y",
        "configured_visuals",
        "manual_visuals",
        "structure_candidates",
        "configured_articles",
        "ocr_findings",
        "configured_text_checks",
        "global_text_checks",
        "configured_forbidden_text",
        "evidence",
        "pending",
        "pass",
        "review",
    ):
        assert field in source
    assert "不要猜" in source or "不能为空" in source


def test_review_ui_keeps_stale_candidate_markers_on_configured_visuals() -> None:
    app = _read("app.js")

    assert "function hasCurrentVisualCandidate" in app
    assert "candidateId && hasCurrentVisualCandidate(candidateId)" in app
    assert "context.entry && context.entry.candidateId" in app


def test_review_ui_clears_stale_errors_before_export_retry() -> None:
    app = _read("app.js")

    assert re.search(
        r"function exportConfig\(event\)\s*\{\s*event\.preventDefault\(\);\s*clearErrors\(\);",
        app,
    )


def test_review_ui_preserves_anchor_when_redrawing_an_existing_crop() -> None:
    app = _read("app.js")

    assert re.search(
        r"var hadValidCrop = validBox\(draft\.crop\);.*?"
        r"if \(!hadValidCrop && !Number\.isFinite\(Number\(draft\.anchor_y\)\)\) \{\s*"
        r"draft\.anchor_y = box\[1\];",
        app,
        re.DOTALL,
    )


def test_review_ui_prioritizes_explicit_draw_mode_over_existing_regions() -> None:
    app = _read("app.js")
    pointer_down = app[app.index("function onCanvasPointerDown") : app.index("function onCanvasPointerMove")]

    assert pointer_down.index('state.mode === "crop"') < pointer_down.index("if (handle && region)")
    assert pointer_down.index('state.mode === "exclude"') < pointer_down.index("if (region)")


def test_review_ui_disables_every_editable_control_while_busy() -> None:
    app = _read("app.js")
    busy_block = re.search(
        r"function updateBusyState\(\) \{(?P<body>.*?)\n  \}",
        app,
        re.DOTALL,
    )

    assert busy_block is not None
    for control in ("button", "input", "select", "textarea"):
        assert control in busy_block.group("body")
    assert "data-fixed-disabled" in busy_block.group("body")
    assert "state.busy" in busy_block.group("body")


def test_review_ui_blocks_keyboard_mutations_while_busy() -> None:
    app = _read("app.js")

    assert re.search(
        r"if \(state\.busy\) \{\s*return;\s*\}\s*"
        r"if \(isEditingTarget\(event\.target\)\)",
        app,
    )


def test_review_ui_keeps_same_page_panels_mounted_and_resets_on_page_load() -> None:
    app = _read("app.js")

    assert "function resetInspectorPanels" in app
    assert "resetInspectorPanels();" in app
    assert "data-render-key" in app
    assert re.search(
        r"if \(shouldRender\) \{\s*"
        r"panel\.innerHTML = panels\[name\]\(\);",
        app,
        re.DOTALL,
    )
    assert 'panel.innerHTML = active ? panels[name]() : "";' not in app


def test_review_ui_serializes_export_through_the_busy_latch() -> None:
    app = _read("app.js")
    export_block = re.search(
        r"async function exportConfig\(event\) \{(?P<body>.*?)\n  \}",
        app,
        re.DOTALL,
    )

    assert export_block is not None
    body = export_block.group("body")
    assert "if (state.busy)" in body
    assert "state.busy = true" in body
    assert "finally" in body
    assert "updateBusyState()" in body


def test_review_ui_uses_a_small_local_lucide_subset_with_license() -> None:
    icons = _read("lucide-icons.js")
    license_text = _read("LICENSE-lucide.txt")

    assert "ReviewIcons" in icons
    assert "ICON_PATHS" in icons
    icon_names = re.findall(r"^\s*['\"]([a-z0-9-]+)['\"]:\s*\[", icons, re.MULTILINE)
    assert 8 <= len(icon_names) <= 32
    assert "createIcons" not in icons
    assert "lucide.js" not in icons
    assert "ISC License" in license_text
    assert "1.8.0" in license_text


def test_review_ui_css_keeps_the_workbench_responsive_and_plain() -> None:
    css = _read("styles.css")

    assert "grid-template-columns" in css
    assert "@media (max-width: 640px)" in css or "@media (max-width: 600px)" in css
    assert "[data-workspace=\"pages\"]" in css
    assert "[data-workspace=\"canvas\"]" in css
    assert "[data-workspace=\"review\"]" in css
    assert "linear-gradient" not in css
    assert "radial-gradient" not in css
    assert "letter-spacing: -" not in css
    assert not re.search(r"border-radius\s*:\s*(?:9|[1-9]\d)px", css)
    assert not re.search(r"font-size\s*:\s*clamp\(", css)
    assert "overflow-x: hidden" in css

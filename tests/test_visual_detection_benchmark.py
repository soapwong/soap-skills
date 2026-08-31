from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.support.fixture_factory import build_fixture


REPO_ROOT = Path(__file__).resolve().parents[1]
INSPECT_SCRIPT = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
    / "inspect_scan.py"
)
BENCHMARK_SCRIPT = REPO_ROOT / "scripts" / "benchmark_visual_detection.py"


def _python() -> str:
    return os.environ.get("SCAN_PDF_EPUB_PYTHON", sys.executable)


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result


def test_benchmark_reports_sanitized_visual_precision_and_recall(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    _run([_python(), str(INSPECT_SCRIPT), str(bundle.manifest_path)], bundle.root)
    output = tmp_path / "visual-detection-report.json"

    result = _run(
        [
            _python(),
            str(BENCHMARK_SCRIPT),
            str(bundle.manifest_path),
            str(bundle.root / "inspection.json"),
            "--output",
            str(output),
        ],
        REPO_ROOT,
    )

    assert "wrote" in result.stdout
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["schema_version"] == 1
    assert report["page_count"] == 17
    assert report["gold_visual_count"] == 10
    assert report["candidate_count"] == 10
    assert report["true_positive"] == 10
    assert report["false_positive"] == 0
    assert report["false_negative"] == 0
    assert report["precision"] == 1.0
    assert report["recall"] == 1.0
    assert report["matched_kind_accuracy"] == 1.0
    assert report["candidates_per_100_pages"] == 58.82
    assert len(report["matches"]) == 10
    assert all("candidate_id" in match and match["iou"] >= 0.35 for match in report["matches"])


def test_config_gold_benchmark_emits_aggregate_metrics_only(tmp_path: Path) -> None:
    bundle = build_fixture(tmp_path / "fixture")
    _run([_python(), str(INSPECT_SCRIPT), str(bundle.manifest_path)], bundle.root)
    config_path = bundle.root / "book-config.json"
    reviewed_visuals = []
    for page in bundle.manifest["pages"]:
        payload = json.loads((bundle.root / page["text"]).read_text(encoding="utf-8"))
        for visual in payload["expectations"].get("gold_visuals", []):
            reviewed_visuals.append(
                {
                    "enabled": True,
                    "page": page["page"],
                    "kind": visual["kind"],
                    "crop": visual["box"],
                }
            )
    config_path.write_text(
        json.dumps({"visuals": reviewed_visuals}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "aggregate-private-report.json"

    _run(
        [
            _python(),
            str(BENCHMARK_SCRIPT),
            str(bundle.manifest_path),
            str(bundle.root / "inspection.json"),
            "--config-gold",
            str(config_path),
            "--output",
            str(output),
        ],
        REPO_ROOT,
    )

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["benchmark"] == "private-config-visual-detection"
    assert report["gold_visual_count"] == 10
    assert report["candidate_count"] == 10
    assert report["precision"] == 1.0
    assert report["recall"] == 1.0
    assert "matches" not in report
    assert "pages" not in report
    assert set(report) == {
        "schema_version",
        "benchmark",
        "page_count",
        "iou_threshold",
        "gold_visual_count",
        "candidate_count",
        "true_positive",
        "false_positive",
        "false_negative",
        "precision",
        "recall",
        "f1",
        "matched_kind_correct",
        "matched_kind_incorrect",
        "matched_kind_accuracy",
        "candidates_per_100_pages",
    }


def test_benchmark_uses_maximum_one_to_one_matching(tmp_path: Path) -> None:
    page_payload = tmp_path / "page.json"
    page_payload.write_text(
        json.dumps(
            {
                "expectations": {
                    "gold_visuals": [
                        {"kind": "figure", "box": [0, 0, 100, 100]},
                        {"kind": "figure", "box": [40, 0, 140, 100]},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "page_count": 1,
                "pages": [{"page": 1, "text": "page.json"}],
            }
        ),
        encoding="utf-8",
    )
    inspection_path = tmp_path / "inspection.json"
    inspection_path.write_text(
        json.dumps(
            {
                "visual_candidates": [
                    {
                        "candidate_id": "candidate-shared",
                        "page": 1,
                        "kind": "figure",
                        "box": [20, 0, 120, 100],
                    },
                    {
                        "candidate_id": "candidate-first-only",
                        "page": 1,
                        "kind": "figure",
                        "box": [-20, 0, 80, 100],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    result = _run(
        [
            _python(),
            str(BENCHMARK_SCRIPT),
            str(manifest_path),
            str(inspection_path),
        ],
        REPO_ROOT,
    )

    report = json.loads(result.stdout)
    assert report["true_positive"] == 2
    assert report["false_positive"] == 0
    assert report["false_negative"] == 0

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Benchmark visual candidates against sanitized page-level gold boxes."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("inspection", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--iou-threshold", type=float, default=0.35)
    parser.add_argument(
        "--config-gold",
        type=Path,
        help="use enabled visual crops as local weak gold and emit aggregate metrics only",
    )
    return parser.parse_args()


def load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise SystemExit(f"Cannot read {label}: {error}") from error
    except json.JSONDecodeError as error:
        raise SystemExit(f"{label} contains invalid JSON: {error}") from error
    if not isinstance(value, dict):
        raise SystemExit(f"{label} must contain a JSON object")
    return value


def resolve_from_manifest(manifest_path: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else manifest_path.parent / path


def box_area(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection_over_union(first: list[float], second: list[float]) -> float:
    intersection = box_area(
        [
            max(first[0], second[0]),
            max(first[1], second[1]),
            min(first[2], second[2]),
            min(first[3], second[3]),
        ]
    )
    union = box_area(first) + box_area(second) - intersection
    return intersection / union if union else 0.0


def maximum_candidate_matching(
    gold: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    threshold: float,
) -> list[tuple[int, int, float]]:
    edge_iou: dict[tuple[int, int], float] = {}
    adjacency: list[list[int]] = []
    for gold_index, expected in enumerate(gold):
        edges: list[tuple[float, int]] = []
        for candidate_index, candidate in enumerate(candidates):
            box = candidate.get("box")
            if (
                candidate.get("page") != expected["page"]
                or not isinstance(box, list)
                or len(box) != 4
            ):
                continue
            iou = intersection_over_union(expected["box"], box)
            if iou < threshold:
                continue
            edge_iou[(gold_index, candidate_index)] = iou
            edges.append((iou, candidate_index))
        adjacency.append(
            [candidate_index for _, candidate_index in sorted(edges, reverse=True)]
        )

    candidate_to_gold: dict[int, int] = {}

    def augment(gold_index: int, seen: set[int]) -> bool:
        for candidate_index in adjacency[gold_index]:
            if candidate_index in seen:
                continue
            seen.add(candidate_index)
            previous_gold = candidate_to_gold.get(candidate_index)
            if previous_gold is None or augment(previous_gold, seen):
                candidate_to_gold[candidate_index] = gold_index
                return True
        return False

    for gold_index in sorted(range(len(gold)), key=lambda index: (len(adjacency[index]), index)):
        augment(gold_index, set())

    return sorted(
        (
            gold_index,
            candidate_index,
            edge_iou[(gold_index, candidate_index)],
        )
        for candidate_index, gold_index in candidate_to_gold.items()
    )


def collect_gold(
    manifest_path: Path, manifest: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    gold: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    for page in manifest.get("pages", []):
        payload = load_json(resolve_from_manifest(manifest_path, page["text"]), "page payload")
        expectations = payload.get("expectations", {})
        page_gold = expectations.get("gold_visuals", []) if isinstance(expectations, dict) else []
        scenario = str(payload.get("scenario", f"page-{page['page']}"))
        pages.append(
            {
                "page": int(page["page"]),
                "scenario": scenario,
                "gold_count": len(page_gold),
            }
        )
        for visual in page_gold:
            gold.append(
                {
                    "page": int(page["page"]),
                    "kind": visual["kind"],
                    "box": [float(value) for value in visual["box"]],
                }
            )
    if not gold:
        raise SystemExit("No expectations.gold_visuals entries found in the manifest pages")
    return gold, pages


def collect_config_gold(config_path: Path) -> list[dict[str, Any]]:
    config = load_json(config_path, "config gold input")
    gold: list[dict[str, Any]] = []
    for visual in config.get("visuals", []):
        if not visual.get("enabled", False):
            continue
        crop = visual.get("crop")
        if not (
            isinstance(crop, list)
            and len(crop) == 4
            and all(isinstance(value, (int, float)) for value in crop)
        ):
            raise SystemExit("enabled config visual has no numeric four-value crop box")
        gold.append(
            {
                "page": int(visual["page"]),
                "kind": visual["kind"],
                "box": [float(value) for value in crop],
            }
        )
    if not gold:
        raise SystemExit("No enabled visual crop boxes found in config gold input")
    return gold


def benchmark(
    manifest_path: Path,
    manifest: dict[str, Any],
    inspection: dict[str, Any],
    threshold: float,
    config_gold_path: Path | None = None,
) -> dict[str, Any]:
    if config_gold_path is None:
        gold, pages = collect_gold(manifest_path, manifest)
        benchmark_name = "sanitized-visual-detection"
    else:
        gold = collect_config_gold(config_gold_path)
        pages = [
            {
                "page": int(page["page"]),
                "scenario": f"page-{page['page']}",
                "gold_count": sum(1 for visual in gold if visual["page"] == page["page"]),
            }
            for page in manifest.get("pages", [])
        ]
        benchmark_name = "private-config-visual-detection"
    candidates = inspection.get("visual_candidates")
    if not isinstance(candidates, list):
        raise SystemExit("inspection input missing required field: visual_candidates")

    matches: list[dict[str, Any]] = []
    matched_kind_correct = 0
    for gold_index, candidate_index, matched_iou in maximum_candidate_matching(
        gold, candidates, threshold
    ):
        expected = gold[gold_index]
        candidate = candidates[candidate_index]
        kind_match = candidate.get("kind") == expected["kind"]
        matched_kind_correct += int(kind_match)
        matches.append(
            {
                "page": expected["page"],
                "candidate_id": candidate["candidate_id"],
                "iou": round(matched_iou, 4),
                "kind_match": kind_match,
            }
        )

    true_positive = len(matches)
    false_positive = len(candidates) - true_positive
    false_negative = len(gold) - true_positive
    precision = true_positive / len(candidates) if candidates else 0.0
    recall = true_positive / len(gold)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    page_count = int(manifest["page_count"])
    matches_by_page = {page["page"]: 0 for page in pages}
    for match in matches:
        matches_by_page[match["page"]] += 1
    candidates_by_page = {page["page"]: 0 for page in pages}
    for candidate in candidates:
        if candidate.get("page") in candidates_by_page:
            candidates_by_page[candidate["page"]] += 1

    report = {
        "schema_version": 1,
        "benchmark": benchmark_name,
        "page_count": page_count,
        "iou_threshold": threshold,
        "gold_visual_count": len(gold),
        "candidate_count": len(candidates),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "matched_kind_correct": matched_kind_correct,
        "matched_kind_incorrect": true_positive - matched_kind_correct,
        "matched_kind_accuracy": round(matched_kind_correct / true_positive, 4)
        if true_positive
        else 0.0,
        "candidates_per_100_pages": round(len(candidates) / page_count * 100, 2),
    }
    if config_gold_path is None:
        report["matches"] = sorted(
            matches, key=lambda item: (item["page"], item["candidate_id"])
        )
        report["pages"] = [
            {
                **page,
                "candidate_count": candidates_by_page[page["page"]],
                "matched_count": matches_by_page[page["page"]],
            }
            for page in pages
        ]
    return report


def main() -> int:
    args = parse_args()
    if not 0.0 < args.iou_threshold <= 1.0:
        raise SystemExit("--iou-threshold must be greater than 0 and at most 1")
    manifest_path = args.manifest.resolve()
    inspection_path = args.inspection.resolve()
    report = benchmark(
        manifest_path,
        load_json(manifest_path, "manifest input"),
        load_json(inspection_path, "inspection input"),
        args.iou_threshold,
        args.config_gold.resolve() if args.config_gold else None,
    )
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = args.output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(serialized, encoding="utf-8")
        print(f"wrote {output}")
    else:
        print(serialized, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import hashlib
import math
from collections import deque
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional acceleration
    np = None  # type: ignore[assignment]

try:
    from scipy import ndimage as ndi
except ImportError:  # pragma: no cover - optional acceleration
    ndi = None  # type: ignore[assignment]


ANALYSIS_MAX_SIDE = 1000
GRID_CELL_SIZE = 8
INK_THRESHOLD = 225
GRID_DENSITY_THRESHOLD = 0.055
MAX_WHITESPACE_SPLIT_DEPTH = 3


def _pixel_values(image: Image.Image) -> list[int]:
    get_flattened_data = getattr(image, "get_flattened_data", None)
    if callable(get_flattened_data):
        return list(get_flattened_data())
    return list(image.getdata())


def _scaled_image(image: Image.Image) -> Image.Image:
    scale = min(1.0, ANALYSIS_MAX_SIDE / max(image.size))
    if scale == 1.0:
        return image.convert("L")
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.convert("L").resize(size, Image.Resampling.BILINEAR)


def _ink_mask(image: Image.Image, payload: dict[str, Any]) -> Image.Image:
    mask = image.point(lambda value: 255 if value < INK_THRESHOLD else 0)
    draw = ImageDraw.Draw(mask)
    scale_x = image.width / float(payload["pdf_width"])
    scale_y = image.height / float(payload["pdf_height"])
    padding = max(2, round(min(image.size) * 0.004))
    for line in payload.get("lines", []):
        box = (
            math.floor(float(line["x0"]) * scale_x) - padding,
            math.floor(float(line["y0"]) * scale_y) - padding,
            math.ceil(float(line["x1"]) * scale_x) + padding,
            math.ceil(float(line["y1"]) * scale_y) + padding,
        )
        draw.rectangle(box, fill=0)

    draw.rectangle((0, 0, image.width, round(image.height * 0.09)), fill=0)
    draw.rectangle((0, round(image.height * 0.94), image.width, image.height), fill=0)
    draw.rectangle((0, 0, round(image.width * 0.025), image.height), fill=0)
    draw.rectangle((round(image.width * 0.975), 0, image.width, image.height), fill=0)
    return mask


def _components(mask: Image.Image) -> list[tuple[int, int, int, int]]:
    grid_width = max(1, math.ceil(mask.width / GRID_CELL_SIZE))
    grid_height = max(1, math.ceil(mask.height / GRID_CELL_SIZE))
    density = mask.resize((grid_width, grid_height), Image.Resampling.BOX)
    threshold = round(255 * GRID_DENSITY_THRESHOLD)
    active = density.point(lambda value: 255 if value >= threshold else 0)
    active = active.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    if np is not None and ndi is not None:
        arr = np.asarray(active) > 0
        if not arr.any():
            return []
        labeled, _ = ndi.label(arr)
        boxes: list[tuple[int, int, int, int]] = []
        for item in ndi.find_objects(labeled):
            if item is None:
                continue
            y_slice, x_slice = item
            min_x, max_x = int(x_slice.start), int(x_slice.stop) - 1
            min_y, max_y = int(y_slice.start), int(y_slice.stop) - 1
            boxes.append(
                (
                    math.floor(min_x * mask.width / grid_width),
                    math.floor(min_y * mask.height / grid_height),
                    math.ceil((max_x + 1) * mask.width / grid_width),
                    math.ceil((max_y + 1) * mask.height / grid_height),
                )
            )
        return boxes

    pixels = _pixel_values(active)
    seen = bytearray(grid_width * grid_height)
    boxes: list[tuple[int, int, int, int]] = []

    for start, value in enumerate(pixels):
        if not value or seen[start]:
            continue
        queue = deque([start])
        seen[start] = 1
        min_x = max_x = start % grid_width
        min_y = max_y = start // grid_width
        while queue:
            current = queue.popleft()
            x = current % grid_width
            y = current // grid_width
            min_x = min(min_x, x)
            max_x = max(max_x, x)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
            for neighbor_x, neighbor_y in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if not (0 <= neighbor_x < grid_width and 0 <= neighbor_y < grid_height):
                    continue
                neighbor = neighbor_y * grid_width + neighbor_x
                if pixels[neighbor] and not seen[neighbor]:
                    seen[neighbor] = 1
                    queue.append(neighbor)
        boxes.append(
            (
                math.floor(min_x * mask.width / grid_width),
                math.floor(min_y * mask.height / grid_height),
                math.ceil((max_x + 1) * mask.width / grid_width),
                math.ceil((max_y + 1) * mask.height / grid_height),
            )
        )
    return boxes


def _blank_runs(values: list[int], minimum: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate(values + [255]):
        if value <= 3 and start is None:
            start = index
        elif value > 3 and start is not None:
            if index - start >= minimum:
                runs.append((start, index))
            start = None
    return runs


def _tighten_box(
    mask: Image.Image, box: tuple[int, int, int, int]
) -> tuple[int, int, int, int] | None:
    left, top, right, bottom = box
    components = _components(mask.crop(box))
    if not components:
        return None
    content = max(
        components,
        key=lambda value: (value[2] - value[0]) * (value[3] - value[1]),
    )
    padding = max(2, GRID_CELL_SIZE // 2)
    return (
        max(left, left + content[0] - padding),
        max(top, top + content[1] - padding),
        min(right, left + content[2] + padding),
        min(bottom, top + content[3] + padding),
    )


def _split_component_box(
    mask: Image.Image,
    box: tuple[int, int, int, int],
    *,
    depth: int = 0,
) -> list[tuple[tuple[int, int, int, int], bool]]:
    left, top, right, bottom = box
    width = right - left
    height = bottom - top
    if (
        depth >= MAX_WHITESPACE_SPLIT_DEPTH
        or width < 2 * GRID_CELL_SIZE
        or height < 2 * GRID_CELL_SIZE
    ):
        return [(box, depth > 0)]
    crop = mask.crop(box)
    vertical_values = _pixel_values(crop.resize((width, 1), Image.Resampling.BOX))
    horizontal_values = _pixel_values(crop.resize((1, height), Image.Resampling.BOX))
    cuts: list[tuple[float, str, int, int]] = []
    for start, end in _blank_runs(vertical_values, max(3, round(width * 0.012))):
        if start >= width * 0.12 and end <= width * 0.88:
            cuts.append(((end - start) / width, "vertical", start, end))
    for start, end in _blank_runs(horizontal_values, max(3, round(height * 0.012))):
        if start >= height * 0.12 and end <= height * 0.88:
            cuts.append(((end - start) / height, "horizontal", start, end))
    if not cuts:
        return [(box, depth > 0)]

    _, orientation, start, end = max(cuts)
    if orientation == "vertical":
        raw_parts = ((left, top, left + start, bottom), (left + end, top, right, bottom))
    else:
        raw_parts = ((left, top, right, top + start), (left, top + end, right, bottom))
    tightened = [part for raw in raw_parts if (part := _tighten_box(mask, raw)) is not None]
    if len(tightened) != 2:
        return [(box, depth > 0)]
    first, second = tightened
    if orientation == "vertical":
        cross_overlap = max(0, min(first[3], second[3]) - max(first[1], second[1]))
        cross_extent = min(first[3] - first[1], second[3] - second[1])
    else:
        cross_overlap = max(0, min(first[2], second[2]) - max(first[0], second[0]))
        cross_extent = min(first[2] - first[0], second[2] - second[0])
    if cross_extent and cross_overlap / cross_extent >= 0.35:
        return [(box, depth > 0)]
    result: list[tuple[tuple[int, int, int, int], bool]] = []
    for part in tightened:
        result.extend(_split_component_box(mask, part, depth=depth + 1))
    return result


def _nearby_lines(payload: dict[str, Any], top: float, bottom: float) -> list[str]:
    margin = float(payload["pdf_height"]) * 0.08
    return [
        str(line["text"])
        for line in payload.get("lines", [])
        if float(line["y1"]) >= top - margin and float(line["y0"]) <= bottom + margin
    ][:7]


def _mean_ink(mask: Image.Image) -> float:
    area = mask.width * mask.height
    if not area:
        return 0.0
    if np is not None:
        return float(np.asarray(mask, dtype=np.float64).mean() / 255.0)
    return sum(
        value * count for value, count in enumerate(mask.histogram())
    ) / (255 * area)


def _group_count(values: list[int], threshold: int = 140) -> int:
    groups = 0
    inside = False
    for value in values:
        if value >= threshold and not inside:
            groups += 1
            inside = True
        elif value < threshold:
            inside = False
    return groups


def _structure_signals(mask: Image.Image) -> dict[str, int | float]:
    inset_x = max(2, round(mask.width * 0.05))
    inset_y = max(2, round(mask.height * 0.05))
    if mask.width > inset_x * 2 and mask.height > inset_y * 2:
        interior = mask.crop(
            (inset_x, inset_y, mask.width - inset_x, mask.height - inset_y)
        )
    else:
        interior = mask
    horizontal = _pixel_values(mask.resize((1, mask.height), Image.Resampling.BOX))
    vertical = _pixel_values(mask.resize((mask.width, 1), Image.Resampling.BOX))
    return {
        "interior_ink_density": round(_mean_ink(interior), 4),
        "horizontal_line_groups": _group_count(horizontal),
        "vertical_line_groups": _group_count(vertical),
    }


def _box_area(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap(first: list[float], second: list[float]) -> tuple[float, float]:
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    intersection = width * height
    if not intersection:
        return 0.0, 0.0
    first_area = _box_area(first)
    second_area = _box_area(second)
    union = first_area + second_area - intersection
    return intersection / union, intersection / min(first_area, second_area)


def _candidate_id(page: int, kind: str, box: list[float]) -> str:
    quantized = ":".join(str(round(value / 24)) for value in box)
    digest = hashlib.sha1(f"{page}:{kind}:{quantized}".encode("ascii")).hexdigest()[:8]
    return f"visual-p{page:04d}-{digest}"


def _caption_candidate_id(
    page: int, kind: str, caption: str, caption_box: list[float]
) -> str:
    normalized = "".join(caption.split())
    quantized = ":".join(str(round(value / 24)) for value in caption_box)
    digest = hashlib.sha1(
        f"{page}:{kind}:{normalized}:{quantized}".encode("utf-8")
    ).hexdigest()[:8]
    return f"visual-p{page:04d}-{digest}"


def _merge_nested_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda item: _box_area(item["box"]), reverse=True):
        for existing in merged:
            intersection_over_union, containment = _overlap(candidate["box"], existing["box"])
            if containment < 0.65 and intersection_over_union < 0.25:
                continue
            existing["box"] = [
                min(existing["box"][0], candidate["box"][0]),
                min(existing["box"][1], candidate["box"][1]),
                max(existing["box"][2], candidate["box"][2]),
                max(existing["box"][3], candidate["box"][3]),
            ]
            existing["confidence"] = max(existing["confidence"], candidate["confidence"])
            existing["reasons"] = list(dict.fromkeys(existing["reasons"] + candidate["reasons"]))
            for key, value in candidate["signals"].items():
                if isinstance(value, (int, float)):
                    existing["signals"][key] = max(existing["signals"].get(key, value), value)
            break
        else:
            merged.append(candidate)
    for candidate in merged:
        candidate["candidate_id"] = _candidate_id(
            candidate["page"], candidate["kind"], candidate["box"]
        )
    return sorted(merged, key=lambda item: (item["box"][1], item["box"][0]))


def attach_caption_candidate(
    candidates: list[dict[str, Any]],
    *,
    page: int,
    kind: str,
    line: dict[str, Any],
    line_index: int,
    nearby: list[str],
    pdf_width: float,
    pdf_height: float,
) -> list[dict[str, Any]]:
    caption_box = [
        float(line["x0"]),
        float(line["y0"]),
        float(line["x1"]),
        float(line["y1"]),
    ]
    caption = str(line["text"]).strip()
    caption_center_x = (caption_box[0] + caption_box[2]) / 2
    caption_center_y = (caption_box[1] + caption_box[3]) / 2
    for candidate in candidates:
        sibling_box = candidate.get("caption_bbox")
        if candidate.get("kind") != kind or not candidate.get("caption"):
            continue
        if not (isinstance(sibling_box, list) and len(sibling_box) == 4):
            continue
        sibling_center_x = (sibling_box[0] + sibling_box[2]) / 2
        sibling_center_y = (sibling_box[1] + sibling_box[3]) / 2
        if abs(caption_center_y - sibling_center_y) > pdf_height * 0.05:
            continue
        if abs(caption_center_x - sibling_center_x) < pdf_width * 0.12:
            continue
        original_box = list(candidate["box"])
        visual_center_y = (original_box[1] + original_box[3]) / 2
        if kind == "figure" and min(caption_center_y, sibling_center_y) < visual_center_y:
            continue
        if kind == "table" and max(caption_center_y, sibling_center_y) > visual_center_y:
            continue
        if not (
            original_box[0] <= min(caption_center_x, sibling_center_x)
            and original_box[2] >= max(caption_center_x, sibling_center_x)
        ):
            continue

        split_x = (caption_center_x + sibling_center_x) / 2
        if sibling_center_x < caption_center_x:
            sibling_visual_box = [
                original_box[0],
                original_box[1],
                split_x,
                original_box[3],
            ]
            current_visual_box = [
                split_x,
                original_box[1],
                original_box[2],
                original_box[3],
            ]
        else:
            sibling_visual_box = [
                split_x,
                original_box[1],
                original_box[2],
                original_box[3],
            ]
            current_visual_box = [
                original_box[0],
                original_box[1],
                split_x,
                original_box[3],
            ]
        partition_reason = "sibling_caption_partition"
        candidate["box"] = sibling_visual_box
        candidate["reasons"] = list(
            dict.fromkeys(candidate["reasons"] + [partition_reason])
        )
        candidate["signals"][partition_reason] = True
        candidates.append(
            {
                **candidate,
                "candidate_id": _caption_candidate_id(
                    page, kind, caption, caption_box
                ),
                "box": current_visual_box,
                "caption": caption,
                "caption_bbox": caption_box,
                "line_index": line_index,
                "nearby_lines": nearby,
                "reasons": list(candidate["reasons"]),
                "signals": dict(candidate["signals"]),
            }
        )
        return candidates

    matches: list[tuple[float, str, dict[str, Any]]] = []
    for candidate in candidates:
        if candidate.get("caption"):
            continue
        horizontal_overlap = max(
            0.0,
            min(candidate["box"][2], caption_box[2])
            - max(candidate["box"][0], caption_box[0]),
        )
        minimum_width = min(
            candidate["box"][2] - candidate["box"][0],
            caption_box[2] - caption_box[0],
        )
        gap = caption_box[1] - candidate["box"][3]
        below_gap = candidate["box"][1] - caption_box[3]
        horizontal_match = horizontal_overlap >= minimum_width * 0.15
        if (
            kind == "figure"
            and horizontal_match
            and -pdf_height * 0.12 <= gap <= pdf_height * 0.55
        ):
            matches.append((abs(gap), "above", candidate))
        if (
            kind == "table"
            and horizontal_match
            and -pdf_height * 0.12 <= below_gap <= pdf_height * 0.55
        ):
            matches.append((abs(below_gap), "below", candidate))

    if matches:
        _, direction, seed = min(matches, key=lambda item: item[0])
        if direction == "above":
            window_top = caption_box[1] - pdf_height * 0.62
            window_bottom = caption_box[3] + pdf_height * 0.04
        else:
            window_top = caption_box[1] - pdf_height * 0.04
            window_bottom = caption_box[3] + pdf_height * 0.62
        selected = [seed]
        horizontal_span = [
            min(seed["box"][0], caption_box[0] - pdf_width * 0.08),
            max(seed["box"][2], caption_box[2] + pdf_width * 0.08),
        ]
        changed = True
        while changed:
            changed = False
            for candidate in candidates:
                if candidate in selected:
                    continue
                if candidate.get("caption"):
                    continue
                center_y = (candidate["box"][1] + candidate["box"][3]) / 2
                horizontal_gap = max(
                    horizontal_span[0] - candidate["box"][2],
                    candidate["box"][0] - horizontal_span[1],
                    0.0,
                )
                if not (window_top <= center_y <= window_bottom):
                    continue
                caption_overlap = max(
                    0.0,
                    min(candidate["box"][2], caption_box[2])
                    - max(candidate["box"][0], caption_box[0]),
                )
                caption_match_width = min(
                    candidate["box"][2] - candidate["box"][0],
                    caption_box[2] - caption_box[0],
                )
                if caption_overlap < caption_match_width * 0.15:
                    continue
                if horizontal_gap > pdf_width * 0.12:
                    continue
                selected.append(candidate)
                horizontal_span[0] = min(horizontal_span[0], candidate["box"][0])
                horizontal_span[1] = max(horizontal_span[1], candidate["box"][2])
                changed = True

        candidate = max(selected, key=lambda item: _box_area(item["box"]))
        candidate["box"] = [
            min(item["box"][0] for item in selected),
            min(item["box"][1] for item in selected),
            max(item["box"][2] for item in selected),
            max(item["box"][3] for item in selected),
        ]
        for item in selected:
            if item is candidate:
                continue
            candidate["confidence"] = max(candidate["confidence"], item["confidence"])
            candidate["reasons"] = list(
                dict.fromkeys(candidate["reasons"] + item["reasons"])
            )
            for key, value in item["signals"].items():
                if isinstance(value, (int, float)):
                    candidate["signals"][key] = max(
                        candidate["signals"].get(key, value), value
                    )
        candidate["kind"] = kind
        candidate["caption"] = caption
        candidate["caption_bbox"] = caption_box
        candidate["line_index"] = line_index
        candidate["nearby_lines"] = nearby
        candidate["confidence"] = round(min(0.99, candidate["confidence"] + 0.12), 3)
        candidate["reasons"] = list(dict.fromkeys(candidate["reasons"] + ["caption_pattern"]))
        candidate["signals"]["caption_pattern"] = True
        candidate["candidate_id"] = _caption_candidate_id(
            page, kind, caption, caption_box
        )
        candidates[:] = [item for item in candidates if item not in selected or item is candidate]
        return candidates

    if kind == "figure":
        box = [
            round(pdf_width * 0.12, 2),
            round(max(0.0, caption_box[1] - pdf_height * 0.35), 2),
            round(pdf_width * 0.88, 2),
            round(caption_box[1], 2),
        ]
    else:
        box = [
            round(pdf_width * 0.12, 2),
            round(caption_box[3], 2),
            round(pdf_width * 0.88, 2),
            round(min(pdf_height, caption_box[3] + pdf_height * 0.35), 2),
        ]
    candidates.append(
        {
            "candidate_id": _caption_candidate_id(page, kind, caption, caption_box),
            "page": page,
            "kind": kind,
            "box": box,
            "caption": caption,
            "caption_bbox": caption_box,
            "line_index": line_index,
            "nearby_lines": nearby,
            "confidence": 0.58,
            "reasons": ["caption_pattern"],
            "signals": {"caption_pattern": True},
        }
    )
    return candidates


def preserve_candidate_ids(
    candidates: list[dict[str, Any]], previous: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    available = {
        index
        for index, candidate in enumerate(previous)
        if isinstance(candidate.get("candidate_id"), str)
    }
    assigned: set[str] = set()
    for candidate in candidates:
        caption = "".join(str(candidate.get("caption", "")).split())
        matches: list[tuple[float, int]] = []
        for index in available:
            old = previous[index]
            if old.get("page") != candidate["page"]:
                continue
            old_caption = "".join(str(old.get("caption", "")).split())
            old_box = old.get("box")
            intersection_over_union = 0.0
            if not (
                isinstance(old_box, list)
                and len(old_box) == 4
                and all(isinstance(value, (int, float)) for value in old_box)
            ):
                if caption and old_caption == caption:
                    matches.append((2.0, index))
                continue
            intersection_over_union, _ = _overlap(candidate["box"], old_box)
            if caption and old_caption == caption:
                matches.append((2.0 + intersection_over_union, index))
                continue
            if intersection_over_union >= 0.35:
                matches.append((intersection_over_union, index))
        if not matches:
            assigned.add(candidate["candidate_id"])
            continue
        _, best_index = max(matches)
        old_id = previous[best_index]["candidate_id"]
        if old_id not in assigned:
            candidate["candidate_id"] = old_id
            assigned.add(old_id)
            available.remove(best_index)
        else:
            assigned.add(candidate["candidate_id"])
    return candidates


def detect_visual_candidates(
    page: dict[str, Any],
    payload: dict[str, Any],
    *,
    source_image: Image.Image | None = None,
) -> list[dict[str, Any]]:
    if source_image is not None:
        image = _scaled_image(source_image)
    else:
        with Image.open(Path(page["image"])) as source:
            image = _scaled_image(source)
    mask = _ink_mask(image, payload)
    page_area = image.width * image.height
    scale_x = float(payload["pdf_width"]) / image.width
    scale_y = float(payload["pdf_height"]) / image.height
    candidates: list[dict[str, Any]] = []

    for component_box in _components(mask):
        for (left, top, right, bottom), whitespace_split in _split_component_box(
            mask, component_box
        ):
            width = right - left
            height = bottom - top
            area_ratio = width * height / page_area
            if width < image.width * 0.12 or height < image.height * 0.08 or area_ratio < 0.015:
                continue
            if max(width / height, height / width) > 7.5:
                continue
            crop = mask.crop((left, top, right, bottom))
            ink_density = _mean_ink(crop)
            structure = _structure_signals(crop)
            is_table = (
                structure["horizontal_line_groups"] >= 3
                and structure["vertical_line_groups"] >= 3
                and ink_density < 0.35
            )
            hugs_page_frame = (
                left < image.width * 0.08
                and right > image.width * 0.92
                and top < image.height * 0.15
                and bottom > image.height * 0.85
            )
            if ink_density < 0.012:
                continue
            if structure["interior_ink_density"] < 0.006 and not is_table:
                continue
            if (
                hugs_page_frame
                and area_ratio > 0.65
                and structure["interior_ink_density"] < 0.04
            ):
                continue
            if top < image.height * 0.13 and area_ratio < 0.045:
                continue

            box = [
                round(left * scale_x, 2),
                round(top * scale_y, 2),
                round(right * scale_x, 2),
                round(bottom * scale_y, 2),
            ]
            confidence = min(
                0.97,
                0.48
                + min(area_ratio, 0.22) * 1.4
                + min(ink_density, 0.5) * 0.55
                + (0.08 if is_table else 0.0),
            )
            reasons = ["non_text_ink"]
            if ink_density >= 0.18:
                reasons.append("dense_region")
            if is_table:
                reasons.append("grid_structure")
            if whitespace_split:
                reasons.append("whitespace_partition")
            page_number = int(page["page"])
            kind = "table" if is_table else "figure"
            candidates.append(
                {
                    "candidate_id": _candidate_id(page_number, kind, box),
                    "page": page_number,
                    "kind": kind,
                    "box": box,
                    "caption": "",
                    "caption_bbox": None,
                    "line_index": None,
                    "nearby_lines": _nearby_lines(payload, box[1], box[3]),
                    "confidence": round(confidence, 3),
                    "reasons": reasons,
                    "signals": {
                        "page_area_ratio": round(area_ratio, 4),
                        "ink_density": round(ink_density, 4),
                        "whitespace_partition": whitespace_split,
                        **structure,
                    },
                },
            )
    return _merge_nested_candidates(candidates)

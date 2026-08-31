from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping


class GeometryConfigError(ValueError):
    """Raised when an enabled visual cannot be normalized safely."""


@dataclass(frozen=True)
class PdfBox:
    left: float
    top: float
    right: float
    bottom: float

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def page_coverage(self, page_width: float, page_height: float) -> float:
        return ((self.right - self.left) * (self.bottom - self.top)) / (
            page_width * page_height
        )


@dataclass(frozen=True)
class NormalizedVisual:
    id: str
    kind: str
    page: int
    caption: str
    text_exclusion_boxes: tuple[PdfBox, ...]
    anchor_y: float
    crop: PdfBox
    order: int | None = None
    config_index: int = 0

    @property
    def file(self) -> str:
        return f"visual-{self.id}.png"


def _finite_number(value: Any, label: str, visual_id: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeometryConfigError(f"{label} must be a finite number for {visual_id}")
    try:
        number = float(value)
    except (OverflowError, ValueError) as error:
        raise GeometryConfigError(f"{label} must be a finite number for {visual_id}") from error
    if not math.isfinite(number):
        raise GeometryConfigError(f"{label} must be a finite number for {visual_id}")
    return number


def _four_numbers(value: Any, label: str, visual_id: str) -> PdfBox:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise GeometryConfigError(f"{label} must contain four coordinates for {visual_id}")
    values = [_finite_number(item, f"{label}[{index}]", visual_id) for index, item in enumerate(value)]
    return PdfBox(values[0], values[1], values[2], values[3])


def _page_number(value: Any, visual_id: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GeometryConfigError(f"page must be an integer for {visual_id}")
    return value


def _page_size(page: Mapping[str, Any], visual_id: str) -> tuple[float, float]:
    width = _finite_number(page.get("pdf_width"), "pdf_width", visual_id)
    height = _finite_number(page.get("pdf_height"), "pdf_height", visual_id)
    if width <= 0 or height <= 0:
        raise GeometryConfigError(f"page dimensions must be positive for {visual_id}")
    return width, height


def _validate_box(
    box: PdfBox,
    *,
    label: str,
    visual_id: str,
    page_width: float,
    page_height: float,
    check_coverage: bool,
) -> None:
    if not (
        0 <= box.left < box.right <= page_width
        and 0 <= box.top < box.bottom <= page_height
    ):
        raise GeometryConfigError(
            f"{label} must satisfy 0 <= left < right <= page width and "
            f"0 <= top < bottom <= page height for {visual_id}"
        )
    if check_coverage and box.page_coverage(page_width, page_height) > 0.75:
        raise GeometryConfigError(
            f"{label} covers more than 75% of the page for {visual_id}; split the box"
        )


def _schema_version(config: Mapping[str, Any]) -> int:
    value = config.get("schema_version")
    if isinstance(value, bool) or not isinstance(value, int) or value not in {1, 2}:
        raise GeometryConfigError("schema_version must be 1 or 2")
    return value


def _positive_integer_order(value: Any, visual_id: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise GeometryConfigError(f"order must be a positive integer for {visual_id}")
    return value


def normalize_visuals(
    config: Mapping[str, Any], pages: Mapping[int, Mapping[str, Any]]
) -> list[NormalizedVisual]:
    schema_version = _schema_version(config)
    raw_visuals = config.get("visuals", [])
    if not isinstance(raw_visuals, list):
        raise GeometryConfigError("visuals must be a list")

    visuals: list[NormalizedVisual] = []
    seen_ids: set[str] = set()
    for config_index, item in enumerate(raw_visuals):
        if not isinstance(item, dict):
            raise GeometryConfigError(f"visuals[{config_index}] must be an object")
        if not item.get("enabled", False):
            continue

        visual_id = item.get("id")
        if not isinstance(visual_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", visual_id):
            raise GeometryConfigError(f"invalid visual id at index {config_index}")
        if visual_id in seen_ids:
            raise GeometryConfigError(f"duplicate visual id: {visual_id}")
        seen_ids.add(visual_id)
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in {"figure", "table"}:
            raise GeometryConfigError(f"invalid visual kind for {visual_id}")
        caption = item.get("caption")
        if not isinstance(caption, str):
            raise GeometryConfigError(f"caption must be text for {visual_id}")
        if schema_version == 2 and not caption.strip():
            raise GeometryConfigError(f"caption is required for {visual_id}")
        page_number = _page_number(item.get("page"), visual_id)
        if page_number not in pages:
            raise GeometryConfigError(f"visual page does not exist: {visual_id} page {page_number}")
        page_width, page_height = _page_size(pages[page_number], visual_id)

        crop = _four_numbers(item.get("crop"), "crop", visual_id)
        _validate_box(
            crop,
            label="crop",
            visual_id=visual_id,
            page_width=page_width,
            page_height=page_height,
            check_coverage=True,
        )

        has_region = "region" in item
        has_boxes = "text_exclusion_boxes" in item
        if has_region and has_boxes:
            raise GeometryConfigError(
                f"visual {visual_id} cannot contain both region and text_exclusion_boxes"
            )

        if has_region:
            if schema_version != 1:
                raise GeometryConfigError(
                    f"schema v2 visual {visual_id} must use text_exclusion_boxes, not region"
                )
            region = item.get("region")
            if not isinstance(region, (list, tuple)) or len(region) != 2:
                raise GeometryConfigError(f"region must contain top and bottom for {visual_id}")
            top = _finite_number(region[0], "region top", visual_id)
            bottom = _finite_number(region[1], "region bottom", visual_id)
            exclusion_box = PdfBox(0.0, top, page_width, bottom)
            _validate_box(
                exclusion_box,
                label="region",
                visual_id=visual_id,
                page_width=page_width,
                page_height=page_height,
                check_coverage=False,
            )
            boxes = (exclusion_box,)
            anchor_y = top
        else:
            if schema_version != 2:
                raise GeometryConfigError(
                    f"schema v1 visual {visual_id} must provide legacy region"
                )
            raw_boxes = item.get("text_exclusion_boxes")
            if not isinstance(raw_boxes, list) or not raw_boxes:
                raise GeometryConfigError(
                    f"text_exclusion_boxes must contain at least one box for {visual_id}"
                )
            normalized_boxes: list[PdfBox] = []
            for box_index, raw_box in enumerate(raw_boxes):
                box = _four_numbers(raw_box, f"text_exclusion_boxes[{box_index}]", visual_id)
                _validate_box(
                    box,
                    label=f"text_exclusion_boxes[{box_index}]",
                    visual_id=visual_id,
                    page_width=page_width,
                    page_height=page_height,
                    check_coverage=True,
                )
                normalized_boxes.append(box)
            boxes = tuple(normalized_boxes)
            if "anchor_y" not in item:
                raise GeometryConfigError(f"anchor_y is required for v2 visual {visual_id}")
            anchor_y = _finite_number(item["anchor_y"], "anchor_y", visual_id)
            if not 0 <= anchor_y <= page_height:
                raise GeometryConfigError(f"anchor_y must be within the page for {visual_id}")

        order = None
        if "order" in item:
            order = _positive_integer_order(item["order"], visual_id)

        visuals.append(
            NormalizedVisual(
                id=visual_id,
                kind=kind,
                page=page_number,
                caption=caption.strip(),
                text_exclusion_boxes=boxes,
                anchor_y=anchor_y,
                crop=crop,
                order=order,
                config_index=config_index,
            )
        )

    seen_orders: dict[tuple[int, float, int], str] = {}
    for visual in visuals:
        if visual.order is None:
            continue
        key = (visual.page, visual.anchor_y, visual.order)
        previous = seen_orders.get(key)
        if previous is not None:
            raise GeometryConfigError(
                f"duplicate order {visual.order:g} for visuals {previous} and {visual.id} "
                f"at page {visual.page} anchor_y {visual.anchor_y:g}"
            )
        seen_orders[key] = visual.id

    return sorted(
        visuals,
        key=lambda visual: (
            visual.page,
            visual.anchor_y,
            visual.order is None,
            visual.order if visual.order is not None else 0,
            visual.config_index,
        ),
    )


def line_center(line: Mapping[str, Any]) -> tuple[float, float]:
    return (
        (float(line["x0"]) + float(line["x1"])) / 2,
        (float(line["y0"]) + float(line["y1"])) / 2,
    )


def line_is_excluded(line: Mapping[str, Any], visuals: list[NormalizedVisual]) -> bool:
    x, y = line_center(line)
    return any(
        box.contains(x, y)
        for visual in visuals
        for box in visual.text_exclusion_boxes
    )

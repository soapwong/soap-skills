"""Recover a deterministic page-level reading order from OCR line boxes.

Layout evidence stays private to this module so callers consume a small,
stable page-flow representation rather than reimplementing geometry rules.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from numbers import Real
from statistics import median
from typing import Literal


__all__ = ["FlowLine", "FlowGroup", "PageFlow", "build_page_flow"]


@dataclass(frozen=True)
class FlowLine:
    source_index: int
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class FlowGroup:
    role: Literal["column", "spanning", "sidebar"]
    column: int | None
    lines: tuple[FlowLine, ...]


@dataclass(frozen=True)
class PageFlow:
    layout: Literal["single-column", "two-column", "sidebar"]
    groups: tuple[FlowGroup, ...]


@dataclass(frozen=True)
class _ColumnSplit:
    spanning: tuple[FlowLine, ...]
    left: tuple[FlowLine, ...]
    right: tuple[FlowLine, ...]


@dataclass(frozen=True)
class _SidebarSplit:
    sidebar: tuple[FlowLine, ...]
    main: tuple[FlowLine, ...]


def build_page_flow(
    page_width: float,
    page_height: float,
    filtered_lines: Sequence[Mapping[str, object]],
) -> PageFlow:
    """Normalize page lines and return a stable single- or two-column flow.

    ``filtered_lines`` is expected to contain the already-cleaned OCR lines.
    The function does not interpret or alter their text, and every valid input
    line is retained in exactly one output group.
    """

    width = _finite_positive(page_width, "page_width")
    height = _finite_positive(page_height, "page_height")
    lines = tuple(
        _normalize_line(line, index, width, height)
        for index, line in enumerate(_iter_lines(filtered_lines))
    )
    ordered = tuple(sorted(lines, key=_reading_key))

    sidebar_split = _find_sidebar_split(ordered, width, height)
    if sidebar_split is not None:
        return PageFlow(
            layout="sidebar",
            groups=_sidebar_groups(sidebar_split),
        )

    split = _find_column_split(ordered, width)
    if split is None:
        return PageFlow(
            layout="single-column",
            groups=(FlowGroup(role="column", column=0, lines=ordered),),
        )

    return PageFlow(
        layout="two-column",
        groups=_column_groups(split),
    )


def _iter_lines(filtered_lines: Sequence[Mapping[str, object]]):
    try:
        return iter(filtered_lines)
    except TypeError as exc:
        raise ValueError("filtered_lines must be an iterable of mappings") from exc


def _finite_positive(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite positive number")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return number


def _finite_coordinate(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _normalize_line(
    raw_line: object,
    source_index: int,
    page_width: float,
    page_height: float,
) -> FlowLine:
    if not isinstance(raw_line, Mapping):
        raise ValueError(f"line {source_index} must be a mapping")

    try:
        text = raw_line["text"]
        x0_value = raw_line["x0"]
        y0_value = raw_line["y0"]
        x1_value = raw_line["x1"]
        y1_value = raw_line["y1"]
    except KeyError as exc:
        raise ValueError(f"line {source_index} is missing {exc.args[0]!r}") from exc

    if not isinstance(text, str):
        raise ValueError(f"line {source_index} text must be a string")

    x0 = _finite_coordinate(x0_value, f"line {source_index}.x0")
    y0 = _finite_coordinate(y0_value, f"line {source_index}.y0")
    x1 = _finite_coordinate(x1_value, f"line {source_index}.x1")
    y1 = _finite_coordinate(y1_value, f"line {source_index}.y1")

    if x0 < 0 or y0 < 0 or x1 > page_width or y1 > page_height:
        raise ValueError(f"line {source_index} lies outside the page")
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"line {source_index} has an invalid rectangle")

    return FlowLine(
        source_index=source_index,
        text=text,
        x0=x0,
        y0=y0,
        x1=x1,
        y1=y1,
    )


def _reading_key(line: FlowLine) -> tuple[float, float, int]:
    return (line.y0, line.x0, line.source_index)


def _find_sidebar_split(
    lines: tuple[FlowLine, ...], page_width: float, page_height: float
) -> _SidebarSplit | None:
    """Find a geometrically valid sidebar beside a dominant main body."""

    shape = _find_sidebar_shape(lines, page_width)
    if shape is None:
        return None
    if not _sidebar_lines_are_cohesive(shape.sidebar, shape.main, page_height):
        return None
    if _sidebar_overlaps_main(shape):
        return None
    return shape


def _find_sidebar_shape(
    lines: tuple[FlowLine, ...], page_width: float
) -> _SidebarSplit | None:
    """Find dominant-body and one-sided narrow-line shape evidence.

    A sidebar is deliberately stricter than a two-column split: the dominant
    lines must share a broad horizontal body, and every remaining line must be
    narrow and beyond only one side of that body.
    """

    if len(lines) < 4:
        return None

    widths = tuple(line.x1 - line.x0 for line in lines)
    widest = max(widths)
    broad_floor = max(page_width * 0.55, widest * 0.7)
    broad = tuple(line for line in lines if line.x1 - line.x0 >= broad_floor)
    if len(broad) * 2 <= len(lines):
        return None

    body_left = min(line.x0 for line in broad)
    body_right = max(line.x1 for line in broad)
    common_left = max(line.x0 for line in broad)
    common_right = min(line.x1 for line in broad)
    if body_right - body_left < page_width * 0.45:
        return None
    if common_right - common_left < page_width * 0.35:
        return None

    body_tolerance = page_width * 0.01
    main = tuple(
        line
        for line in lines
        if line.x0 >= body_left - body_tolerance
        and line.x1 <= body_right + body_tolerance
    )
    outside = tuple(line for line in lines if line not in main)
    if len(main) * 2 <= len(lines):
        return None

    gutter_floor = max(page_width * 0.015, (body_right - body_left) * 0.02)
    left_outside = tuple(
        line
        for line in outside
        if line.x1 <= body_left - gutter_floor
    )
    right_outside = tuple(
        line
        for line in outside
        if line.x0 >= body_right + gutter_floor
    )
    if left_outside and right_outside:
        return None

    sidebar = left_outside or right_outside
    if len(sidebar) < 2 or len(sidebar) >= len(main):
        return None
    if any(line not in (*left_outside, *right_outside) for line in outside):
        return None
    if any(line.x1 - line.x0 > (body_right - body_left) * 0.45 for line in sidebar):
        return None

    return _SidebarSplit(
        sidebar=tuple(sorted(sidebar, key=_reading_key)),
        main=tuple(sorted(main, key=_reading_key)),
    )


def _sidebar_lines_are_cohesive(
    sidebar: tuple[FlowLine, ...],
    main: tuple[FlowLine, ...],
    page_height: float,
) -> bool:
    ordered = tuple(sorted(sidebar, key=_reading_key))
    typical_height = median(line.y1 - line.y0 for line in main)
    maximum_gap = max(typical_height * 4.0, page_height * 0.06)
    return all(
        current.y0 - previous.y1 <= maximum_gap
        for previous, current in zip(ordered, ordered[1:])
    )


def _sidebar_overlaps_main(split: _SidebarSplit) -> bool:
    sidebar_top = min(line.y0 for line in split.sidebar)
    sidebar_bottom = max(line.y1 for line in split.sidebar)
    return any(
        line.y0 < sidebar_bottom and line.y1 > sidebar_top
        for line in split.main
    )


def _sidebar_groups(split: _SidebarSplit) -> tuple[FlowGroup, ...]:
    sidebar_top = min(line.y0 for line in split.sidebar)
    sidebar_bottom = max(line.y1 for line in split.sidebar)
    before = tuple(
        line for line in split.main if line.y1 <= sidebar_top
    )
    after = tuple(
        line for line in split.main if line.y0 >= sidebar_bottom
    )
    groups: list[FlowGroup] = []
    if before:
        groups.append(FlowGroup(role="column", column=0, lines=before))
    groups.append(FlowGroup(role="sidebar", column=None, lines=split.sidebar))
    if after:
        groups.append(FlowGroup(role="column", column=0, lines=after))
    return tuple(groups)


def _find_column_split(
    lines: tuple[FlowLine, ...], page_width: float
) -> _ColumnSplit | None:
    """Find a gutter from persistent left/right interval evidence.

    A spanning line is intentionally allowed to cross a candidate gutter. The
    candidate is established from lines wholly on either side first, then the
    crossing lines are classified separately.
    """

    if len(lines) < 4:
        return None
    if _find_sidebar_shape(lines, page_width) is not None:
        return None

    typical_line_width = median(line.x1 - line.x0 for line in lines)
    minimum_gutter = max(page_width * 0.015, typical_line_width * 0.04)
    boundaries = sorted(
        {coordinate for line in lines for coordinate in (line.x0, line.x1)}
    )
    best: _ColumnSplit | None = None
    best_score: tuple[float, ...] | None = None

    for boundary in boundaries:
        left = tuple(line for line in lines if line.x1 <= boundary)
        right = tuple(line for line in lines if line.x0 >= boundary)
        if not _has_column_support(len(lines), left, right):
            continue

        gap_start = max(line.x1 for line in left)
        gap_end = min(line.x0 for line in right)
        gutter = gap_end - gap_start
        if gutter < minimum_gutter:
            continue

        crossing = tuple(
            line
            for line in lines
            if line.x1 > gap_start and line.x0 < gap_end
        )
        assigned = (*left, *right, *crossing)
        if len(assigned) != len(lines) or len(
            {line.source_index for line in assigned}
        ) != len(lines):
            continue
        if any(
            not (line.x0 < gap_start and line.x1 > gap_end)
            for line in crossing
        ):
            continue
        if not _has_persistent_vertical_support(left, right):
            continue
        if crossing and _spanning_lines_overlap_columns(crossing, left, right):
            continue

        spanning = tuple(sorted(crossing, key=_reading_key))
        left = tuple(sorted(left, key=_reading_key))
        right = tuple(sorted(right, key=_reading_key))
        score = (
            float(len(left) + len(right)),
            float(min(len(left), len(right))),
            _vertical_overlap_ratio(left, right),
            gutter / page_width,
            -gap_start / page_width,
        )
        if best_score is None or score > best_score:
            best_score = score
            best = _ColumnSplit(spanning=spanning, left=left, right=right)

    return best


def _column_groups(split: _ColumnSplit) -> tuple[FlowGroup, ...]:
    column_lines = tuple(sorted((*split.left, *split.right), key=_reading_key))
    if not split.spanning:
        return _pair_column_groups(split.left, split.right)

    runs = _spanning_runs(split.spanning, column_lines)
    segments: list[list[FlowLine]] = [[] for _ in range(len(runs) + 1)]
    segment_index = 0
    for line in column_lines:
        while segment_index < len(runs) and line.y0 >= runs[segment_index][1]:
            segment_index += 1
        if segment_index < len(runs) and line.y1 > runs[segment_index][0]:
            raise ValueError("validated column split contains overlapping lines")
        segments[segment_index].append(line)

    left_indices = {line.source_index for line in split.left}
    right_indices = {line.source_index for line in split.right}

    def segment_groups(segment: Sequence[FlowLine]) -> tuple[FlowGroup, ...]:
        left = tuple(line for line in segment if line.source_index in left_indices)
        right = tuple(line for line in segment if line.source_index in right_indices)
        return _pair_column_groups(left, right)

    groups: list[FlowGroup] = []
    for index, run in enumerate(runs):
        groups.extend(segment_groups(segments[index]))
        groups.append(FlowGroup(role="spanning", column=None, lines=run[2]))
    groups.extend(segment_groups(segments[-1]))
    return tuple(groups)


def _pair_column_groups(
    left: tuple[FlowLine, ...], right: tuple[FlowLine, ...]
) -> tuple[FlowGroup, ...]:
    left = tuple(sorted(left, key=_reading_key))
    right = tuple(sorted(right, key=_reading_key))
    groups: list[FlowGroup] = []
    if left:
        groups.append(FlowGroup(role="column", column=0, lines=left))
    if right:
        groups.append(FlowGroup(role="column", column=1, lines=right))
    return tuple(groups)


def _spanning_runs(
    spanning: tuple[FlowLine, ...], column_lines: tuple[FlowLine, ...]
) -> tuple[tuple[float, float, tuple[FlowLine, ...]], ...]:
    ordered = tuple(sorted(spanning, key=_reading_key))
    runs: list[tuple[float, float, tuple[FlowLine, ...]]] = []
    current: list[FlowLine] = []
    for line in ordered:
        if current:
            previous_end = max(item.y1 for item in current)
            has_column_between = any(
                previous_end <= column.y0 and column.y1 <= line.y0
                for column in column_lines
            )
            if has_column_between:
                runs.append(
                    (
                        min(item.y0 for item in current),
                        max(item.y1 for item in current),
                        tuple(current),
                    )
                )
                current = []
        current.append(line)
    if current:
        runs.append(
            (
                min(item.y0 for item in current),
                max(item.y1 for item in current),
                tuple(current),
            )
        )
    return tuple(runs)


def _has_column_support(
    line_count: int,
    left: tuple[FlowLine, ...],
    right: tuple[FlowLine, ...],
) -> bool:
    if not left or not right:
        return False

    minimum_support = max(2, math.ceil(line_count * 0.2))
    return len(left) >= minimum_support and len(right) >= minimum_support


def _has_persistent_vertical_support(
    left: tuple[FlowLine, ...],
    right: tuple[FlowLine, ...],
) -> bool:
    return _vertical_overlap_ratio(left, right) >= 0.35


def _vertical_overlap_ratio(
    left: tuple[FlowLine, ...],
    right: tuple[FlowLine, ...],
) -> float:
    left_top = min(line.y0 for line in left)
    left_bottom = max(line.y1 for line in left)
    right_top = min(line.y0 for line in right)
    right_bottom = max(line.y1 for line in right)

    overlap = max(0.0, min(left_bottom, right_bottom) - max(left_top, right_top))
    left_span = left_bottom - left_top
    right_span = right_bottom - right_top
    return overlap / min(left_span, right_span)


def _spanning_lines_overlap_columns(
    spanning: tuple[FlowLine, ...],
    left: tuple[FlowLine, ...],
    right: tuple[FlowLine, ...],
) -> bool:
    return any(
        spanning_line.y0 < column_line.y1
        and column_line.y0 < spanning_line.y1
        for spanning_line in spanning
        for column_line in (*left, *right)
    )

#!/usr/bin/env python3
"""CLI adapter for the deterministic OCR quality report."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys

from ocr_quality import (
    DEFAULT_LOW_CONFIDENCE_THRESHOLD,
    QualityReportError,
    write_report,
)


def probability(value: str) -> float:
    try:
        result = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number between 0 and 1") from error
    if not math.isfinite(result) or not 0 <= result <= 1:
        raise argparse.ArgumentTypeError("must be a number between 0 and 1")
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate deterministic OCR quality review reports."
    )
    parser.add_argument("config", type=Path, help="book-config.json path")
    parser.add_argument(
        "--json-output",
        type=Path,
        help="JSON report path (default: manifest.work_dir/review/ocr-quality.json)",
    )
    parser.add_argument(
        "--markdown-output",
        type=Path,
        help="Markdown report path (default: manifest.work_dir/review/ocr-quality.md)",
    )
    parser.add_argument(
        "--low-confidence-threshold",
        type=probability,
        default=DEFAULT_LOW_CONFIDENCE_THRESHOLD,
        metavar="0..1",
        help="Flag scores below this value (default: 0.80)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        json_path, markdown_path = write_report(
            args.config,
            json_output=args.json_output,
            markdown_output=args.markdown_output,
            low_confidence_threshold=args.low_confidence_threshold,
        )
    except (OSError, QualityReportError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"wrote {json_path}")
    print(f"wrote {markdown_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

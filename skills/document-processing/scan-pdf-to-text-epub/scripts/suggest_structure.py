#!/usr/bin/env python3
"""CLI adapter for deterministic book-structure suggestions."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from structure_inference import StructureSuggestionError, write_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate reviewable book-structure suggestions."
    )
    parser.add_argument("config", type=Path, help="book-config.json path")
    parser.add_argument(
        "--json-output",
        type=Path,
        help="JSON report path (default: manifest.work_dir/review/structure-suggestions.json)",
    )
    parser.add_argument(
        "--markdown-output",
        type=Path,
        help="Markdown report path (default: manifest.work_dir/review/structure-suggestions.md)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        json_path, markdown_path = write_report(
            args.config,
            json_output=args.json_output,
            markdown_output=args.markdown_output,
        )
    except (OSError, StructureSuggestionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"wrote {json_path}")
    print(f"wrote {markdown_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

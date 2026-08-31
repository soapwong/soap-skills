from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw


REPO_ROOT = Path(__file__).resolve().parents[1]
DETECTOR_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
if str(DETECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTOR_DIR))

from visual_detection import detect_visual_candidates


def test_detector_recursively_splits_three_diagonal_regions(tmp_path: Path) -> None:
    image_path = tmp_path / "three-regions.png"
    image = Image.new("RGB", (600, 800), "white")
    draw = ImageDraw.Draw(image)
    boxes = (
        (355, 110, 570, 289),
        (175, 298, 360, 477),
        (10, 486, 180, 665),
    )
    for index, box in enumerate(boxes):
        draw.rectangle(box, fill=(95 + index * 25, 120 + index * 20, 110 + index * 15))
        draw.ellipse(
            (box[0] + 35, box[1] + 35, box[2] - 35, box[3] - 35),
            fill=(35, 65, 55),
        )
    image.save(image_path, format="PNG")

    candidates = detect_visual_candidates(
        {"page": 1, "image": str(image_path)},
        {"pdf_width": 600.0, "pdf_height": 800.0, "lines": []},
    )

    assert len(candidates) == 3
    assert all("whitespace_partition" in candidate["reasons"] for candidate in candidates)

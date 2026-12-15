#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
from concurrent.futures import ProcessPoolExecutor
import importlib.util
import json
import os
import re
import statistics
import sys
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy is optional
    np = None  # type: ignore[assignment]


_WORKER_STATE: dict[str, Any] = {}


def compact(text: str) -> str:
    return "".join(text.split())


def join_tokens(tokens: list[dict[str, Any]]) -> str:
    result: list[str] = []
    previous = ""
    for token in tokens:
        text = token["text"].strip()
        if not text:
            continue
        if previous and re.search(r"[A-Za-z0-9]$", previous) and re.match(r"[A-Za-z0-9]", text):
            result.append(" ")
        result.append(text)
        previous = text
    return "".join(result)


def group_tokens(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not tokens:
        return []
    heights = [max(1.0, token["y1"] - token["y0"]) for token in tokens]
    tolerance = max(2.0, statistics.median(heights) * 0.6)
    rows: list[dict[str, Any]] = []
    for token in sorted(tokens, key=lambda item: (item["ymid"], item["x0"])):
        for row in rows:
            if abs(row["ymid"] - token["ymid"]) <= tolerance:
                row["items"].append(token)
                row["ymid"] = statistics.mean(item["ymid"] for item in row["items"])
                break
        else:
            rows.append({"ymid": token["ymid"], "items": [token]})

    lines: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda item: item["ymid"]):
        items = sorted(row["items"], key=lambda item: item["x0"])
        text = join_tokens(items)
        if not text:
            continue
        lines.append(
            {
                "text": text,
                "x0": min(item["x0"] for item in items),
                "y0": min(item["y0"] for item in items),
                "x1": max(item["x1"] for item in items),
                "y1": max(item["y1"] for item in items),
                "score": round(statistics.mean(item.get("score", 1.0) for item in items), 5),
            }
        )
    return lines


def embedded_lines(page: Any) -> list[dict[str, Any]]:
    words = page.extract_words(x_tolerance=1, y_tolerance=3) or []
    tokens = [
        {
            "text": word["text"],
            "x0": float(word["x0"]),
            "y0": float(word["top"]),
            "x1": float(word["x1"]),
            "y1": float(word["bottom"]),
            "ymid": (float(word["top"]) + float(word["bottom"])) / 2,
            "score": 1.0,
        }
        for word in words
        if word.get("text", "").strip()
    ]
    return group_tokens(tokens)


def _resolve_ocr_backend(requested: str) -> str:
    if requested != "auto":
        return requested
    try:
        import onnxruntime as ort

        providers = set(ort.get_available_providers())
        if "CUDAExecutionProvider" in providers:
            return "cuda"
        if "DmlExecutionProvider" in providers:
            return "directml"
    except ImportError:
        pass
    if importlib.util.find_spec("rapidocr_openvino") is not None:
        return "openvino"
    return "cpu"


def _create_rapidocr(
    use_cls: bool, intra_threads: int, backend: str = "cpu"
) -> Any:
    if backend == "openvino":
        try:
            from rapidocr_openvino import RapidOCR

            try:
                return RapidOCR(use_cls=use_cls)
            except TypeError:
                return RapidOCR()
        except ImportError:
            pass

    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as error:
        raise SystemExit(
            "RapidOCR is required because the PDF has no usable text layer."
        ) from error

    if backend == "cuda":
        for kwargs in (
            {
                "det_use_cuda": True,
                "cls_use_cuda": use_cls,
                "rec_use_cuda": True,
                "use_cls": use_cls,
            },
            {"det_use_cuda": True, "cls_use_cuda": use_cls, "rec_use_cuda": True},
        ):
            try:
                return RapidOCR(**kwargs)
            except TypeError:
                continue

    if backend == "directml":
        for kwargs in (
            {
                "det_use_dml": True,
                "cls_use_dml": use_cls,
                "rec_use_dml": True,
                "use_cls": use_cls,
            },
            {"det_use_dml": True, "cls_use_dml": use_cls, "rec_use_dml": True},
        ):
            try:
                return RapidOCR(**kwargs)
            except TypeError:
                continue

    try:
        return RapidOCR(
            intra_op_num_threads=intra_threads,
            use_cls=use_cls,
        )
    except TypeError:
        try:
            return RapidOCR(intra_op_num_threads=intra_threads)
        except TypeError:
            return RapidOCR()


def _run_rapidocr(engine: Any, image_input: Any, use_cls: bool) -> Any:
    try:
        result, _ = engine(image_input, use_cls=use_cls)
        return result
    except TypeError:
        result, _ = engine(image_input)
        return result


def rapidocr_lines(
    image_path: Path,
    pdf_width: float,
    pdf_height: float,
    image_width: int,
    image_height: int,
    engine: Any,
    *,
    image: Image.Image | None = None,
    use_cls: bool = False,
) -> list[dict[str, Any]]:
    if image is not None:
        image_input: Any = np.asarray(image) if np is not None else image
    else:
        image_input = str(image_path)
    result = _run_rapidocr(engine, image_input, use_cls)
    scale_x = pdf_width / image_width
    scale_y = pdf_height / image_height
    tokens: list[dict[str, Any]] = []
    for box, text, score in result or []:
        if not text.strip():
            continue
        xs = [float(point[0]) * scale_x for point in box]
        ys = [float(point[1]) * scale_y for point in box]
        tokens.append(
            {
                "text": text.strip(),
                "x0": min(xs),
                "y0": min(ys),
                "x1": max(xs),
                "y1": max(ys),
                "ymid": statistics.mean(ys),
                "score": float(score),
            }
        )
    return group_tokens(tokens)


def _is_blank_image(image: Image.Image) -> bool:
    grayscale = image.convert("L")
    longest = max(grayscale.size)
    if longest > 160:
        scale = 160 / longest
        grayscale = grayscale.resize(
            (max(1, round(grayscale.width * scale)), max(1, round(grayscale.height * scale))),
            Image.Resampling.BOX,
        )
    histogram = grayscale.histogram()
    total = sum(histogram)
    if total <= 0:
        return True
    return (sum(histogram[:230]) / total) <= 0.005


def choose_mode(pdfium_document: Any, requested: str) -> str:
    if requested != "auto":
        return requested
    page_count = len(pdfium_document)
    if page_count == 0:
        return "rapidocr"
    sample_count = min(12, page_count)
    if sample_count == 1:
        indexes = [0]
    else:
        indexes = sorted(
            {round(index * (page_count - 1) / (sample_count - 1)) for index in range(sample_count)}
        )
    useful = 0
    for index in indexes:
        page = pdfium_document[index]
        textpage = None
        try:
            textpage = page.get_textpage()
            text = textpage.get_text_bounded() or ""
        finally:
            if textpage is not None:
                textpage.close()
            page.close()
        if len(compact(text)) >= 60:
            useful += 1
    return "embedded" if useful >= max(2, round(len(indexes) * 0.55)) else "rapidocr"


def render_page(page: Any, output: Path, dpi: int) -> Image.Image:
    scale = dpi / 72
    bitmap = page.render(scale=scale)
    image = bitmap.to_pil().convert("RGB")
    image.save(output, format="PNG", optimize=False, compress_level=1)
    return image


def _resolve_workers(requested: int, backend: str = "cpu") -> int:
    if requested > 0:
        return requested
    if backend in {"cuda", "directml"}:
        return 1
    return min(4, max(1, (os.cpu_count() or 1) // 2))


def _resolve_intra_threads(requested: int, workers: int) -> int:
    if requested > 0:
        return requested
    if workers > 1:
        return 2
    return max(1, min(4, os.cpu_count() or 1))


def _write_page_payload(
    json_path: Path,
    txt_path: Path,
    *,
    page_index: int,
    pdf_width: float,
    pdf_height: float,
    image_width: int,
    image_height: int,
    page_mode: str,
    lines: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = {
        "page": page_index,
        "pdf_width": pdf_width,
        "pdf_height": pdf_height,
        "image_width": image_width,
        "image_height": image_height,
        "text_source": page_mode,
        "lines": lines,
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    txt_path.write_text("\n".join(line["text"] for line in lines), encoding="utf-8")
    return payload


def _close_worker_state() -> None:
    doc = _WORKER_STATE.pop("pdfium_document", None)
    if doc is not None:
        try:
            doc.close()
        except Exception:
            pass
    _WORKER_STATE.clear()


def _init_ocr_worker(
    pdf_path_str: str,
    dpi: int,
    use_cls: bool,
    intra_threads: int,
    backend: str = "cpu",
) -> None:
    _close_worker_state()
    _WORKER_STATE["pdfium_document"] = pdfium.PdfDocument(Path(pdf_path_str))
    _WORKER_STATE["dpi"] = dpi
    _WORKER_STATE["use_cls"] = use_cls
    _WORKER_STATE["rapidocr"] = _create_rapidocr(use_cls, intra_threads, backend=backend)
    atexit.register(_close_worker_state)


def _process_rapidocr_page(task: tuple[int, str, str, str, bool]) -> dict[str, Any]:
    index, image_path_str, json_path_str, txt_path_str, force = task
    image_path = Path(image_path_str)
    json_path = Path(json_path_str)
    txt_path = Path(txt_path_str)

    pdfium_document = _WORKER_STATE["pdfium_document"]
    dpi = _WORKER_STATE["dpi"]
    use_cls = _WORKER_STATE["use_cls"]
    rapidocr = _WORKER_STATE["rapidocr"]

    pdfium_page = pdfium_document[index - 1]
    try:
        pdf_width, pdf_height = (float(value) for value in pdfium_page.get_size())
        rendered_image: Image.Image | None = None
        if force or not image_path.exists():
            rendered_image = render_page(pdfium_page, image_path, dpi)
    finally:
        pdfium_page.close()

    if rendered_image is not None:
        image_width, image_height = rendered_image.size
    else:
        with Image.open(image_path) as existing:
            image_width, image_height = existing.size

    if force or not json_path.exists():
        lines = rapidocr_lines(
            image_path,
            pdf_width,
            pdf_height,
            image_width,
            image_height,
            rapidocr,
            image=rendered_image,
            use_cls=use_cls,
        )
        payload = _write_page_payload(
            json_path,
            txt_path,
            page_index=index,
            pdf_width=pdf_width,
            pdf_height=pdf_height,
            image_width=image_width,
            image_height=image_height,
            page_mode="rapidocr",
            lines=lines,
        )
    else:
        payload = json.loads(json_path.read_text(encoding="utf-8"))

    return {
        "page": index,
        "image": str(image_path),
        "text": str(json_path),
        "text_source": payload.get("text_source", "rapidocr"),
        "line_count": len(payload.get("lines", [])),
        "pdf_width": pdf_width,
        "pdf_height": pdf_height,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render a PDF and prepare positioned text for reflowable EPUB conversion."
    )
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument(
        "--ocr-mode",
        choices=("auto", "embedded", "rapidocr"),
        default="auto",
        help="Use the PDF text layer when reliable, or run RapidOCR.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Worker processes for RapidOCR mode (0 = auto, 1 = sequential).",
    )
    cls_group = parser.add_mutually_exclusive_group()
    cls_group.add_argument(
        "--use-cls",
        dest="use_cls",
        action="store_true",
        help="Enable RapidOCR text angle classification.",
    )
    cls_group.add_argument(
        "--no-cls",
        "--no-use-cls",
        dest="use_cls",
        action="store_false",
        help="Disable RapidOCR text angle classification (default).",
    )
    parser.set_defaults(use_cls=False)
    parser.add_argument(
        "--intra-threads",
        type=int,
        default=0,
        help="ONNX Runtime intra-op threads per worker (0 = auto).",
    )
    parser.add_argument(
        "--ocr-backend",
        choices=("auto", "cpu", "cuda", "directml", "openvino"),
        default="auto",
        help="RapidOCR execution backend (default: auto).",
    )
    parser.add_argument("--force", action="store_true")
    return parser.parse_args()


def _prepare_embedded_pages(
    pdf_path: Path,
    pdfium_document: Any,
    pages_dir: Path,
    text_dir: Path,
    args: argparse.Namespace,
    intra_threads: int,
    backend: str,
) -> list[dict[str, Any]]:
    import pdfplumber

    plumber_document = pdfplumber.open(pdf_path)
    rapidocr: Any = None
    pages: list[dict[str, Any]] = []
    total_pages = len(pdfium_document)
    try:
        for index, plumber_page in enumerate(plumber_document.pages, start=1):
            pdfium_page = pdfium_document[index - 1]
            image_path = pages_dir / f"page-{index:04d}.png"
            json_path = text_dir / f"page-{index:04d}.json"
            txt_path = text_dir / f"page-{index:04d}.txt"
            rendered_image: Image.Image | None = None
            try:
                if args.force or not image_path.exists():
                    rendered_image = render_page(pdfium_page, image_path, args.dpi)
            finally:
                pdfium_page.close()

            if rendered_image is not None:
                image_width, image_height = rendered_image.size
            else:
                with Image.open(image_path) as image:
                    image_width, image_height = image.size

            pdf_width = float(plumber_page.width)
            pdf_height = float(plumber_page.height)
            if args.force or not json_path.exists():
                lines = embedded_lines(plumber_page)
                page_mode = "embedded"
                if not lines:
                    if rendered_image is not None:
                        blank = _is_blank_image(rendered_image)
                    else:
                        with Image.open(image_path) as image:
                            blank = _is_blank_image(image)
                    if not blank:
                        if rapidocr is None:
                            rapidocr = _create_rapidocr(
                                args.use_cls, intra_threads, backend=backend
                            )
                        lines = rapidocr_lines(
                            image_path,
                            pdf_width,
                            pdf_height,
                            image_width,
                            image_height,
                            rapidocr,
                            image=rendered_image,
                            use_cls=args.use_cls,
                        )
                        if lines:
                            page_mode = "rapidocr"
                payload = _write_page_payload(
                    json_path,
                    txt_path,
                    page_index=index,
                    pdf_width=pdf_width,
                    pdf_height=pdf_height,
                    image_width=image_width,
                    image_height=image_height,
                    page_mode=page_mode,
                    lines=lines,
                )
            else:
                payload = json.loads(json_path.read_text(encoding="utf-8"))

            pages.append(
                {
                    "page": index,
                    "image": str(image_path),
                    "text": str(json_path),
                    "text_source": payload.get("text_source", "embedded"),
                    "line_count": len(payload.get("lines", [])),
                    "pdf_width": pdf_width,
                    "pdf_height": pdf_height,
                }
            )
            if index % 10 == 0 or index == total_pages:
                print(f"prepared {index}/{total_pages}")
    finally:
        plumber_document.close()
    return pages


def _prepare_rapidocr_pages(
    pdf_path: Path,
    pdfium_document: Any,
    pages_dir: Path,
    text_dir: Path,
    args: argparse.Namespace,
    workers: int,
    intra_threads: int,
    backend: str,
) -> list[dict[str, Any]]:
    total_pages = len(pdfium_document)
    tasks = [
        (
            index,
            str(pages_dir / f"page-{index:04d}.png"),
            str(text_dir / f"page-{index:04d}.json"),
            str(text_dir / f"page-{index:04d}.txt"),
            bool(args.force),
        )
        for index in range(1, total_pages + 1)
    ]
    pending_work = sum(
        1
        for _index, img, js, _txt, force in tasks
        if force or not Path(img).exists() or not Path(js).exists()
    )

    if workers > 1 and pending_work >= 4:
        pages: list[dict[str, Any]] = []
        with ProcessPoolExecutor(
            max_workers=min(workers, total_pages),
            initializer=_init_ocr_worker,
            initargs=(str(pdf_path), args.dpi, args.use_cls, intra_threads, backend),
        ) as executor:
            for done_count, entry in enumerate(
                executor.map(_process_rapidocr_page, tasks), start=1
            ):
                pages.append(entry)
                if done_count % 10 == 0 or done_count == total_pages:
                    print(f"prepared {done_count}/{total_pages}")
        pages.sort(key=lambda item: item["page"])
        return pages

    rapidocr: Any = None
    pages = []
    for index, img_str, js_str, txt_str, force in tasks:
        image_path = Path(img_str)
        json_path = Path(js_str)
        txt_path = Path(txt_str)
        pdfium_page = pdfium_document[index - 1]
        rendered_image: Image.Image | None = None
        try:
            pdf_width, pdf_height = (float(value) for value in pdfium_page.get_size())
            if force or not image_path.exists():
                rendered_image = render_page(pdfium_page, image_path, args.dpi)
        finally:
            pdfium_page.close()

        if rendered_image is not None:
            image_width, image_height = rendered_image.size
        else:
            with Image.open(image_path) as image:
                image_width, image_height = image.size

        if force or not json_path.exists():
            if rapidocr is None:
                rapidocr = _create_rapidocr(args.use_cls, intra_threads, backend=backend)
            lines = rapidocr_lines(
                image_path,
                pdf_width,
                pdf_height,
                image_width,
                image_height,
                rapidocr,
                image=rendered_image,
                use_cls=args.use_cls,
            )
            payload = _write_page_payload(
                json_path,
                txt_path,
                page_index=index,
                pdf_width=pdf_width,
                pdf_height=pdf_height,
                image_width=image_width,
                image_height=image_height,
                page_mode="rapidocr",
                lines=lines,
            )
        else:
            payload = json.loads(json_path.read_text(encoding="utf-8"))

        pages.append(
            {
                "page": index,
                "image": str(image_path),
                "text": str(json_path),
                "text_source": payload.get("text_source", "rapidocr"),
                "line_count": len(payload.get("lines", [])),
                "pdf_width": pdf_width,
                "pdf_height": pdf_height,
            }
        )
        if index % 10 == 0 or index == total_pages:
            print(f"prepared {index}/{total_pages}")
    return pages


def main() -> int:
    args = parse_args()
    if args.workers < 0:
        raise SystemExit("--workers must be >= 0")
    if args.intra_threads < 0:
        raise SystemExit("--intra-threads must be >= 0")
    pdf_path = args.pdf.resolve()
    if not pdf_path.exists():
        raise SystemExit(f"PDF not found: {pdf_path}")
    work_dir = (args.work_dir or pdf_path.with_name(f"{pdf_path.stem}_epub_work")).resolve()
    pages_dir = work_dir / "pages"
    text_dir = work_dir / "text"
    pages_dir.mkdir(parents=True, exist_ok=True)
    text_dir.mkdir(parents=True, exist_ok=True)

    backend = _resolve_ocr_backend(args.ocr_backend)
    workers = _resolve_workers(args.workers, backend=backend)
    intra_threads = _resolve_intra_threads(args.intra_threads, workers)

    pdfium_document = pdfium.PdfDocument(pdf_path)
    try:
        mode = choose_mode(pdfium_document, args.ocr_mode)
        if mode == "embedded":
            pages = _prepare_embedded_pages(
                pdf_path,
                pdfium_document,
                pages_dir,
                text_dir,
                args,
                intra_threads,
                backend,
            )
        else:
            pages = _prepare_rapidocr_pages(
                pdf_path,
                pdfium_document,
                pages_dir,
                text_dir,
                args,
                workers,
                intra_threads,
                backend,
            )

        manifest = {
            "schema_version": 1,
            "source_pdf": str(pdf_path),
            "work_dir": str(work_dir),
            "dpi": args.dpi,
            "selected_text_source": mode,
            "ocr_backend": backend,
            "page_count": len(pages),
            "pages": pages,
        }
        manifest_path = work_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"wrote {manifest_path}")
        print(f"text source: {mode}")
        print(f"ocr backend: {backend}")
    finally:
        pdfium_document.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

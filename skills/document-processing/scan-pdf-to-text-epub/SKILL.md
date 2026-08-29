---
name: scan-pdf-to-text-epub
description: Convert scanned or image-based PDF books, especially Chinese books, into reflowable EPUB 3 with searchable OCR text, a real navigation structure, and genuine figures, tables, diagrams, and photos preserved as cropped images. Use when asked to turn a scanned PDF into a text EPUB, repair an OCR EPUB that lost illustrations or leaked graph labels into body text, or repeatedly validate PDF-to-EPUB conversion quality. Do not use for fixed-layout page-image EPUB output.
---

# Scan PDF To Text EPUB

Produce a reflowable text EPUB while preserving only genuine visual content as images. Treat visual review and repeated validation as required work, not optional polish.

## Runtime

Use the bundled workspace Python when available. It must provide `pypdfium2`, `pdfplumber`, `Pillow`, `rapidocr_onnxruntime`, and preferably `ebooklib`. Call `codex_app__load_workspace_dependencies` when the Python path is unknown.

Set these paths before running commands:

```text
SKILL_DIR=<directory containing this SKILL.md>
PYTHON=<workspace Python executable>
```

Read [references/config-schema.md](references/config-schema.md) before editing a book configuration.

## Workflow

### 1. Prepare the scan

Keep the source PDF unchanged. Create a dedicated work directory beside it.

```powershell
& $PYTHON "$SKILL_DIR\scripts\prepare_scan.py" $PDF --work-dir $WORK_DIR --ocr-mode auto
```

Use the embedded text layer only when the script judges it usable. Let it select RapidOCR for a pure scan. Inspect the reported mode; never assume a visible scan has no hidden text layer.

### 2. Generate inspection artifacts

```powershell
& $PYTHON "$SKILL_DIR\scripts\inspect_scan.py" "$WORK_DIR\manifest.json" `
  --title $TITLE --author $AUTHOR --publisher $PUBLISHER --publication-date $DATE
```

This creates:

- `inspection.json` with likely figure/table captions and article dates.
- `book-config.json` as the per-book configuration.
- `review/all-pages/` contact sheets for finding uncaptioned visuals.
- `review/candidate-pages/` with caption boxes and PDF-coordinate grid lines.

### 3. Review the whole book

Inspect every all-page contact sheet, not only detected caption pages. Add diagrams, photos, maps, calligraphy, or other meaningful visuals that OCR caption matching missed.

For every detected visual candidate, do exactly one of these:

- Enable and configure it in `visuals`.
- Record its `candidate_id` in `ignored_visual_candidates` with a defensible reason in working notes.

Build a real `articles` list from the printed contents and article-opening pages. Confirm title, date, start page, and inferred or explicit end page.

For each enabled visual:

- Set `region` to cover the printed visual plus its printed caption. Text inside this vertical range is excluded from reflowable body text.
- Set `crop` to include the visual itself but exclude the printed caption. The EPUB supplies a clean semantic caption.
- Keep adjacent body sentences outside `region`.
- Use `kind: table` when the caption belongs above the image; use `kind: figure` when it belongs below.
- Add nearby body sentences to `text_checks` so a bad boundary cannot silently delete them.
- Add distinctive graph labels or axis-number runs to `forbidden_text` when they must not leak into paragraphs.

Use PDF-point coordinates shown on annotated candidate pages. Never use a whole-page crop. The builder rejects crops covering more than 75% of a page.

### 4. Configure text cleanup

Set:

- `running_headers` for repeated book or article headers.
- `header_patterns` only for reliable top-of-page regex patterns.
- `footer_patterns` only for reliable bottom-of-page regex patterns.
- `note_patterns` for source or provenance notes printed at page bottoms that should appear below an article heading.
- `replacements` for deterministic OCR mistakes confirmed against the scan.
- `skip_pages` for blank pages or scanned contents intentionally replaced by generated navigation.
- `front_matter` for publication notes, prefaces, or other sections that should remain in reading order.
- `page_offset` when printed page labels differ from PDF page numbers.

Do not make speculative OCR corrections. Compare every replacement against the source image.

### 5. Build

```powershell
& $PYTHON "$SKILL_DIR\scripts\build_epub.py" "$WORK_DIR\book-config.json"
& $PYTHON "$SKILL_DIR\scripts\review_visuals.py" "$WORK_DIR\book-config.json"
```

The build must produce both EPUB and companion TXT files. Review every generated-visual contact sheet. Open individual crops when labels, borders, legends, or neighboring body lines are close to an edge.

Adjust configuration and rebuild until all crops are complete and contain no unrelated body text.

### 6. Validate repeatedly

```powershell
& $PYTHON "$SKILL_DIR\scripts\validate_epub.py" "$WORK_DIR\book-config.json"
```

Run validation after every boundary or text-cleanup change and once more after the final rebuild. Do not report completion unless it passes.

The validator checks:

- EPUB ZIP ordering and integrity.
- XML/XHTML parsing, manifest, spine, links, navigation, and metadata.
- Exact reviewed visual count, captions, alt text, PNG validity, and absence of page-sized images.
- Every detected candidate being embedded or explicitly ignored.
- Article titles and dates.
- EPUB body and companion TXT equivalence.
- Required text, forbidden diagram-label leakage, sampled source-page text, and independent `ebooklib` parsing when available.

## Quality Gates

Complete the task only when all conditions hold:

1. Body text is selectable, searchable, and reflowable.
2. Whole scanned pages are not used as reading content.
3. Genuine figures, tables, diagrams, and photos are preserved as local crops.
4. Figure axes, legends, and table cells do not appear as loose body paragraphs.
5. Body sentences adjacent to visuals remain searchable.
6. Navigation uses real section or article titles.
7. Generated crops have been visually inspected at least twice: overview, then individual risky crops.
8. The final validator passes after the last build.

Retain intermediate pages, OCR data, configuration, contact sheets, and validators unless the user asks to remove them. They are the audit trail for future corrections.

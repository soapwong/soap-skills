# Synthetic scan fixtures

This directory documents the test fixture source and privacy boundary. The
actual PNG pages and OCR JSON are generated at test time under pytest's
temporary directory by `tests/support/fixture_factory.py`; no generated files
are stored here.

The factory uses only deterministic Python and Pillow drawing operations. It
covers ordinary single-column text, right-side visuals with left-side text,
two-column pages, multiline headings, repeated headers and footers, a table of
contents page, low-confidence OCR, captionless photos, sparse diagrams,
tables, captioned figures, boxed prose, and decorative frames. The latter
pages provide explicit visual gold boxes and intentional negative examples for
candidate precision and recall tests. Coordinates use a fixed 600 by 800 page,
and the OCR payload follows the prepared-scan manifest shape.

The source is synthetic and created locally for regression tests. It contains
no pages, images, OCR transcription, metadata, or other material copied from a
user-provided book. Generated artifacts must remain in temporary test output.

Licensing follows the repository-level status documented in the root
`README.md`; these fixtures and generated artifacts do not carry a separate
license grant.

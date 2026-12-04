# SLC Document Tools V31 - Document Formatter QA and automation

Release: `2026.12.04-v31-formatter-quality`.

This is an upgrade to the existing V30 Document Formatter tab, not a rewrite of the original SLC formatting engine. The separate Find & Add Images, Word to PDF, PDF Editor and PDF Cover Replacement workflows remain available. No database schema change is required.

## Install over your existing V30 repository

1. Make a branch or backup of the current repository.
2. Extract the V31 upgrade ZIP into the existing `slc-document-tools-main` repository root. Allow replacement of the listed files; leave all other files in place.
3. Do **not** remove your existing properly licensed `backend/fonts/` files. Proprietary font binaries are intentionally not included in the upgrade package. If using a full source-only archive, restore the font files through your private deployment process before deploying.
4. Run the backend regression tests: from `backend/`, `python -m pytest -q` (pytest is a development dependency). Ensure dependencies in `requirements.txt` are installed. LibreOffice, fontconfig and exact Garamond are needed for rendered QA and PDF tests.
5. Run `npm install`, `npm run lint` and `npm run build` from `frontend/` in your deployment/development environment. Existing frontend package versions are unchanged.
6. Commit the changes, deploy the backend to Railway and the frontend to Vercel using the existing configuration. Backend `/health` should report `2026.12.04-v31-formatter-quality`. Ensure both deployments use V31 before accepting production jobs.
7. Test one actual SLC chapter and a small course ZIP in staging before using a production course.

## Document Formatter workflow

Choose one processing mode before clicking the existing format button:

- **Format + structural QA (fast):** original formatting plus source comparison, heading hierarchy, image/relationship/placement checks, cached TOC structure, and structural spacing checks. No PDF rendering. Exact page layout is explicitly marked unverified.
- **Format + rendered QA + PDF export:** structural checks plus real LibreOffice rendering. Inspect page bodies for blank or sparse pages and large vertical gaps; check cached TOC numbers against identifiable rendered headings and printed footer numbers; export the rendered PDFs.
- **Formatter agent:** run the original formatter, make guarded structural/TOC repairs, perform full rendered QA, and export PDFs in one request. On an existing formatted revision, run the same guarded QA/repair/export sequence without applying a second cover. The agent is deterministic automation, not an autonomous external AI agent.

The new Quality assurance panel allows rerunning any mode, viewing findings by chapter, downloading a text validation report, downloading the generated PDF(s), and selecting earlier immutable revisions. A ZIP batch also has a chapter picker, rendered chapter preview and searchable paragraph editor. Edits support Heading 1-3, normal text, bullets, numbering, blank lines, pagination, keep-together, single-paragraph text replacement and cached TOC rebuild. Save creates a new course ZIP with only the selected chapter replaced; the original batch remains available. Skipped assignment briefs, written assignment templates and failed formatting files remain byte-for-byte unchanged. The PDF ZIP includes only successfully rendered formatted chapters and a validation report explaining partial exports.

## What the ten improvements do

| Requirement | V31 implementation |
|---|---|
| Heading detection | Compare visible numbering and source heading intent against SLC hierarchy. Flag mismatches; agent corrects unambiguous cases. |
| Content preservation | Compare normalised paragraph text and table-cell paragraphs, including counts, ordering, math text, note/text-box text and referenced image fingerprints. Unmatched source text is reported, not silently deleted. |
| Blank pages / whitespace | Structural checks and actual PDF-body inspection. Ignore the branded cover and intended sparse contents pages. Flag suspicious teaching-page whitespace; never blindly delete a rendered page. |
| Image QA | Check image relationships, duplicates, unresolved placeholders, section association, source-image heading changes and meaningful metadata. Optional pixel-level review uses the configured OpenRouter model. |
| TOC page verification | Compare cached numbers to actual rendered destinations and printed footer numbers; also look for the displayed PDF TOC entry. Ambiguous titles or unreadable footers are unverified. Agent patches confidently resolved cache numbers and re-renders to confirm stability. |
| Batch preview / edit | Select a formatted chapter, preview it as a PDF, edit supported body paragraphs, save a new ZIP revision. |
| Batch PDF conversion | Full QA and Agent produce a downloadable PDF ZIP directly from the formatter, with per-chapter success/failure reporting. |
| Final QA | Findings are classified as error, review or unverified; previous export/QA is invalidated after edits. |
| Consolidated report | Course outcome, counts, skipped/failed files, PDF export completeness, per-chapter content and layout findings, image associations and repair log. |
| Automated agent | One processing mode orchestrates format, guarded repair, rendering, validation, PDF export and reporting; no automatic academic rewriting or image replacement. |

## Review rules and limitations

- **Review required**: errors or potential issues need human attention. **Checks incomplete**: one or more checks were unavailable or inconclusive. **Automated checks passed**: the implemented checks reported no problems, not a guarantee of academic correctness.
- Source comparison normalises whitespace but does not infer meaning or certify equivalence of rewritten text. Legitimate cover replacement, removed old contents entries, replaced image markers, metadata changes, and intentional text edits can generate review findings. Paragraph and auxiliary-object comparisons cannot guarantee preservation of every embedded object, field, chart, equation layout or tracked-change detail. Check complex documents manually.
- Layout QA uses PDF text/drawing/image bounds, not a full human visual assessment. Blank pages and large whitespace are review findings because page breaks and sparse pages may be intentional. Exact TOC verification depends on detectable headings and printed page numbers; unresolved entries never count as verified. QA PDFs retain the actual rendered page sequence so that verification and export agree. Legacy separate Word-to-PDF behaviour is unchanged.
- Optional image vision is **off by default**. Configure `OPENROUTER_API_KEY` and `OPENROUTER_VISION_MODEL`, then opt in on the formatter form. This transmits teaching images and limited course/heading context to the configured model and may incur charges. The model is a relevance heuristic, not a scientific or medical accuracy guarantee. A maximum of 20 image references per chapter is sent to the model. No live provider requests were used in local testing; model responses were mocked. Without the model, visual relevance is marked unverified even if placement and metadata checks succeeded.
- The existing lightweight paragraph editor does not edit tables or arbitrary Word layout objects. Direct Word editing is still needed for complex layout changes. Agent only performs narrowly guarded heading, truly empty paragraph and TOC repairs, verifying protected content signatures. No rewriting or automatic selection of replacement images.
- Initial upload stores the original DOCX/ZIP in the existing job storage under an internal QA-source key to support comparisons in future revisions. Protect the storage bucket, set retention/lifecycle rules for originals and generated revisions, and confirm your data-handling requirements. This upgrade does not add authentication, job-ownership checks or role-based permissions; restrict the application to authorised users. Old jobs without stored originals can be checked, but source preservation will be marked unverified.
- Full QA / Agent are synchronous server requests; large ZIPs or slow image APIs may exceed deployment request limits. Use structural QA for large inputs first, then split into smaller batches if necessary. Durable background job scheduling is not included.
- Existing dependency versions and deployment configuration are retained. The full Next.js production build and deployed integration must be verified in your environment.

## API additions

Initial `POST /api/v1/formatter/format` and `/formatter/batch` accept `qa_mode=structural|full|agent` and `qa_vision=true|false`. Existing form fields remain supported. Existing job response fields remain; new results are in `details.quality` and `details.qa_pdf`.

All new routes below use `/api/v1/formatter/jobs/{job_id}` as their prefix:

- `POST /quality` with `{ "mode": "full", "vision": false }`: create a new QA revision; optional repair/export.
- `GET /quality-pdf`: current revision's QA PDF or PDF ZIP, with fingerprint validation.
- `GET /chapters`: list formatted batch members.
- `GET /chapter-paragraphs?chapter=formatted/...docx`: editable top-level paragraphs.
- `GET /chapter-preview?chapter=formatted/...docx`: rendered chapter PDF.
- `POST /chapter-edit`: `{ "chapter": "formatted/...docx", "action": "heading2", "paragraph_indices": [12] }`. For `replace_text`, supply `text` and exactly one index. `update_toc` requires no selection. Only exact formatted members of the stored batch are accepted; skipped documents cannot be edited by these endpoints.

## Validation performed in the working environment

- Full backend test suite (including the new V31 tests): **198 passed**, 9 subtests passed. With the user-supplied exact Garamond configured locally, real LibreOffice conversion and TOC-repair tests ran successfully.
- New tests cover source integrity (including table data), guarded heading correction, PDF blank page / printed page numbers, TOC cache patch integrity, actual LibreOffice rendering, duplicate chapter names, skipped-file preservation, partial conversion failure, immutable batch revisions, stale-export invalidation and image-relevance flags (mock model).
- TypeScript/JSX syntax transpilation: no syntax diagnostics. Full Next.js dependency installation, lint/type-check/build, browser UI tests, live APIs and Railway/Vercel deployment were not performed.

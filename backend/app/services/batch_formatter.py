"""ZIP batch formatting orchestration for the SLC document formatter."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import zipfile

from ..formatter.engine import process
from .linked_images import LinkedImageResult, download_linked_images
from .zip_utils import normalise_zip_name, safe_zip_member

ZIP_MIME = "application/zip"

_SKIP_PATTERNS = (
    re.compile(r"\bassignment[\s_-]*brief\b", re.IGNORECASE),
    re.compile(r"\bwritten[\s_-]*assignment[\s_-]*template\b", re.IGNORECASE),
)


class BatchFormatterError(ValueError):
    pass


@dataclass
class BatchDocument:
    archive_name: str
    filename: str
    payload: bytes


@dataclass
class BatchFailure:
    filename: str
    reason: str


@dataclass
class BatchResult:
    output_filename: str
    payload: bytes
    details: dict


@dataclass
class _Aggregate:
    detected: int = 0
    formatted: int = 0
    skipped: int = 0
    failed: int = 0
    linked_downloaded: int = 0
    linked_failed: int = 0
    images_inserted: int = 0
    linked_unplaced: int = 0
    formatted_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    failures: list[BatchFailure] = field(default_factory=list)


def should_skip_document(filename: str) -> bool:
    """Identify documents that should bypass the SLC content formatter."""
    stem = Path(filename).stem
    candidate = re.sub(r"[_-]+", " ", stem)
    return any(pattern.search(candidate) for pattern in _SKIP_PATTERNS)


def _unique_name(name: str, used: set[str]) -> str:
    candidate = name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 2
    while candidate.lower() in used:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used.add(candidate.lower())
    return candidate


def extract_batch_documents(zip_bytes: bytes) -> list[BatchDocument]:
    """Extract safe DOCX members from a user ZIP without writing paths to disk."""
    try:
        with zipfile.ZipFile(BytesIO(zip_bytes)) as archive:
            documents: list[BatchDocument] = []
            for info in archive.infolist():
                if info.is_dir() or not safe_zip_member(info.filename):
                    continue
                safe_name = normalise_zip_name(info.filename)
                if Path(safe_name).suffix.lower() != ".docx":
                    continue
                filename = PurePosixPath(safe_name).name
                documents.append(
                    BatchDocument(
                        archive_name=safe_name,
                        filename=filename,
                        payload=archive.read(info),
                    )
                )
    except zipfile.BadZipFile as exc:
        raise BatchFormatterError("The uploaded file is not a readable ZIP archive.") from exc

    if not documents:
        raise BatchFormatterError("No DOCX files were found in the ZIP archive.")
    return documents


def format_zip_batch(
    zip_bytes: bytes,
    *,
    zip_filename: str,
    awarding_body: str = "",
    course_name: str = "",
    unit_name: str = "",
    unit_number: str = "",
    chapter: str = "",
    auto_download_links: bool = True,
    cover_bytes: bytes | None = None,
    cover_ext: str = "jpg",
) -> BatchResult:
    """Format every eligible DOCX in a ZIP and return one structured ZIP."""
    documents = extract_batch_documents(zip_bytes)
    aggregate = _Aggregate(detected=len(documents))

    formatted_items: list[tuple[str, bytes]] = []
    skipped_items: list[tuple[str, bytes]] = []
    used_formatted: set[str] = set()
    used_skipped: set[str] = set()

    source_indices: dict[str, int] = {}
    image_reports: dict[str, dict] = {}
    for source_index, document in enumerate(documents):
        if should_skip_document(document.filename):
            aggregate.skipped += 1
            aggregate.skipped_files.append(document.filename)
            skipped_name = _unique_name(document.filename, used_skipped)
            skipped_items.append((skipped_name, document.payload))
            continue

        try:
            linked_result = LinkedImageResult()
            if auto_download_links:
                linked_result = download_linked_images(document.payload, [])

            result_bytes, log, validation_text, placement_report, image_catalog = process(
                document.payload,
                cover_bytes,
                cover_ext,
                awarding_body,
                course_name,
                chapter,
                linked_result.items,
                use_source_chapter=False,
                unit_number=unit_number,
                unit_name=unit_name,
                linked_image_urls={
                    entry.number: entry.url
                    for entry in linked_result.entries
                    if entry.status == "downloaded"
                },
                linked_image_anchor_texts={
                    entry.number: entry.anchor_text
                    for entry in linked_result.entries
                    if entry.status == "downloaded"
                },
            )
            aggregate.linked_downloaded += linked_result.to_dict()["downloaded"]
            aggregate.linked_failed += linked_result.to_dict()["failed"]
            placed_numbers = set(placement_report.used_image_numbers) if placement_report is not None else set()
            aggregate.images_inserted += placement_report.images_inserted if placement_report is not None else 0
            aggregate.linked_unplaced += sum(
                entry.status == "downloaded" and entry.number not in placed_numbers
                for entry in linked_result.entries
            )
            aggregate.formatted += 1

            formatted_name = _unique_name(
                f"{Path(document.filename).stem}_SLC_formatted.docx",
                used_formatted,
            )
            aggregate.formatted_files.append(formatted_name)
            formatted_items.append((formatted_name, result_bytes))
            source_indices[formatted_name] = source_index
            if placement_report is not None:
                image_reports[formatted_name] = {
                    "missing": list(placement_report.missing_numbers),
                    "unused": list(placement_report.unused_uploaded_images),
                    "unplaced_downloads": [entry.number for entry in linked_result.entries if entry.status == "downloaded" and entry.number not in placed_numbers],
                    "duplicates": image_catalog.duplicate_image_numbers if image_catalog is not None else [],
                }
        except Exception as exc:  # keep the rest of the batch moving
            aggregate.failed += 1
            aggregate.failures.append(BatchFailure(document.filename, str(exc)))
            # Keep the original DOCX rather than dropping a failed item. The
            # output archive intentionally has only formatted/ and skipped/.
            skipped_name = _unique_name(document.filename, used_skipped)
            skipped_items.append((skipped_name, document.payload))

    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        # Explicit directory entries keep both requested folders visible even
        # when one of them is empty. No reports or root-level report files are
        # written to the user-facing ZIP.
        archive.writestr("formatted/", b"")
        archive.writestr("skipped/", b"")
        for name, payload in formatted_items:
            archive.writestr(f"formatted/{name}", payload)
        for name, payload in skipped_items:
            archive.writestr(f"skipped/{name}", payload)

    stem = Path(zip_filename or "Course").stem.strip() or "Course"
    safe_stem = "".join(
        char if char.isalnum() or char in {"-", "_", " "} else "_"
        for char in stem
    )[:160]
    output_filename = f"{safe_stem}_SLC_formatted.zip"
    details = {
        "qa_source_indices": source_indices,
        "qa_image_reports": image_reports,
        "documents_detected": aggregate.detected,
        "formatted": aggregate.formatted,
        "skipped": aggregate.skipped,
        "failed": aggregate.failed,
        "formatted_files": aggregate.formatted_files,
        "skipped_files": aggregate.skipped_files,
        "failures": [
            {"filename": failure.filename, "reason": failure.reason}
            for failure in aggregate.failures
        ],
        "linked_images": {
            "downloaded": aggregate.linked_downloaded,
            "failed": aggregate.linked_failed,
            "not_inserted": aggregate.linked_unplaced,
            "inserted": aggregate.images_inserted,
        },
    }
    return BatchResult(output_filename, output.getvalue(), details)

"""Apply GEL formatting to the eligible Word documents in a ZIP archive."""

from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from .batch_formatter import should_skip_document
from .gel_formatter import GelFormatterError, format_gel_document
from .zip_utils import normalise_zip_name, safe_zip_member


def _unique_name(name: str, used: set[str]) -> str:
    path = PurePosixPath(name)
    candidate = name
    number = 2
    while candidate.casefold() in used:
        candidate = str(path.with_name(f"{path.stem}_{number}{path.suffix}"))
        number += 1
    used.add(candidate.casefold())
    return candidate


def format_gel_zip(payload: bytes, course_name: str = "", unit_number: str = "", unit_title: str = "") -> tuple[bytes, dict]:
    """Return a ZIP of GEL-formatted chapters, preserving other safe members."""
    output = BytesIO()
    used: set[str] = set()
    details = {
        "documents_detected": 0,
        "formatted": 0,
        "skipped": 0,
        "failed": 0,
        "formatted_files": [],
        "skipped_files": [],
        "failures": [],
        "footer_replacements": 0,
        "balanced_footers": 0,
        "cover_text_updated": bool(course_name or unit_number or unit_title),
    }
    try:
        with ZipFile(BytesIO(payload)) as source, ZipFile(output, "w", ZIP_DEFLATED) as destination:
            for member in source.infolist():
                if member.is_dir() or not safe_zip_member(member.filename):
                    continue
                name = normalise_zip_name(member.filename)
                content = source.read(member)
                if Path(name).suffix.casefold() != ".docx":
                    destination.writestr(_unique_name(name, used), content)
                    continue

                details["documents_detected"] += 1
                if PurePosixPath(name).parts[0].casefold() == "skipped" or should_skip_document(name):
                    saved_name = _unique_name(name, used)
                    destination.writestr(saved_name, content)
                    details["skipped"] += 1
                    details["skipped_files"].append(saved_name)
                    continue

                try:
                    formatted, report = format_gel_document(content, course_name, unit_number, unit_title)
                except GelFormatterError as exc:
                    saved_name = _unique_name(name, used)
                    destination.writestr(saved_name, content)
                    details["failed"] += 1
                    details["failures"].append({"filename": saved_name, "reason": str(exc)})
                    continue

                path = PurePosixPath(name)
                formatted_name = _unique_name(str(path.with_name(f"{path.stem}_GEL_formatted.docx")), used)
                destination.writestr(formatted_name, formatted)
                details["formatted"] += 1
                details["formatted_files"].append(formatted_name)
                details["footer_replacements"] += report["footer_replacements"]
                details["balanced_footers"] += report["balanced_footers"]
    except BadZipFile as exc:
        raise GelFormatterError("Upload a readable ZIP archive containing DOCX documents.") from exc

    if not details["documents_detected"]:
        raise GelFormatterError("No DOCX files were found in the ZIP archive.")
    if not details["formatted"]:
        reasons = "; ".join(f"{item['filename']}: {item['reason']}" for item in details["failures"][:3])
        raise GelFormatterError(f"No documents could be GEL-formatted. {reasons}".strip())
    return output.getvalue(), details

from __future__ import annotations

from io import BytesIO
from pathlib import Path, PurePosixPath
import shutil
import sys
import subprocess
import tempfile
import zipfile
import os

import fitz

from ..formatter.pdf_editing import remove_blank_second_page
from .zip_utils import safe_zip_member


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME = "application/pdf"
ZIP_MIME = "application/zip"


class WordToPdfError(ValueError):
    pass


def expand_word_inputs(file_items: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    documents: list[tuple[str, bytes]] = []
    for name, payload in file_items:
        suffix = Path(name).suffix.lower()
        if suffix == ".docx":
            documents.append((Path(name).name, payload))
            continue
        if suffix != ".zip":
            raise WordToPdfError(
                f"Unsupported file: {name}. Upload DOCX files or a ZIP containing DOCX files."
            )

        try:
            with zipfile.ZipFile(BytesIO(payload)) as archive:
                for info in archive.infolist():
                    if info.is_dir() or not safe_zip_member(info.filename):
                        continue
                    if Path(info.filename).suffix.lower() != ".docx":
                        continue
                    documents.append((PurePosixPath(info.filename).name, archive.read(info)))
        except zipfile.BadZipFile as exc:
            raise WordToPdfError(f"{name} is not a readable ZIP file.") from exc

    if not documents:
        raise WordToPdfError("No DOCX files were found in the upload.")
    return documents


def _unique_name(name: str, used: set[str]) -> str:
    candidate = name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 2
    while candidate.lower() in used:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used.add(candidate.lower())
    return candidate


def _font_match(family: str) -> str | None:
    """Return the family fontconfig would use for a requested font."""

    fc_match = shutil.which("fc-match")
    if not fc_match:
        return None
    try:
        completed = subprocess.run(
            [fc_match, "-f", "%{family}", family],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    result = (completed.stdout or "").strip()
    return result or None


def _is_exact_font_match(requested: str, resolved: str | None) -> bool:
    """True only when fontconfig resolves to the requested family itself."""

    if not resolved:
        return False
    requested_key = requested.casefold().strip()
    # fontconfig can return multiple comma-separated family aliases for the
    # same physical font. Accept only an exact family name, never a fallback
    # such as EB Garamond, Noto Serif, Liberation Serif, etc.
    families = [part.strip().casefold() for part in resolved.split(",") if part.strip()]
    return requested_key in families


def _require_exact_garamond() -> str:
    resolved = _font_match("Garamond")
    if not _is_exact_font_match("Garamond", resolved):
        shown = resolved or "unavailable"
        raise WordToPdfError(
            "Exact Garamond is not installed on the PDF conversion server "
            f"(fontconfig resolved the request to: {shown}). Conversion was stopped "
            "to prevent font substitution. Install a properly licensed Garamond "
            "font family in backend/fonts/ and redeploy Railway."
        )
    return resolved


def _rendered_pdf_fonts(pdf_payload: bytes) -> list[str]:
    """List font families actually used for visible PDF text."""
    rendered_fonts: set[str] = set()
    with fitz.open(stream=pdf_payload, filetype="pdf") as document:
        for page in document:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        if any(character.isalpha() for character in span.get("text", "")):
                            rendered_fonts.add(span.get("font", ""))
    return sorted(rendered_fonts)


def _verify_rendered_garamond(pdf_payload: bytes) -> list[str]:
    """Check the PDF itself: an installed font can still be substituted by LO."""
    rendered_fonts = _rendered_pdf_fonts(pdf_payload)
    substitutes = [font for font in rendered_fonts if "garamond" not in font.casefold()]
    if substitutes:
        raise WordToPdfError(
            "PDF export substituted Garamond with " + ", ".join(substitutes) +
            ". The PDF was not returned because its typography is incorrect."
        )
    return rendered_fonts


def convert_word_files(file_items: list[tuple[str, bytes]], *, preserve_pages: bool = False, require_garamond: bool = True) -> tuple[str, bytes, str, dict]:
    documents = expand_word_inputs(file_items)
    libreoffice = shutil.which("libreoffice") or shutil.which("soffice")
    if not libreoffice and sys.platform == "darwin":
        for directory in (Path.home() / "Applications", Path("/Applications")):
            libreoffice = shutil.which(str(directory / "LibreOffice.app/Contents/MacOS/soffice"))
            if libreoffice:
                break
    if not libreoffice:
        raise WordToPdfError(
            "LibreOffice is not installed on the processing server. The Railway Docker image must include LibreOffice."
        )

    # SLC/GEL formatted output is Garamond-only. The general Word-to-PDF tool
    # instead preserves whichever fonts the uploaded source document uses.
    garamond_family = _require_exact_garamond() if require_garamond else None

    converted: list[tuple[str, bytes]] = []
    used_names: set[str] = set()
    second_blank_pages_removed = 0
    all_rendered_fonts: set[str] = set()

    with tempfile.TemporaryDirectory() as tmp:
        input_dir = Path(tmp) / "input"
        output_dir = Path(tmp) / "output"
        profile_dir = Path(tmp) / "libreoffice-profile"
        input_dir.mkdir()
        output_dir.mkdir()
        profile_dir.mkdir()

        # Each request gets a separate LibreOffice profile. This avoids stale
        # font caches and lock conflicts when Railway processes conversions in
        # parallel.
        profile_arg = f"-env:UserInstallation={profile_dir.resolve().as_uri()}"

        for name, payload in documents:
            safe_docx_name = _unique_name(
                Path(name).name,
                set(p.name.lower() for p in input_dir.iterdir()),
            )
            input_path = input_dir / safe_docx_name
            input_path.write_bytes(payload)

            try:
                environment = os.environ.copy()
                if sys.platform == "darwin":
                    # The headless 'svp' plugin ignores macOS user fonts and
                    # silently substitutes Linux Libertine. The native VCL
                    # backend works headlessly and embeds actual Garamond.
                    environment["SAL_USE_VCLPLUGIN"] = "osx"
                completed = subprocess.run(
                    [
                        libreoffice,
                        profile_arg,
                        "--headless",
                        "--convert-to",
                        "pdf:writer_pdf_Export",
                        "--outdir",
                        str(output_dir),
                        str(input_path),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=180,
                    env=environment,
                )
            except subprocess.TimeoutExpired as exc:
                raise WordToPdfError(
                    f"LibreOffice did not finish converting {name} within 180 seconds. "
                    "Try a smaller DOCX or convert fewer documents at once."
                ) from exc
            except OSError as exc:
                raise WordToPdfError(
                    "LibreOffice could not be started on the conversion server. "
                    "Check the backend Docker image and LibreOffice installation."
                ) from exc
            if completed.returncode != 0:
                message = (
                    completed.stderr
                    or completed.stdout
                    or "LibreOffice conversion failed"
                ).strip()
                raise WordToPdfError(f"Could not convert {name}: {message}")

            generated = output_dir / (input_path.stem + ".pdf")
            if not generated.exists():
                raise WordToPdfError(f"LibreOffice did not produce a PDF for {name}.")

            pdf_payload = generated.read_bytes()
            rendered_fonts = _verify_rendered_garamond(pdf_payload) if require_garamond else _rendered_pdf_fonts(pdf_payload)
            all_rendered_fonts.update(rendered_fonts)
            removed_blank_second = False
            if not preserve_pages:
                pdf_payload, removed_blank_second = remove_blank_second_page(pdf_payload)
            if removed_blank_second:
                second_blank_pages_removed += 1

            pdf_name = _unique_name(Path(name).stem + ".pdf", used_names)
            converted.append((pdf_name, pdf_payload))
            generated.unlink(missing_ok=True)

    details = {
        "input_documents": len(documents),
        "converted_documents": len(converted),
        "pdf_font": "Garamond" if require_garamond else "source document fonts",
        "garamond_exact": require_garamond,
        "garamond_family": garamond_family,
        "rendered_fonts": sorted(all_rendered_fonts),
        "second_blank_pages_removed": second_blank_pages_removed,
    }
    if len(converted) == 1:
        return converted[0][0], converted[0][1], PDF_MIME, details

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in converted:
            archive.writestr(name, payload)
    return "converted_pdfs.zip", buffer.getvalue(), ZIP_MIME, details

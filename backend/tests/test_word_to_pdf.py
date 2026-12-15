import shutil
import sys
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

import fitz
from docx import Document

from app.services.word_to_pdf import (
    _font_match,
    _is_exact_font_match,
    _verify_rendered_garamond,
    convert_word_files,
    expand_word_inputs,
    WordToPdfError,
)


def make_docx(text="Hello"):
    doc = Document()
    doc.styles["Normal"].font.name = "Garamond"
    doc.add_paragraph(text).runs[0].font.name = "Garamond"
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


class WordToPdfTests(unittest.TestCase):
    def test_rejects_pdf_that_substituted_garamond(self):
        document = fitz.open()
        document.new_page().insert_text((72, 72), "Substituted text", fontname="helv")
        with self.assertRaisesRegex(WordToPdfError, "substituted Garamond"):
            _verify_rendered_garamond(document.tobytes())
        document.close()

    def test_exact_garamond_rejects_substitute_family(self):
        self.assertTrue(_is_exact_font_match("Garamond", "Garamond"))
        self.assertFalse(_is_exact_font_match("Garamond", "EB Garamond,EB Garamond 08"))
        self.assertFalse(_is_exact_font_match("Garamond", "Noto Serif"))

    def test_expands_docx_from_zip_and_ignores_other_files(self):
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("folder/a.docx", make_docx("A"))
            archive.writestr("notes.txt", b"ignore")
        documents = expand_word_inputs([("unit.zip", buffer.getvalue())])
        self.assertEqual(["a.docx"], [name for name, _ in documents])

    @unittest.skipUnless(
        (shutil.which("libreoffice") or shutil.which("soffice")
         or (sys.platform == "darwin" and (Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice").exists()))
        and _is_exact_font_match("Garamond", _font_match("Garamond")),
        "LibreOffice or exact Garamond not installed",
    )
    def test_converts_single_docx_to_pdf(self):
        name, payload, mime, details = convert_word_files([("sample.docx", make_docx())])
        self.assertEqual("sample.pdf", name)
        self.assertEqual("application/pdf", mime)
        self.assertTrue(payload.startswith(b"%PDF"))
        self.assertEqual(1, details["converted_documents"])
        self.assertEqual(["Garamond"], details["rendered_fonts"])


if __name__ == "__main__":
    unittest.main()

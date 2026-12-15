from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Inches, Pt
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.services.gel_formatter import GelFormatterError, format_gel_document
from app.services.gel_batch_formatter import format_gel_zip
from app.formatter.engine import process
from app.database import Base, get_db
from app.main import app, storage


def _bytes(document):
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_gel_formatter_preserves_body_and_replaces_only_footer_name():
    source = Document()
    source.styles["Normal"].font.name = "Georgia"
    source.styles["Normal"].font.size = Pt(11)
    source.styles["Normal"].paragraph_format.space_after = Pt(5)
    source.styles["Heading 1"].font.size = Pt(15)
    source.sections[0].top_margin = Inches(1.4)
    source.add_heading("Original heading", level=1)
    source.add_paragraph("Original body wording.")
    source.add_table(rows=1, cols=1).cell(0, 0).text = "Original table text."
    footer = source.sections[0].footer.paragraphs[0]
    footer.add_run("© South ")
    footer.add_run("London College")
    footer.add_run(" | Page 1")

    payload, details = format_gel_document(_bytes(source))
    result = Document(BytesIO(payload))

    assert [paragraph.text for paragraph in result.paragraphs] == [paragraph.text for paragraph in source.paragraphs]
    assert result.tables[0].cell(0, 0).text == "Original table text."
    assert result.sections[0].footer.paragraphs[0].text == "© Global Edulink | Page 1"
    assert details["footer_replacements"] == 1
    assert result.styles["Normal"].font.name == "Georgia"
    assert result.styles["Normal"].font.size.pt == 11
    assert result.styles["Normal"].paragraph_format.space_after.pt == 5
    assert result.styles["Heading 1"].font.size.pt == 15
    assert result.sections[0].top_margin == source.sections[0].top_margin
    assert result.paragraphs[0]._p.xpath(".//w:pBdr/w:left")[0].get(qn("w:color")) == "1F4E79"


def test_gel_formatter_does_not_add_a_footer_when_none_exists():
    source = Document()
    source.add_paragraph("Keep this text.")
    assert not any(rel.reltype == RT.FOOTER for rel in source.part.rels.values())

    payload, details = format_gel_document(_bytes(source))
    result = Document(BytesIO(payload))

    assert result.paragraphs[0].text == "Keep this text."
    assert not any(rel.reltype == RT.FOOTER for rel in result.part.rels.values())
    assert details["footer_replacements"] == 0


def test_gel_formatter_restyles_green_cover_without_changing_title():
    source = Document()
    image = Image.new("RGB", (300, 440), "white")
    for y in range(320, 440):
        for x in range(300):
            image.putpixel((x, y), (25, 153, 160))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    source.add_paragraph().add_run().add_picture(BytesIO(buffer.getvalue()))
    source.add_paragraph("")
    source.add_paragraph("Original cover title")
    source.add_heading("Original heading", level=1)

    payload, details = format_gel_document(_bytes(source))
    result = Document(BytesIO(payload))
    blip = result.paragraphs[0]._p.xpath(".//a:blip")[0]
    part = result.part.related_parts[blip.get(qn("r:embed"))]
    with Image.open(BytesIO(part.blob)) as cover:
        assert cover.convert("RGB").getpixel((150, 400)) == (17, 22, 27)
    assert result.paragraphs[2].text == "Original cover title"
    assert result.paragraphs[3].text == "Original heading"
    assert result.paragraphs[3]._p.xpath(".//w:pBdr/w:left")[0].get(qn("w:color")) == "1F4E79"
    assert details["cover_restyled"] is True


def test_gel_formatter_places_course_and_unit_on_separate_cover_lines():
    source = Document()
    image = Image.new("RGB", (300, 440), (25, 153, 160))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    source.add_paragraph().add_run().add_picture(BytesIO(buffer.getvalue()))
    source.add_paragraph("Old cover title")
    source.add_heading("Lesson heading", level=1)
    source.add_paragraph("Keep lesson wording.")

    payload, details = format_gel_document(_bytes(source), "Course name", "Unit 01", "Unit title")
    result = Document(BytesIO(payload))
    assert [p.text for p in result.paragraphs[1:5]] == [
        "Course name", "Unit 01: Unit title", "Lesson heading", "Keep lesson wording."
    ]
    assert details["cover_text_updated"] is True
    assert result.paragraphs[1].runs[0].font.color.rgb == (255, 255, 255)


def test_gel_formatter_edits_slc_cover_textboxes_without_touching_lesson_text():
    source = Document()
    source.add_heading("Lesson heading", level=1)
    source.add_paragraph("Keep the lesson wording exactly.")
    slc = process(_bytes(source), None, "jpg", "Award", "Old course", "Chapter 3", [])[0]
    original = Document(BytesIO(slc))
    assert original.paragraphs[1]._p.xpath(".//w:txbxContent")

    payload, details = format_gel_document(slc, "New course", "03", "Unit title")
    result = Document(BytesIO(payload))

    assert [paragraph.text for paragraph in result.paragraphs] == [
        paragraph.text for paragraph in original.paragraphs
    ]
    for box in result.paragraphs[1]._p.xpath(".//w:txbxContent"):
        lines = ["".join(node.text or "" for node in paragraph.iter(qn("w:t")))
                 for paragraph in box.findall(qn("w:p"))]
        assert lines[:2] == ["New course", "Unit 03: Unit title"]
        assert all(not line for line in lines[2:])
    assert details["cover_text_updated"] is True


def test_gel_formatter_requires_complete_cover_text():
    source = Document()
    source.add_paragraph("Keep wording.")
    try:
        format_gel_document(_bytes(source), "Course name", "", "Unit title")
    except GelFormatterError as exc:
        assert "Enter course name, unit number, and unit title" in str(exc)
    else:
        raise AssertionError("Partial cover text should not be accepted")


def test_gel_zip_formats_chapters_and_preserves_skipped_documents():
    source = Document()
    source.add_heading("Lesson heading", level=1)
    source.add_paragraph("Keep this lesson wording.")
    slc = process(_bytes(source), None, "jpg", "Award", "Old course", "Chapter 3", [])[0]
    assignment = _bytes(Document())
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr("formatted/Chapter 3_SLC_formatted.docx", slc)
        output.writestr("skipped/Assignment Brief.docx", assignment)
        output.writestr("notes.txt", b"Keep this file.")

    payload, details = format_gel_zip(archive.getvalue(), "New course", "03", "Unit title")
    with ZipFile(BytesIO(payload)) as output:
        assert output.read("skipped/Assignment Brief.docx") == assignment
        assert output.read("notes.txt") == b"Keep this file."
        chapter = Document(BytesIO(output.read(details["formatted_files"][0])))
    assert details["formatted"] == 1
    assert details["skipped"] == 1
    assert details["failed"] == 0
    assert [node.text for node in chapter.paragraphs[1]._p.xpath(".//w:txbxContent")[0].iter(qn("w:t"))
            if node.text][:2] == ["New course", "Unit 03: Unit title"]
    assert "Keep this lesson wording." in [paragraph.text for paragraph in chapter.paragraphs]


def test_gel_formatter_route_is_registered_in_new_backend_build():
    assert any(
        route.path == "/api/v1/gel-formatter/format" and "POST" in route.methods
        for route in app.routes
    )


def test_gel_upload_and_pdf_export_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    def db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    try:
        with TemporaryDirectory() as tmp, patch.object(storage, "local_dir", Path(tmp)), patch.object(storage, "s3", None):
            client = TestClient(app)
            source = Document()
            cover = BytesIO()
            Image.new("RGB", (300, 440), (25, 153, 160)).save(cover, format="PNG")
            source.add_paragraph().add_run().add_picture(BytesIO(cover.getvalue()))
            source.add_paragraph("Old cover title")
            source.add_paragraph("Keep this lesson text.")
            upload = client.post(
                "/api/v1/gel-formatter/format",
                data={"course_name": "Course name", "unit_number": "01", "unit_title": "Unit title"},
                files={"document": ("lesson.docx", _bytes(source), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
            assert upload.status_code == 200, upload.text
            job = upload.json()
            output = Document(BytesIO(client.get(job["download_url"]).content))
            assert [p.text for p in output.paragraphs[1:4]] == [
                "Course name", "Unit 01: Unit title", "Keep this lesson text."
            ]
            with patch("app.main.convert_word_files", return_value=("lesson_GEL_formatted.pdf", b"%PDF-1.4 test", "application/pdf", {})) as convert:
                pdf = client.post(f"/api/v1/jobs/{job['id']}/convert-to-pdf")
            assert pdf.status_code == 200, pdf.text
            assert pdf.json()["output_filename"] == "lesson_GEL_formatted.pdf"
            assert convert.call_args.kwargs["preserve_pages"] is True
            client.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_gel_zip_upload_exports_pdf_zip_without_skipped_assignment():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    def db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db
    try:
        with TemporaryDirectory() as tmp, patch.object(storage, "local_dir", Path(tmp)), patch.object(storage, "s3", None):
            client = TestClient(app)
            source = Document()
            source.add_paragraph("Keep the chapter text.")
            archive = BytesIO()
            with ZipFile(archive, "w") as output:
                output.writestr("formatted/chapter.docx", _bytes(source))
                output.writestr("skipped/Assignment Brief.docx", _bytes(Document()))
            upload = client.post(
                "/api/v1/gel-formatter/format",
                files={"document": ("course.zip", archive.getvalue(), "application/zip")},
            )
            assert upload.status_code == 200, upload.text
            job = upload.json()
            assert job["details"]["formatted"] == 1
            assert job["output_filename"] == "course_GEL_formatted.zip"
            with patch("app.main.convert_word_files", return_value=("chapter.pdf", b"%PDF-1.4 test", "application/pdf", {})) as convert:
                pdf = client.post(f"/api/v1/jobs/{job['id']}/convert-to-pdf")
            assert pdf.status_code == 200, pdf.text
            assert convert.call_args.kwargs["preserve_pages"] is True
            assert len(convert.call_args.args[0]) == 1
            pdf_job = pdf.json()
            assert pdf_job["output_filename"].endswith("_PDFs.zip")
            with ZipFile(BytesIO(client.get(pdf_job["download_url"]).content)) as result:
                assert result.namelist() == ["chapter.pdf"]
            client.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()

from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from docx import Document
from docx.enum.style import WD_STYLE_TYPE

from app.formatter.engine import process
from app.formatter.heading_styles import qn


def test_generated_cover_chapter_is_18pt_and_subheadings_are_black_bold():
    source = Document()
    source.add_paragraph("1 Main section", style="Heading 1")
    source.add_paragraph("1.1 Subsection", style="Heading 2")
    buffer = BytesIO()
    source.save(buffer)
    output = process(buffer.getvalue(), None, "jpg", "Award", "Course", "Chapter 1 – Title", [])[0]

    with ZipFile(BytesIO(output)) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
        styles = ET.fromstring(archive.read("word/styles.xml"))

    chapter_runs = [run for text_box in document.iter(qn("txbxContent"))
                    for paragraph in text_box.iter(qn("p"))
                    if "Chapter 1 – Title" in "".join(t.text or "" for t in paragraph.iter(qn("t")))
                    for run in paragraph.iter(qn("r"))
                    if any("Chapter 1 – Title" in (t.text or "") for t in run.iter(qn("t")))]
    assert chapter_runs
    assert all(run.find("./" + qn("rPr") + "/" + qn("sz")).get(qn("val")) == "36"
               for run in chapter_runs)
    for name in ("Heading2", "Heading3"):
        style = next(node for node in styles.iter(qn("style"))
                     if node.get(qn("styleId")) == name)
        assert style.find("./" + qn("rPr") + "/" + qn("color")).get(qn("val")) == "000000"
        assert style.find("./" + qn("rPr") + "/" + qn("b")).get(qn("val")) == "1"


def test_existing_source_footer_is_replaced_on_content_pages():
    source = Document()
    source.add_paragraph("1 Main section", style="Heading 1")
    source.add_paragraph("Teaching content.")
    source.sections[0].footer.paragraphs[0].text = "Original custom footer"
    buffer = BytesIO()
    source.save(buffer)
    output = process(buffer.getvalue(), None, "jpg", "Award", "Course", "Chapter 1", [])[0]

    with ZipFile(BytesIO(output)) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
        relationships = ET.fromstring(archive.read("word/_rels/document.xml.rels"))
        footer_targets = {rel.get("Id"): rel.get("Target") for rel in relationships
                          if rel.get("Type", "").endswith("/footer")}
    sections = list(document.iter(qn("sectPr")))
    content_refs = [ref for section in sections[1:] for ref in section.findall(qn("footerReference"))]
    assert {ref.get(qn("type")) for ref in content_refs} == {"default", "even"}
    assert all("slc_footer" in footer_targets[ref.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")]
               for ref in content_refs)


def test_source_table_text_style_survives_template_styles():
    source = Document()
    source.styles.add_style("Table Text", WD_STYLE_TYPE.PARAGRAPH)
    source.add_paragraph("Chapter content", style="Heading 1")
    table = source.add_table(rows=2, cols=2)
    for cell, value in zip(
        (table.cell(0, 0), table.cell(0, 1), table.cell(1, 0), table.cell(1, 1)),
        ("Factor", "Example", "Internal quality", "Add an invoice check"),
    ):
        cell.paragraphs[0].style = source.styles["Table Text"]
        cell.paragraphs[0].text = value
    buffer = BytesIO()
    source.save(buffer)

    output = process(buffer.getvalue(), None, "jpg", "Award", "Course", "Chapter 1", [])[0]
    with ZipFile(BytesIO(output)) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
        styles = ET.fromstring(archive.read("word/styles.xml"))

    table_style = next(style for style in styles.iter(qn("style"))
                       if style.get(qn("styleId")) == "TableText")
    assert table_style.find("./" + qn("rPr") + "/" + qn("rFonts")).get(qn("ascii")) == "Garamond"
    assert any(paragraph.find("./" + qn("pPr") + "/" + qn("pStyle")) is not None
               and paragraph.find("./" + qn("pPr") + "/" + qn("pStyle")).get(qn("val")) == "TableText"
               for paragraph in document.iter(qn("tbl")) for paragraph in paragraph.iter(qn("p")))


def test_unit_metadata_stays_with_first_teaching_heading():
    source = Document()
    source.styles.add_style("Unit Detail", WD_STYLE_TYPE.PARAGRAPH)
    source.styles.add_style("Unit Reference", WD_STYLE_TYPE.PARAGRAPH)
    source.add_paragraph("Unit 10 – Respond to change", style="Unit Detail")
    source.add_paragraph("Unit reference: Y/505/9705", style="Unit Reference")
    source.add_paragraph("Unit introduction", style="Heading 1")
    source.add_paragraph("Teaching content remains here.")
    buffer = BytesIO()
    source.save(buffer)
    output = process(buffer.getvalue(), None, "jpg", "Award", "Course", "Chapter 3", [])[0]
    with ZipFile(BytesIO(output)) as archive:
        document = ET.fromstring(archive.read("word/document.xml"))
    heading = next(paragraph for paragraph in document.iter(qn("p"))
                   if "".join(node.text or "" for node in paragraph.iter(qn("t"))) == "Unit introduction")
    assert heading.find("./" + qn("pPr") + "/" + qn("pageBreakBefore")) is None

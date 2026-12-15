from copy import deepcopy
from io import BytesIO
import zipfile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.style import WD_STYLE_TYPE

from app.formatter.engine import process
from app.services.batch_formatter import format_zip_batch
from app.services.formatter_quality import profile, run_quality, parse, replace_document_xml
from app.services.formatter_workflow import quality_workflow


def docx_bytes(doc):
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def format_doc(source):
    return process(source, None, "jpg", "SLC", "Science", "Chapter 1", [])[0]


def findings(report):
    return {item["code"] for item in report["findings"]}


def toc_rows(payload):
    with zipfile.ZipFile(BytesIO(payload)) as docx:
        root = parse(docx.read("word/document.xml"))
    result = []
    for paragraph in root.iter(qn("w:p")):
        props = paragraph.find(qn("w:pPr"))
        style = props.find(qn("w:pStyle")) if props is not None else None
        link = paragraph.find(qn("w:hyperlink"))
        if style is not None and link is not None and style.get(qn("w:val")).startswith("TOC"):
            result.append(("".join(n.text for n in link.iter(qn("w:t"))), style.get(qn("w:val"))))
    return result


def add_toc_entry(doc, text, level, page="2"):
    style_name = f"TOC {level}"
    if style_name not in doc.styles:
        doc.styles.add_style(style_name, WD_STYLE_TYPE.PARAGRAPH)
    return doc.add_paragraph(f"{text}\t{page}", style=style_name)


def add_bookmark(paragraph, name, bookmark_id):
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bookmark_id))
    start.set(qn("w:name"), name)
    paragraph._p.append(start)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bookmark_id))
    paragraph._p.append(end)


def add_field_char(paragraph, kind):
    node = OxmlElement("w:fldChar")
    node.set(qn("w:fldCharType"), kind)
    paragraph.add_run()._r.append(node)


def test_styled_toc_corrects_hierarchy_and_ignores_list_example_and_table():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    add_toc_entry(doc, "01.01 : Introduction", 2)
    add_toc_entry(doc, "1.1.2 Risks & Benefits", 1)
    add_toc_entry(doc, "1.1.1.1 — Case Review", 1)
    add_toc_entry(doc, "Further Reading", 2)
    doc.add_paragraph("1.1 INTRODUCTION", "Heading 3")
    doc.add_paragraph("1 . 1 . 1 — Risks and benefits", "Heading 2")
    doc.add_paragraph("1.1.1.1 Case review")
    doc.add_paragraph("Further reading", "Heading 1")
    doc.add_paragraph("1.1.2 Enter your observations", "List Number")
    doc.add_paragraph("• 1.1.3 Note the outcome")
    doc.add_paragraph("Example 1: 1.1.4 Calculate the result")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "1.1.5 Tabular result"
    source = docx_bytes(doc)

    output = format_doc(source)
    assert toc_rows(output) == [
        ("1.1 INTRODUCTION", "TOC1"),
        ("1 . 1 . 1 — Risks and benefits", "TOC2"),
        ("1.1.1.1 Case review", "TOC3"),
        ("Further reading", "TOC2"),
    ]
    body = {title: level for title, level, _ in profile(output)}
    for title in (
        "1.1.2 Enter your observations", "• 1.1.3 Note the outcome",
        "Example 1: 1.1.4 Calculate the result", "1.1.5 Tabular result",
    ):
        assert not body[title].startswith("Heading")
    report = run_quality(output, source).report
    assert report["unmatched_source_paragraphs"] == 0
    assert report["headings"] == {
        "source_toc_entries": 4, "matched_source_entries": 4,
        "body_headings": 4, "toc_structure_issues": 0,
    }
    assert "heading_style" not in findings(report)


def test_gallery_toc_uses_bookmark_to_resolve_duplicate_titles():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    entry = add_toc_entry(doc, "Key concepts", 2)
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), "_Toc00001001")
    entry._p.append(link)
    control = OxmlElement("w:sdt")
    props = OxmlElement("w:sdtPr")
    part = OxmlElement("w:docPartObj")
    gallery = OxmlElement("w:docPartGallery")
    gallery.set(qn("w:val"), "Table of Contents")
    part.append(gallery)
    props.append(part)
    control.append(props)
    content = OxmlElement("w:sdtContent")
    control.append(content)
    entry._p.addprevious(control)
    content.append(entry._p)

    doc.add_paragraph("Key concepts")
    doc.add_paragraph("Read this overview before the exercise.")
    target = doc.add_paragraph("Key concepts")
    add_bookmark(target, "_Toc00001001", 1001)
    source = docx_bytes(doc)
    output = format_doc(source)

    assert [level for title, level, _ in profile(output) if title == "Key concepts"] == ["", "Heading2"]
    report = run_quality(output, source).report
    assert report["headings"]["toc_structure_issues"] == 0
    assert not findings(report) & {"toc_heading_ambiguous", "heading_style", "toc_invalid_target"}


def test_stale_bookmark_conflicts_with_text_match():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    entry = add_toc_entry(doc, "Anatomy", 2)
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), "_TocStale")
    entry._p.append(link)
    doc.add_paragraph("Anatomy")
    wrong = doc.add_paragraph("Introduction", "Heading 1")
    add_bookmark(wrong, "_TocStale", 12)
    source = docx_bytes(doc)

    output = format_doc(source)
    assert toc_rows(output) == []
    assert "toc_target_conflict" in findings(run_quality(output, source).report)


def test_complex_field_captures_unstyled_results_and_stops_at_outer_end():
    doc = Document()
    begin = doc.add_paragraph()
    add_field_char(begin, "begin")
    for value in (" TO", "C \\o \"1-3\""):
        instruction = OxmlElement("w:instrText")
        instruction.text = value
        begin.add_run()._r.append(instruction)
    add_field_char(begin, "separate")
    entry = doc.add_paragraph("1.1 Measurement\t")
    add_field_char(entry, "begin")
    instruction = OxmlElement("w:instrText")
    instruction.text = " PAGEREF _Measurement "
    entry.add_run()._r.append(instruction)
    add_field_char(entry, "separate")
    entry.add_run("2")
    add_field_char(entry, "end")
    doc.add_paragraph("1.1.1 Calibration\t3")
    add_field_char(doc.add_paragraph(), "end")
    doc.add_paragraph("1.1 Measurement")
    doc.add_paragraph("1.1.1 Calibration")
    doc.add_paragraph("The calibration result should remain in the formatted body.")
    source = docx_bytes(doc)

    output = format_doc(source)
    assert toc_rows(output) == [("1.1 Measurement", "TOC1"), ("1.1.1 Calibration", "TOC2")]
    assert run_quality(output, source).report["unmatched_source_paragraphs"] == 0


def test_manual_toc_preserves_teaching_before_it_and_flags_stale_and_ambiguous_entries():
    doc = Document()
    doc.add_paragraph("Review the safety instructions before proceeding.")
    doc.add_paragraph("Contents")
    doc.add_paragraph("1.1 Preparation ........ ii")
    doc.add_paragraph("1.1.1 Equipment 4")
    doc.add_paragraph("Shared title\t6")
    doc.add_paragraph("Retired section\t9")
    doc.add_paragraph("1.1 Preparation")
    doc.add_paragraph("1.1.1 Equipment")
    doc.add_paragraph("1.1.1.1 Cleaning", "Heading 1")
    doc.add_paragraph("Shared title")
    doc.add_paragraph("This paragraph belongs to the first section.")
    doc.add_paragraph("Shared title")
    source = docx_bytes(doc)

    output = format_doc(source)
    assert toc_rows(output) == [
        ("1.1 Preparation", "TOC1"), ("1.1.1 Equipment", "TOC2"),
    ]
    report = run_quality(output, source).report
    assert report["unmatched_source_paragraphs"] == 0
    assert {"toc_heading_ambiguous", "toc_heading_missing"} <= findings(report)
    assert [level for title, level, _ in profile(output) if title == "Shared title"] == ["", ""]


def test_subheading_outside_source_toc_stays_with_its_first_body_paragraph():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    add_toc_entry(doc, "2.1 Safety", 1)
    doc.add_paragraph("2.1 Safety", "Heading 1")
    doc.add_paragraph("Inspections help maintain safe environments.")
    subheading = doc.add_paragraph("Recording and Reporting Accidents and Incidents")
    subheading.add_run().bold = True
    outline = OxmlElement("w:outlineLvl")
    outline.set(qn("w:val"), "1")
    subheading._p.get_or_add_pPr().append(outline)
    doc.add_paragraph("Accurate record keeping is important for monitoring safety.")

    output = format_doc(docx_bytes(doc))
    assert toc_rows(output) == [("2.1 Safety", "TOC1")]
    with zipfile.ZipFile(BytesIO(output)) as package:
        root = parse(package.read("word/document.xml"))
    paragraph = next(p for p in root.iter(qn("w:p")) if
                     "".join(t.text or "" for t in p.iter(qn("w:t")))
                     == "Recording and Reporting Accidents and Incidents")
    props = paragraph.find(qn("w:pPr"))
    assert props.find(qn("w:pStyle")).get(qn("w:val")) == "Normal"
    assert props.find(qn("w:outlineLvl")) is None
    assert props.find(qn("w:keepNext")).get(qn("w:val")) == "1"
    assert ("Accurate record keeping is important for monitoring safety.", "") in [
        (title, level) for title, level, _ in profile(output)
    ]


def test_missing_or_unclosed_toc_preserves_content_uses_styles_and_flags_manual_peers():
    doc = Document()
    begin = doc.add_paragraph()
    add_field_char(begin, "begin")
    instruction = OxmlElement("w:instrText")
    instruction.text = " TOC "
    begin.add_run()._r.append(instruction)
    add_field_char(begin, "separate")
    doc.add_paragraph("1.1 Main topic")
    doc.add_paragraph("The original academic wording stays in this paragraph.")
    doc.add_paragraph("Teaching detail", "Heading 2")
    custom = doc.styles.add_style("Custom section", WD_STYLE_TYPE.PARAGRAPH)
    outline = OxmlElement("w:outlineLvl")
    outline.set(qn("w:val"), "1")
    custom.element.get_or_add_pPr().append(outline)
    doc.add_paragraph("Custom heading", custom)
    doc.add_paragraph("1.1.1.1 Instructor notes", "Heading 1")
    doc.add_paragraph("1.2 Collect specimens")
    doc.add_paragraph("1.3 Record results")
    doc.add_paragraph("1. Use the same instrument each time.")
    doc.add_paragraph("Contents", "Heading 2")
    doc.add_paragraph("This is a teaching heading about the contents of a sample.")
    source = docx_bytes(doc)

    output = format_doc(source)
    assert toc_rows(output) == [
        ("1.1 Main topic", "TOC1"), ("Teaching detail", "TOC2"), ("Custom heading", "TOC2"),
        ("1.1.1.1 Instructor notes", "TOC3"), ("Contents", "TOC2"),
    ]
    report = run_quality(output, source).report
    assert report["unmatched_source_paragraphs"] == 0
    assert "heading_uncertain" in findings(report)


def test_automatic_numbering_is_preserved_on_a_heading_and_an_ordinary_list():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    add_toc_entry(doc, "1.1.1 Theory", 2)
    heading = doc.add_paragraph("Theory", "Heading 1")
    num = heading._p.get_or_add_pPr().get_or_add_numPr()
    num.get_or_add_ilvl().val = 0
    num.get_or_add_numId().val = 5
    doc.add_paragraph("Write an observation", "List Number")
    source = docx_bytes(doc)
    output = format_doc(source)

    result = Document(BytesIO(output))
    by_title = {p.text: p for p in result.paragraphs}
    assert by_title["Theory"].style.name == "Heading 2"
    for title in ("Theory", "Write an observation"):
        assert by_title[title]._p.pPr.numPr.numId.val > 0
    assert not by_title["Write an observation"].style.name.startswith("Heading")
    numbering = result.part.numbering_part.element
    list_id = by_title["Write an observation"]._p.pPr.numPr.numId.val
    instance = next(node for node in numbering.findall(qn("w:num"))
                    if node.get(qn("w:numId")) == str(list_id))
    abstract_id = instance.find(qn("w:abstractNumId")).get(qn("w:val"))
    definition = next(node for node in numbering.findall(qn("w:abstractNum"))
                      if node.get(qn("w:abstractNumId")) == abstract_id)
    assert definition.find(".//" + qn("w:numFmt")).get(qn("w:val")) == "decimal"


def test_batch_qa_reports_missing_duplicate_and_mislevelled_cached_entries():
    doc = Document()
    doc.add_paragraph("Table of Contents")
    add_toc_entry(doc, "1.1 Preparation", 1)
    add_toc_entry(doc, "1.1.1 Equipment", 2)
    doc.add_paragraph("1.1 Preparation")
    doc.add_paragraph("1.1.1 Equipment")
    source = docx_bytes(doc)
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("chapter.docx", source)
    batch = format_zip_batch(buffer.getvalue(), zip_filename="course.zip", auto_download_links=False)
    _, summary, report, _, _ = quality_workflow(
        batch.payload, batch.output_filename, batch.details, buffer.getvalue()
    )
    chapter = next(iter(summary["chapters"].values()))
    assert chapter["headings"]["matched_source_entries"] == 2
    assert "Original TOC: 2 of 2" in report

    with zipfile.ZipFile(BytesIO(batch.payload)) as archive:
        output = archive.read("formatted/chapter_SLC_formatted.docx")
    with zipfile.ZipFile(BytesIO(output)) as docx:
        root = parse(docx.read("word/document.xml"))
    rows = [p for p in root.iter(qn("w:p")) if p.find(qn("w:hyperlink")) is not None]
    first, second = rows
    first.find(qn("w:pPr")).find(qn("w:pStyle")).set(qn("w:val"), "TOC3")
    second.addnext(deepcopy(first))
    second.getparent().remove(second)
    changed = replace_document_xml(output, root)
    codes = findings(run_quality(changed, source).report)
    assert {"toc_level_mismatch", "toc_missing_entry", "toc_duplicate_entry"} <= codes

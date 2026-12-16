from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import fitz
import pytest

from app.formatter.engine import process
from app.services.batch_formatter import format_zip_batch
from app.services.formatter_quality import cached_toc, parse, profile, report_text, run_quality
from app.services.formatter_workflow import chapter_bytes, chapter_members, quality_workflow
from app.services.word_to_pdf import _font_match, _is_exact_font_match

CONTENT = [
    ("1.1 Safe handling", "Heading1"),
    ("Working definitions", "Heading2"),
    ("Keep the original academic wording and preserve the required safety sequence.", ""),
]
SPLIT_DETAILS_LINES = [
    "NCFE CACHE Level 2 Certificate in Understanding Children and",
    "Young People's Mental Health",
    "(603/2813/7)",
    "Unit 04",
    "Understand the impact of children and young people’s mental",
    "health concerns",
    "T/616/8103",
    "Chapter 01",
    "Understand the impact mental health concerns can have on",
    "children and young people",
]


def serialise(doc):
    docx = BytesIO()
    doc.save(docx)
    return docx.getvalue()


def format_doc(source, *, award="", course="", chapter="", **unit_details):
    return process(source, None, "jpg", award, course, chapter, [], **unit_details)[0]


def body_rows(document):
    return [(title, level) for title, level, in_table in profile(document) if not in_table]


def add_chapter(doc):
    doc.add_paragraph("Table of Contents")
    doc.add_paragraph("1.1 Safe handling\t2")
    if "TOC 2" not in doc.styles:
        doc.styles.add_style("TOC 2", WD_STYLE_TYPE.PARAGRAPH)
    doc.add_paragraph("Working definitions\t2", "TOC 2")
    doc.add_page_break()
    doc.add_paragraph(CONTENT[0][0], "Heading 3")
    doc.add_paragraph(CONTENT[1][0])
    doc.add_paragraph(CONTENT[2][0])


def add_labelled_details(doc, chapter=1, unit_number=4):
    for item in (
        "Awarding body: Example Awards",
        "Qualification name: Certificate in Laboratory Practice",
        "Qualification reference number: 603/4567/8",
        f"Unit number: {unit_number}",
        "Unit name: Laboratory Procedures",
        "Unit reference number: D/123/4567",
        f"Chapter number: {chapter}",
        "Chapter title: Instruments and Materials",
    ):
        doc.add_paragraph(item)


def standard_source():
    doc = Document()
    add_labelled_details(doc)
    doc.add_section(WD_SECTION_START.NEW_PAGE)
    doc.add_page_break()
    add_chapter(doc)
    return serialise(doc)


def cover_text(output):
    with ZipFile(BytesIO(output)) as package:
        root = parse(package.read("word/document.xml"))
    textbox = next(root.iter(qn("w:txbxContent")))
    return ["".join(run.text or "" for run in p.iter(qn("w:t"))) for p in textbox.findall(qn("w:p"))]


def cached_entries(output):
    with ZipFile(BytesIO(output)) as package:
        root = parse(package.read("word/document.xml"))
    return [(title, page) for title, page, _ in cached_toc(root)]


def test_labelled_details_section_and_redundant_breaks_are_removed():
    source = standard_source()
    output = format_doc(source)
    assert body_rows(output) == CONTENT
    assert cover_text(output) == [
        "Example Awards", "Certificate in Laboratory Practice", "Unit 4: Laboratory Procedures",
    ]
    assert cached_entries(output) == [(CONTENT[0][0], 2), (CONTENT[1][0], 2)]
    formatted = Document(BytesIO(output))
    assert len(formatted.sections) == 2
    page_numbers = formatted.sections[1]._sectPr.find(qn("w:pgNumType"))
    assert page_numbers.get(qn("w:start")) == "1"
    with ZipFile(BytesIO(output)) as package:
        root = parse(package.read("word/document.xml"))
    paragraphs = root.find(qn("w:body")).findall(qn("w:p"))
    cover_end = next(index for index, paragraph in enumerate(paragraphs)
                     if paragraph.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None)
    assert sum(n.get(qn("w:type")) == "page"
               for paragraph in paragraphs[cover_end + 1:] for n in paragraph.iter(qn("w:br"))) == 1

    checked = run_quality(output, source).report
    assert checked["unmatched_source_paragraphs"] == 0
    assert checked["headings"]["toc_structure_issues"] == 0
    assert checked["details_page"]["status"] == "removed"
    assert checked["details_page"]["fields"]["unit_reference"] == "D/123/4567"
    report = report_text({"Chapter.docx": checked})
    assert "Details page: Identified and removed" in report
    assert "Qualification reference: 603/4567/8" in report


@pytest.mark.parametrize("blank_count", [0, 14])
def test_implicit_details_page_with_centre_aligned_source_metadata(blank_count):
    doc = Document()
    for line in (
        "NCFE CACHE Level 4 Award in Early Years (603/4888/4)",
        "Unit 1",
        "Leading Effective Practice (A/617/7188)",
        "Chapter 2",
        "Be Able to Support Professional Development",
    ):
        paragraph = doc.add_paragraph(line)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for _ in range(blank_count):
            doc.add_paragraph()
    add_chapter(doc)
    source = serialise(doc)
    output = format_doc(source, course="Manual course title")
    assert body_rows(output) == CONTENT
    assert cover_text(output) == ["NCFE CACHE", "Manual course title", "Unit 1: Leading Effective Practice"]
    report = run_quality(output, source).report
    assert report["details_page"]["status"] == "removed"
    assert report["details_page"]["fields"]["unit_name"] == "Leading Effective Practice"
    assert report["details_page"]["fields"]["qualification_reference"] == "603/4888/4"
    assert report["unmatched_source_paragraphs"] == 0


def test_split_qualification_unit_chapter_details_page_is_removed_entirely():
    lines = SPLIT_DETAILS_LINES
    source_doc = Document()
    for line in lines:
        source_doc.add_paragraph(line)
    add_chapter(source_doc)
    source = serialise(source_doc)

    output = format_doc(source)
    formatted = Document(BytesIO(output))
    assert cover_text(output)[-1] == "Unit 04: Understand the impact of children and young people’s mental health concerns"
    assert not any(paragraph.text in lines for paragraph in formatted.paragraphs)
    assert body_rows(output) == CONTENT

    checked = run_quality(output, source).report
    assert checked["details_page"]["status"] == "removed"
    assert checked["details_page"]["kind"] == "qualification_unit_chapter"
    assert checked["details_page"]["removed_elements"] >= len(lines)
    assert checked["unmatched_source_paragraphs"] == 0
    assert "Details page: Identified and removed" in report_text({"Chapter.docx": checked})


def test_split_details_page_is_removed_from_previously_slc_formatted_document():
    previous = Document(BytesIO(format_doc(standard_source())))
    first_heading = next(p for p in previous.paragraphs if p.text == CONTENT[0][0])
    for line in SPLIT_DETAILS_LINES:
        first_heading.insert_paragraph_before(line)
    source = serialise(previous)

    output = format_doc(source)
    formatted = Document(BytesIO(output))
    assert not any(paragraph.text in SPLIT_DETAILS_LINES for paragraph in formatted.paragraphs)
    assert body_rows(output) == CONTENT
    checked = run_quality(output, source).report
    assert checked["details_page"]["status"] == "removed"
    assert checked["details_page"]["kind"] == "slc_cover_and_qualification_unit_chapter"


@pytest.mark.parametrize("chapter_bookmark", ["_Toc123", "PersonalBookmark"])
def test_numbered_details_with_pipe_unit_reference_and_bookmarked_heading(chapter_bookmark):
    doc = Document()
    details = [
        ("NCFE Level 2 Certificate in Principles of Business Administration", "Normal"),
        ("Qualification number 601/7071/2", "Normal"),
        ("Unit 18  |  K/507/5911", "Normal"),
        ("Principles of Equality and Diversity in the Workplace", "Title"),
        ("Chapter 1", "Heading 1"),
        ("The Implications of Equality Legislation", "Heading 2"),
    ]
    for text, style in details:
        paragraph = doc.add_paragraph(text, style)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if text == "Chapter 1":
            start = OxmlElement("w:bookmarkStart")
            start.set(qn("w:id"), "1")
            start.set(qn("w:name"), chapter_bookmark)
            end = OxmlElement("w:bookmarkEnd")
            end.set(qn("w:id"), "1")
            paragraph._p.insert(1, start)
            paragraph._p.append(end)
    doc.add_page_break()
    add_chapter(doc)
    first_entry = next(p for p in doc.paragraphs if p.text == "1.1 Safe handling\t2")
    toc_entry = first_entry.insert_paragraph_before("Chapter 1\t1", style="TOC 2")
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), "_Toc123")
    for run in list(toc_entry.runs):
        link.append(run._r)
    toc_entry._p.append(link)

    source = serialise(doc)
    output = format_doc(source)
    report = run_quality(output, source).report
    if chapter_bookmark == "PersonalBookmark":
        assert [text for text, _ in body_rows(output)[:len(details)]] == [
            " ".join(text.split()) for text, _ in details
        ]
        assert report["details_page"]["status"] == "uncertain"
    else:
        assert body_rows(output) == CONTENT
        assert report["details_page"]["status"] == "removed"
        assert report["details_page"]["fields"]["unit_reference"] == "K/507/5911"
        assert report["details_page"]["fields"]["chapter_title"] == details[-1][0]
    assert report["unmatched_source_paragraphs"] == 0


def test_labelled_details_table_is_removed_but_a_teaching_table_is_retained():
    doc = Document()
    fields = (
        ("Qualification name", "Diploma in Practical Science"), ("Unit number", "4"),
        ("Chapter title", "Instruments and Materials"), ("Chapter number", "1"),
    )
    table = doc.add_table(rows=0, cols=2)
    for label, value in fields:
        first, second = table.add_row().cells
        first.text, second.text = label, value
    add_chapter(doc)
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Use clean instruments."
    source = serialise(doc)
    output = format_doc(source)
    table, = Document(BytesIO(output)).tables
    assert table.cell(0, 0).text == "Use clean instruments."
    qa = run_quality(output, source).report
    assert qa["unmatched_source_paragraphs"] == 0
    assert qa["details_page"]["status"] == "removed"


def test_without_details_preserves_academic_opening_even_with_page_break():
    doc = Document()
    doc.add_paragraph("Observe how the test kit reacts")
    doc.add_paragraph("Learning outcomes", "Heading 1")
    doc.add_paragraph("Record every observation with the date and time.")
    doc.add_page_break()
    add_chapter(doc)
    source = serialise(doc)
    output = format_doc(source)
    assert body_rows(output)[:3] == [
        ("Observe how the test kit reacts", ""),
        ("Learning outcomes", "Normal"),
        ("Record every observation with the date and time.", ""),
    ]
    qa = run_quality(output, source).report
    assert qa["details_page"]["status"] == "not_detected"
    assert qa["unmatched_source_paragraphs"] == 0


def test_incomplete_details_are_retained_and_flagged():
    doc = Document()
    doc.add_paragraph("Qualification name: Diploma in Laboratory Practice")
    doc.add_paragraph("Unit number: 4")
    doc.add_page_break()
    add_chapter(doc)
    source = serialise(doc)
    output = format_doc(source)
    assert body_rows(output)[0][0] == "Qualification name: Diploma in Laboratory Practice"
    qa = run_quality(output, source).report
    assert qa["details_page"]["status"] == "uncertain"
    assert any(f["code"] == "details_page_uncertain" for f in qa["findings"])
    assert qa["unmatched_source_paragraphs"] == 0


def test_existing_slc_cover_is_replaced_once():
    original = format_doc(standard_source(), chapter="Old SLC cover title")
    revised = format_doc(original, chapter="New SLC cover title")
    assert body_rows(revised) == CONTENT
    assert cover_text(revised)[-1] == "New SLC cover title"
    assert len(Document(BytesIO(revised)).sections) == 2
    qa = run_quality(revised, original).report
    assert qa["details_page"]["status"] == "removed"
    assert qa["details_page"]["kind"] == "slc_cover"
    assert qa["details_page"]["fields"]["chapter_title"] == "Old SLC cover title"
    assert qa["unmatched_source_paragraphs"] == 0


def test_manual_unit_details_appear_on_both_cover_layers_and_survive_reformatting():
    output = format_doc(standard_source(), unit_number="Unit 07:", unit_name="  Manual unit name  ")
    expected = "Unit 07: Manual unit name"
    assert cover_text(output)[-1] == expected
    with ZipFile(BytesIO(output)) as package:
        root = parse(package.read("word/document.xml"))
    textboxes = list(root.iter(qn("w:txbxContent")))
    assert len(textboxes) == 2
    assert all(expected in "".join(box.itertext()) for box in textboxes)
    assert cover_text(format_doc(output))[-1] == expected


def test_existing_slc_cover_and_leftover_metadata_are_both_removed():
    previous = Document(BytesIO(format_doc(standard_source(), chapter="Old SLC title")))
    first_heading = next(p for p in previous.paragraphs if p.text == CONTENT[0][0])
    for line in ("Unit 4", "Laboratory Procedures (D/123/4567)", "Chapter 1"):
        first_heading.insert_paragraph_before(line)
    source = serialise(previous)
    output = format_doc(source)
    assert body_rows(output) == CONTENT
    qa = run_quality(output, source).report
    assert qa["details_page"]["status"] == "removed"
    assert qa["details_page"]["kind"] == "slc_cover_and_academic_details"
    assert qa["unmatched_source_paragraphs"] == 0


def test_unlabelled_teaching_line_after_metadata_is_preserved():
    doc = Document()
    for line in (
        "Qualification name: Diploma in Laboratory Practice", "Unit number: 4", "Chapter number: 2",
    ):
        doc.add_paragraph(line)
    outcome = doc.add_paragraph("Be able to verify the calibration")
    outcome.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("Learning outcomes", "Heading 1")
    doc.add_paragraph("Four measurements must be recorded.")
    source = serialise(doc)
    output = format_doc(source)
    assert ("Be able to verify the calibration", "") in body_rows(output)
    assert "chapter_title" not in run_quality(output, source).report["details_page"]["fields"]


def test_labelled_details_without_a_break_or_original_toc():
    doc = Document()
    add_labelled_details(doc)
    doc.add_paragraph("1.1 Safe handling", "Heading 1")
    doc.add_paragraph("Academic content after the metadata.")
    output = format_doc(serialise(doc))
    assert body_rows(output) == [
        ("1.1 Safe handling", "Heading1"), ("Academic content after the metadata.", ""),
    ]


def test_unit_cover_before_toc_is_removed_and_suggested_resources_start_new_page():
    doc = Document()
    doc.add_paragraph("NCFE Level 3 Award in Supporting Teaching and Learning (RQF)")
    doc.add_paragraph("Unit 2")
    doc.add_paragraph("Support health and safety in a learning environment")
    doc.add_paragraph("A/616/5879")
    doc.add_paragraph()
    doc.add_paragraph("Table of Contents")
    doc.add_paragraph("Unit 2 – Support health and safety in a learning environment\t3")
    doc.add_page_break()
    doc.add_paragraph("Unit 2 – Support health and safety in a learning environment", "Heading 1")
    doc.add_paragraph("Keep this original teaching content unchanged.")
    doc.add_paragraph("Suggested Resources for Further Reference")
    doc.add_paragraph("Keep this original resource entry unchanged.")

    source = serialise(doc)
    output = format_doc(source)
    assert body_rows(output) == [
        ("Unit 2 – Support health and safety in a learning environment", "Heading1"),
        ("Keep this original teaching content unchanged.", ""),
        ("Suggested Resources for Further Reference", "Heading1"),
        ("Keep this original resource entry unchanged.", ""),
    ]
    assert [title for title, _ in cached_entries(output)] == [
        "Unit 2 – Support health and safety in a learning environment",
        "Suggested Resources for Further Reference",
    ]
    formatted = Document(BytesIO(output))
    reference = next(p for p in formatted.paragraphs
                     if p.text == "Suggested Resources for Further Reference")
    assert reference._p.find(qn("w:pPr") + "/" + qn("w:pageBreakBefore")) is not None
    assert run_quality(output, source).report["details_page"]["status"] == "removed"


def test_unit_cover_is_removed_when_first_toc_title_is_stale_but_body_heading_matches():
    doc = Document()
    for line in (
        "NCFE Level 3 Award in Supporting Teaching and Learning (RQF)",
        "Unit 3",
        "Understand how to safeguard children and young people",
        "M/616/5880",
    ):
        doc.add_paragraph(line)
    doc.add_paragraph("Table of Contents")
    doc.add_paragraph("Unit 3 – Understand another topic\t3")
    doc.add_page_break()
    doc.add_page_break()
    doc.add_paragraph("Unit 3 – Understand how to safeguard children and young people", "Heading 1")
    doc.add_paragraph("3.3 Understand the learning environment", "Heading 1")
    doc.add_paragraph("Original teaching text must remain unchanged.")
    source = serialise(doc)

    output = format_doc(source)
    assert body_rows(output) == [
        ("3.3 Understand the learning environment", "Heading1"),
        ("Original teaching text must remain unchanged.", ""),
    ]
    assert run_quality(output, source).report["details_page"]["status"] == "removed"
    formatted = Document(BytesIO(output))
    first_body = next(i for i, p in enumerate(formatted.paragraphs)
                      if p.text.startswith("3.3 Understand the learning environment"))
    page_breaks_before_body = sum(
        len(p._p.xpath(".//w:br[@w:type='page']")) for p in formatted.paragraphs[:first_body]
    )
    assert page_breaks_before_body <= 2  # cover break and generated TOC break only


@pytest.mark.parametrize("unit_name", ["Shared laboratory unit", ""])
def test_batch_reports_front_matter_per_chapter_and_preserves_skipped_documents(unit_name):
    source = BytesIO()
    with ZipFile(source, "w") as archive:
        for number in (1, 2):
            doc = Document()
            add_labelled_details(doc, chapter=number, unit_number=number + 3)
            doc.add_page_break()
            add_chapter(doc)
            archive.writestr(f"Chapter {number}.docx", serialise(doc))
        archive.writestr("Assignment Brief.docx", b"original")
    source_bytes = source.getvalue()
    batch = format_zip_batch(source_bytes, zip_filename="Course.zip", unit_name=unit_name, auto_download_links=False)
    output, qa, report, _, _ = quality_workflow(
        batch.payload, batch.output_filename, batch.details, source_bytes
    )
    assert qa["skipped"] == 1
    for number, entry in enumerate(chapter_members(output), 1):
        document = chapter_bytes(output, entry)
        assert body_rows(document) == CONTENT
        assert cover_text(document)[-1] == f"Unit {number + 3}: {unit_name or 'Laboratory Procedures'}"
        summary = qa["chapters"][Path(entry).name]
        assert summary["details_page"]["status"] == "removed"
        assert summary["details_page"]["fields"]["chapter_number"] == str(number)
    assert report.count("Details page: Identified and removed") == 2
    with ZipFile(BytesIO(output)) as archive:
        assert archive.read("skipped/Assignment Brief.docx") == b"original"


@pytest.mark.skipif(not _is_exact_font_match("Garamond", _font_match("Garamond")),
                    reason="Exact Garamond and LibreOffice are needed for rendered checks")
def test_pdf_has_only_cover_toc_and_teaching_page_with_correct_page_numbers():
    source = standard_source()
    output = format_doc(source)
    result = run_quality(output, source, mode="agent")
    assert result.pdf
    assert result.report["details_page"]["status"] == "removed"
    assert result.report["toc_numbers_verified"] == result.report["toc_entries"] == 2
    with fitz.open(stream=result.pdf, filetype="pdf") as pdf:
        assert len(pdf) == 3
        cover, toc, teaching = [" ".join(page.get_text().split()) for page in pdf]
        assert "Unit 4: Laboratory Procedures" in cover
        assert "Table of Contents" in toc
        assert "Keep the original academic wording" in teaching
        assert "1 | Page" in toc
        assert "2 | Page" in teaching
        assert "603/4567/8" not in cover + toc + teaching
        assert "Unit reference number" not in cover + toc + teaching

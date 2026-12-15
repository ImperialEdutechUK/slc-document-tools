import unittest
import xml.etree.ElementTree as ET

from app.formatter.document_structure import (
    WNS,
    apply_clean_pagination,
    collapse_excess_blank_paragraphs,
    fit_tables_to_page,
    force_headings_to_new_pages,
    make_page_break_paragraph,
    make_toc_elements,
    wt,
)


def make_paragraph(text, style=None):
    p = ET.Element(wt("p"))
    if style:
        p_pr = ET.SubElement(p, wt("pPr"))
        ET.SubElement(p_pr, wt("pStyle")).set(wt("val"), style)
    run = ET.SubElement(p, wt("r"))
    ET.SubElement(run, wt("t")).text = text
    return p


class DocumentStructureTests(unittest.TestCase):
    def test_toc_elements_include_heading_field_and_page_break(self):
        elements = make_toc_elements()
        self.assertEqual(len(elements), 3)

        heading_style = elements[0].find(
            f"./{{{WNS}}}pPr/{{{WNS}}}pStyle"
        )
        self.assertIsNotNone(heading_style)
        self.assertEqual(heading_style.get(wt("val")), "TOCHeading")

        instruction = elements[1].find(".//" + wt("instrText"))
        self.assertIsNotNone(instruction)
        self.assertIn('TOC \\o "1-3"', instruction.text)

        page_break = elements[2].find(".//" + wt("br"))
        self.assertIsNotNone(page_break)
        self.assertEqual(page_break.get(wt("type")), "page")

    def test_first_heading_uses_toc_break_and_later_subheading_starts_new_page(self):
        body = ET.Element(wt("body"))
        first = make_paragraph("1 First", "Heading1")
        second = make_paragraph("1.1 Second", "Heading2")
        body.extend([first, make_paragraph("Body text"), second])

        governed = force_headings_to_new_pages(body)

        self.assertEqual(governed, 2)
        self.assertIsNone(first.find("./" + wt("pPr") + "/" + wt("pageBreakBefore")))
        page_break = second.find(
            "./" + wt("pPr") + "/" + wt("pageBreakBefore")
        )
        self.assertIsNotNone(page_break)

    def test_heading_after_introductory_text_gets_page_break(self):
        body = ET.Element(wt("body"))
        heading = make_paragraph("1 First", "Heading1")
        body.extend([make_paragraph("Introductory text"), heading])

        governed = force_headings_to_new_pages(body)

        self.assertEqual(governed, 1)
        self.assertIsNotNone(
            heading.find("./" + wt("pPr") + "/" + wt("pageBreakBefore"))
        )

    def test_heading_three_after_body_text_starts_new_page(self):
        body = ET.Element(wt("body"))
        heading = make_paragraph("1.1.1 Detail", "Heading3")
        body.extend([make_paragraph("Teaching text"), heading])
        self.assertEqual(force_headings_to_new_pages(body), 1)
        self.assertIsNotNone(heading.find("./" + wt("pPr") + "/" + wt("pageBreakBefore")))

    def test_clean_pagination_keeps_body_paragraph_together_and_heading_with_next(self):
        body = ET.Element(wt("body"))
        heading = make_paragraph("Heading", "Heading1")
        body_text = make_paragraph("A body paragraph that should stay together.")
        body.extend([heading, body_text])

        changed = apply_clean_pagination(body)

        self.assertEqual(changed, 2)
        self.assertIsNotNone(heading.find("./" + wt("pPr") + "/" + wt("keepNext")))
        self.assertIsNotNone(heading.find("./" + wt("pPr") + "/" + wt("keepLines")))
        self.assertIsNotNone(body_text.find("./" + wt("pPr") + "/" + wt("keepLines")))
        self.assertIsNotNone(body_text.find("./" + wt("pPr") + "/" + wt("widowControl")))

    def test_short_bold_normal_subheading_stays_with_next_paragraph(self):
        body = ET.Element(wt("body"))
        heading = make_paragraph("The Role of Staff in Maintaining Safety", "Normal")
        run = heading.find(wt("r"))
        run.insert(0, ET.Element(wt("rPr")))
        ET.SubElement(run.find(wt("rPr")), wt("b"))
        content = make_paragraph("All staff working with children contribute to safeguarding.")
        body.extend([heading, content])

        apply_clean_pagination(body)

        self.assertIsNotNone(heading.find("./" + wt("pPr") + "/" + wt("keepNext")))
        self.assertIsNone(content.find("./" + wt("pPr") + "/" + wt("keepNext")))
        self.assertEqual("".join(t.text or "" for t in heading.iter(wt("t"))),
                         "The Role of Staff in Maintaining Safety")

    def test_clean_pagination_prevents_table_rows_splitting_between_pages(self):
        body = ET.Element(wt("body"))
        table = ET.SubElement(body, wt("tbl"))
        row = ET.SubElement(table, wt("tr"))
        cell = ET.SubElement(row, wt("tc"))
        cell.append(make_paragraph("A long table-cell paragraph."))

        changed = apply_clean_pagination(body)

        # Row protection is structural pagination metadata, not a paragraph
        # change, so the existing paragraph-change count remains stable.
        self.assertEqual(changed, 1)
        self.assertIsNotNone(row.find("./" + wt("trPr") + "/" + wt("cantSplit")))

    def test_text_box_heading_is_ignored(self):
        body = ET.Element(wt("body"))
        host = ET.SubElement(body, wt("p"))
        text_box = ET.SubElement(host, wt("txbxContent"))
        heading = make_paragraph("Text box heading", "Heading1")
        text_box.append(heading)

        governed = force_headings_to_new_pages(body)

        self.assertEqual(governed, 0)
        self.assertIsNone(
            heading.find("./" + wt("pPr") + "/" + wt("pageBreakBefore"))
        )

    def test_empty_heading_and_image_marker_do_not_strand_a_section_heading(self):
        body = ET.Element(wt("body"))
        empty_heading = make_paragraph("", "Heading1")
        manual_break = make_page_break_paragraph()
        section = make_paragraph("1 Understanding equality", "Heading1")
        marker = make_paragraph("Image 1")
        subsection = make_paragraph("Equal opportunity", "Heading2")
        teaching = make_paragraph("Equal opportunity requires fair treatment.")
        next_subsection = make_paragraph("Equal treatment", "Heading2")
        body.extend([empty_heading, manual_break, section, marker, subsection, teaching, next_subsection])

        self.assertEqual(collapse_excess_blank_paragraphs(body), 1)
        self.assertEqual(force_headings_to_new_pages(body), 3)
        self.assertEqual(list(body), [section, marker, subsection, teaching, next_subsection])
        page_before = wt("pPr") + "/" + wt("pageBreakBefore")
        self.assertIsNone(subsection.find(page_before))
        self.assertIsNotNone(next_subsection.find(page_before))

    def test_removes_existing_forced_break_from_subheading(self):
        body = ET.Element(wt("body"))
        body.append(make_paragraph("Body text"))
        subheading = make_paragraph("1.1 Flowing subsection", "Heading2")
        ET.SubElement(subheading.find(wt("pPr")), wt("pageBreakBefore")).set(wt("val"), "1")
        body.append(subheading)
        self.assertEqual(force_headings_to_new_pages(body), 1)
        self.assertIsNotNone(subheading.find("./" + wt("pPr") + "/" + wt("pageBreakBefore")))

    def test_removes_standalone_manual_break_before_subheading(self):
        body = ET.Element(wt("body"))
        previous = make_paragraph("Some teaching content.")
        manual = make_page_break_paragraph()
        subheading = make_paragraph("1.1 Flowing subsection", "Heading2")
        body.extend([previous, manual, subheading])
        self.assertEqual(force_headings_to_new_pages(body), 1)
        self.assertEqual(list(body), [previous, subheading])
        self.assertIsNotNone(subheading.find("./" + wt("pPr") + "/" + wt("pageBreakBefore")))

    def test_does_not_stack_manual_break_with_main_heading_page_start(self):
        body = ET.Element(wt("body"))
        previous = make_paragraph("Previous section content.")
        manual = make_page_break_paragraph()
        main = make_paragraph("2 Main section", "Heading1")
        body.extend([previous, manual, main])
        self.assertEqual(force_headings_to_new_pages(body), 1)
        self.assertEqual(list(body), [previous, main])
        self.assertIsNotNone(main.find("./" + wt("pPr") + "/" + wt("pageBreakBefore")))

    def test_overwide_table_fits_margins_without_changing_header_or_text(self):
        body = ET.Element(wt("body"))
        table = ET.SubElement(body, wt("tbl"))
        properties = ET.SubElement(table, wt("tblPr"))
        ET.SubElement(properties, wt("tblW"), {wt("w"): "12000", wt("type"): "dxa"})
        grid = ET.SubElement(table, wt("tblGrid"))
        for _ in range(3):
            ET.SubElement(grid, wt("gridCol"), {wt("w"): "4000"})
        row = ET.SubElement(table, wt("tr"))
        ET.SubElement(ET.SubElement(row, wt("trPr")), wt("tblHeader"))
        cell = ET.SubElement(row, wt("tc"))
        ET.SubElement(ET.SubElement(cell, wt("tcPr")), wt("tcW"),
                      {wt("w"): "4000", wt("type"): "dxa"})
        cell.append(make_paragraph("Original table content"))

        self.assertEqual(fit_tables_to_page(body), 1)
        self.assertEqual(int(properties.find(wt("tblW")).get(wt("w"))), 9026)
        self.assertLessEqual(sum(int(col.get(wt("w"))) for col in grid), 9026)
        self.assertIsNotNone(row.find("./" + wt("trPr") + "/" + wt("tblHeader")))
        self.assertEqual("".join(t.text for t in cell.iter(wt("t"))), "Original table content")

    def test_justified_body_table_cell_is_left_aligned_without_changing_header(self):
        body = ET.Element(wt("body"))
        table = ET.SubElement(body, wt("tbl"))
        ET.SubElement(table, wt("tblPr"))
        header = ET.SubElement(table, wt("tr"))
        ET.SubElement(ET.SubElement(header, wt("trPr")), wt("tblHeader"))
        header_cell = ET.SubElement(header, wt("tc"))
        header_p = make_paragraph("Header")
        ET.SubElement(header_p.find(wt("pPr")) if header_p.find(wt("pPr")) is not None
                      else ET.SubElement(header_p, wt("pPr")), wt("jc"), {wt("val"): "center"})
        header_cell.append(header_p)
        row = ET.SubElement(table, wt("tr"))
        cell = ET.SubElement(row, wt("tc"))
        paragraph = make_paragraph("Teaching text")
        ET.SubElement(ET.SubElement(paragraph, wt("pPr")), wt("jc"), {wt("val"): "both"})
        cell.append(paragraph)
        assert fit_tables_to_page(body) == 1
        assert paragraph.find("./" + wt("pPr") + "/" + wt("jc")).get(wt("val")) == "left"
        assert header_p.find("./" + wt("pPr") + "/" + wt("jc")).get(wt("val")) == "center"


if __name__ == "__main__":
    unittest.main()

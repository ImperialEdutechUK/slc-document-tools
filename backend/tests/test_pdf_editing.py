import unittest
from io import BytesIO

import pymupdf as fitz
from PIL import Image
from pypdf import PdfReader, PdfWriter

from app.formatter.pdf_editing import (
    PdfEditingError,
    get_pdf_page_count,
    remove_blank_second_page,
    remove_pdf_pages,
    replace_pdf_cover,
    replace_pdf_cover_and_text,
    replace_pdf_cover_with_three_lines,
    replace_pdf_text,
)


def make_pdf(page_count=4):
    writer = PdfWriter()
    for index in range(page_count):
        writer.add_blank_page(width=300 + index, height=400 + index)
    writer.add_metadata({"/Title": "Test PDF"})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_text_pdf(text="Old Course Name"):
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), text, fontsize=18)
    payload = document.tobytes()
    document.close()
    return payload


class PdfEditingTests(unittest.TestCase):
    def test_page_count(self):
        self.assertEqual(get_pdf_page_count(make_pdf(5)), 5)

    def test_removes_selected_one_based_pages(self):
        result = remove_pdf_pages(make_pdf(4), [2, 4])
        reader = PdfReader(BytesIO(result))
        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(float(reader.pages[0].mediabox.width), 300)
        self.assertEqual(float(reader.pages[1].mediabox.width), 302)

    def test_duplicate_selections_are_safe(self):
        result = remove_pdf_pages(make_pdf(3), [2, 2])
        self.assertEqual(len(PdfReader(BytesIO(result)).pages), 2)

    def test_requires_selection(self):
        with self.assertRaises(PdfEditingError):
            remove_pdf_pages(make_pdf(2), [])

    def test_rejects_out_of_range_page(self):
        with self.assertRaises(PdfEditingError):
            remove_pdf_pages(make_pdf(2), [3])

    def test_rejects_deleting_every_page(self):
        with self.assertRaises(PdfEditingError):
            remove_pdf_pages(make_pdf(2), [1, 2])

    def test_rejects_empty_file(self):
        with self.assertRaises(PdfEditingError):
            get_pdf_page_count(b"")

    def test_removes_blank_second_page_only(self):
        result, removed = remove_blank_second_page(make_pdf(3))
        reader = PdfReader(BytesIO(result))
        self.assertTrue(removed)
        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(float(reader.pages[0].mediabox.width), 300)
        self.assertEqual(float(reader.pages[1].mediabox.width), 302)

    def test_replaces_first_page_cover_and_keeps_remaining_pages(self):
        source = make_pdf(3)
        cover = make_pdf(1)
        result = replace_pdf_cover(source, cover, "cover.pdf")
        reader = PdfReader(BytesIO(result))

        self.assertEqual(len(reader.pages), 3)
        self.assertEqual(float(reader.pages[0].mediabox.width), 300)
        self.assertEqual(float(reader.pages[0].mediabox.height), 400)
        self.assertEqual(float(reader.pages[1].mediabox.width), 301)
        self.assertEqual(float(reader.pages[2].mediabox.width), 302)

    def test_replaces_cover_from_png(self):
        image_buffer = BytesIO()
        Image.new("RGB", (200, 300), (20, 120, 130)).save(image_buffer, format="PNG")

        result = replace_pdf_cover(make_pdf(2), image_buffer.getvalue(), "cover.png")
        reader = PdfReader(BytesIO(result))

        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(float(reader.pages[0].mediabox.width), 300)
        self.assertEqual(float(reader.pages[0].mediabox.height), 400)

    def test_replaces_cover_with_three_equal_size_text_lines(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1200, 1600), (30, 90, 120)).save(image_buffer, format="PNG")

        result, details = replace_pdf_cover_with_three_lines(
            make_pdf(3),
            image_buffer.getvalue(),
            "cover.png",
            "Qualifi",
            "Level 5 Diploma in Business Management",
            "Unit 3: Business Strategy",
        )

        document = fitz.open(stream=result, filetype="pdf")
        first_page_text = document[0].get_text()
        document.close()

        self.assertIn("Qualifi", first_page_text)
        self.assertIn("Level 5 Diploma in Business", first_page_text)
        self.assertIn("Management", first_page_text)
        self.assertIn("Unit 3: Business Strategy", first_page_text)
        self.assertEqual(details["pages"], 3)
        self.assertEqual(details["font_size"], 18.0)

    def test_three_line_cover_accepts_short_text_without_false_too_long_error(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1200, 1600), (30, 90, 120)).save(image_buffer, format="PNG")

        result, details = replace_pdf_cover_with_three_lines(
            make_pdf(2),
            image_buffer.getvalue(),
            "cover.png",
            "test",
            "test",
            "test",
        )

        document = fitz.open(stream=result, filetype="pdf")
        first_page_text = document[0].get_text()
        document.close()

        self.assertEqual(first_page_text.count("test"), 3)
        self.assertEqual(details["font_size"], 18.0)
        self.assertEqual(details["wrapped_line_counts"], [1, 1, 1])

    def test_three_line_cover_wraps_long_course_name_without_shrinking_font(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1200, 1600), (30, 90, 120)).save(image_buffer, format="PNG")
        long_course = "Level 5 Extended Diploma in Business Management and Strategic Leadership"

        result, details = replace_pdf_cover_with_three_lines(
            make_pdf(2),
            image_buffer.getvalue(),
            "cover.png",
            "Qualifi",
            long_course,
            "Unit 3: Business Strategy",
        )

        document = fitz.open(stream=result, filetype="pdf")
        first_page_text = document[0].get_text()
        document.close()

        self.assertIn("Level 5 Extended Diploma", first_page_text)
        self.assertIn("Strategic Leadership", first_page_text)
        self.assertEqual(details["font_size"], 18.0)
        self.assertGreater(details["wrapped_line_counts"][1], 1)

    def test_three_line_cover_text_is_placed_inside_lower_teal_band(self):
        image = Image.new("RGB", (1200, 1600), (220, 220, 220))
        # Match the SLC cover structure: photo/artwork above, solid teal band below.
        for y in range(1200, 1600):
            for x in range(1200):
                image.putpixel((x, y), (2, 153, 160))
        image_buffer = BytesIO()
        image.save(image_buffer, format="PNG")

        result, details = replace_pdf_cover_with_three_lines(
            make_pdf(2),
            image_buffer.getvalue(),
            "cover.png",
            "NCFE CACHE",
            "Level 5 Diploma",
            "Unit 8",
        )

        document = fitz.open(stream=result, filetype="pdf")
        spans = [
            span
            for block in document[0].get_text("dict")["blocks"]
            if "lines" in block
            for line in block["lines"]
            for span in line["spans"]
            if span["text"] in {"NCFE CACHE", "Level 5 Diploma", "Unit 8"}
        ]
        document.close()

        self.assertEqual(len(spans), 3)
        # Source test page is 400 pt high; the teal band starts at 75% = 300 pt.
        self.assertTrue(all(span["bbox"][1] >= 300 for span in spans))
        self.assertAlmostEqual(details["text_band_top_fraction"], 0.75, places=2)
        self.assertEqual(details["text_alignment"], "left")

    def test_three_line_cover_requires_all_text_fields(self):
        image_buffer = BytesIO()
        Image.new("RGB", (600, 800), (30, 90, 120)).save(image_buffer, format="PNG")

        with self.assertRaises(PdfEditingError):
            replace_pdf_cover_with_three_lines(
                make_pdf(2),
                image_buffer.getvalue(),
                "cover.png",
                "Qualifi",
                "",
                "Unit 1",
            )

    def test_replaces_exact_visible_text(self):
        result, report = replace_pdf_text(
            make_text_pdf(),
            [("Old Course Name", "New Course Name")],
        )
        text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(result)).pages)

        self.assertNotIn("Old Course Name", text)
        self.assertIn("New Course Name", text)
        self.assertEqual(report[0]["matches"], 1)

    def test_cover_replacement_keeps_original_sizes_and_uses_garamond(self):
        document = fitz.open()
        page = document.new_page(width=595, height=842)
        for y, size in ((400, 20), (500, 20), (600, 16)):
            page.insert_text((53, y), "test", fontsize=size, fontname="hebo")
        source = document.tobytes()
        document.close()

        result, report = replace_pdf_text(source, [("test", "level 0000")])
        updated = fitz.open(stream=result, filetype="pdf")
        try:
            spans = [span for block in updated[0].get_text("dict")["blocks"]
                     if "lines" in block for line in block["lines"]
                     for span in line["spans"] if span["text"] == "level 0000"]
            self.assertEqual([round(span["size"]) for span in spans], [20, 20, 16])
            self.assertTrue(all("Garamond" in span["font"] for span in spans))
        finally:
            updated.close()
        self.assertEqual(report[0]["matches"], 3)

    def test_cover_replacement_does_not_shrink_text_that_cannot_fit(self):
        with self.assertRaisesRegex(PdfEditingError, "too long at the original font size"):
            replace_pdf_text(make_text_pdf("test"), [("test", "A very long cover title " * 20)])

    def test_footer_course_name_replacement_preserves_body_and_outer_footer(self):
        document = fitz.open()
        for _ in range(2):
            page = document.new_page(width=595, height=842)
            page.insert_text((72, 120), "South London College Ltd", fontsize=12)
            page.insert_text((72, 795), "South London College Ltd", fontsize=8)
            page.insert_text((255, 795), "South London College Ltd", fontsize=8)
            page.insert_text((455, 795), "South London College Ltd", fontsize=8)
        source = document.tobytes()
        document.close()

        result, details = replace_pdf_cover_and_text(
            source, footer_replacement=("South London College Ltd", "New Centre Ltd")
        )
        updated = fitz.open(stream=result, filetype="pdf")
        try:
            for page in updated:
                assert page.search_for("South London College Ltd", clip=fitz.Rect(0, 0, 595, 300))
                assert page.search_for("South London College Ltd", clip=fitz.Rect(0, 700, 170, 842))
                assert page.search_for("South London College Ltd", clip=fitz.Rect(440, 700, 595, 842))
                assert not page.search_for("South London College Ltd", clip=fitz.Rect(200, 700, 395, 842))
                assert page.search_for("New Centre Ltd", clip=fitz.Rect(200, 700, 395, 842))
        finally:
            updated.close()
        self.assertEqual(details["footer_matches"], 2)
        self.assertEqual(details["text_matches"], 0)

    def test_footer_course_name_must_be_found_in_centre(self):
        with self.assertRaisesRegex(PdfEditingError, "footer course name was not found"):
            replace_pdf_cover_and_text(
                make_text_pdf(), footer_replacement=("Missing footer", "New Centre")
            )

    def test_short_footer_course_name_can_be_replaced_with_longer_name(self):
        document = fitz.open()
        page = document.new_page(width=595, height=842)
        page.insert_text((285, 795), "Test", fontsize=8)
        source = document.tobytes()
        document.close()

        result, details = replace_pdf_cover_and_text(
            source, footer_replacement=("Test", "Updated Training Course")
        )
        updated = fitz.open(stream=result, filetype="pdf")
        try:
            assert updated[0].search_for("Updated Training Course")
            assert not updated[0].search_for("Test")
        finally:
            updated.close()
        self.assertEqual(details["footer_matches"], 1)

    def test_cover_and_footer_can_replace_the_same_old_text_independently(self):
        document = fitz.open()
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 120), "test", fontsize=18)
        page.insert_text((285, 795), "test", fontsize=8)
        source = document.tobytes()
        document.close()

        result, details = replace_pdf_cover_and_text(
            source,
            replacements=[("test", "cover")],
            footer_replacement=("test", "level 9"),
        )
        updated = fitz.open(stream=result, filetype="pdf")
        try:
            assert updated[0].search_for("cover", clip=fitz.Rect(0, 0, 595, 300))
            assert updated[0].search_for("level 9", clip=fitz.Rect(200, 700, 395, 842))
            assert not updated[0].search_for("test")
        finally:
            updated.close()
        self.assertEqual(details["text_matches"], 1)
        self.assertEqual(details["footer_matches"], 1)

    def test_combined_cover_and_text_requires_an_action(self):
        with self.assertRaises(PdfEditingError):
            replace_pdf_cover_and_text(make_text_pdf())


if __name__ == "__main__":
    unittest.main()

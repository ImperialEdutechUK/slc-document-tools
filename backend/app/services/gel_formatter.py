"""Apply the Global Edulink reference typography without rewriting document content."""

from io import BytesIO
import re

from docx import Document
from docx.text.paragraph import Paragraph
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from PIL import Image, ImageDraw, ImageOps

from ..formatter.cover_layout import detect_teal_band_top_fraction


class GelFormatterError(ValueError):
    pass


_SLC_NAME = re.compile(r"south\s*london\s*college", re.IGNORECASE)
_GEL_NAME = "Global Edulink"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_ACCENT = "1F4E79"


def _set_text(node, value):
    node.text = value
    if value.startswith(" ") or value.endswith(" "):
        node.set(_XML_SPACE, "preserve")


def _set_font(style, size=None, color=None, bold=None):
    style.font.name = "Garamond"
    if size is not None:
        style.font.size = Pt(size)
    if color is not None:
        style.font.color.rgb = RGBColor(*color)
    if bold is not None:
        style.font.bold = bold
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is not None:
        for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{attr}"), "Garamond")


def _replace_footer_name(footer_element):
    """Replace text across adjacent Word runs, retaining all other footer XML."""
    count = 0
    for paragraph in footer_element.iter(qn("w:p")):
        nodes = list(paragraph.iter(qn("w:t")))
        if not nodes:
            continue
        full = "".join(node.text or "" for node in nodes)
        for match in reversed(list(_SLC_NAME.finditer(full))):
            start, end = match.span()
            offsets = []
            pos = 0
            for node in nodes:
                length = len(node.text or "")
                offsets.append((pos, pos + length))
                pos += length
            first = next(i for i, (_, stop) in enumerate(offsets) if stop > start)
            last = next(i for i, (_, stop) in enumerate(offsets) if stop >= end)
            a, _ = offsets[first]
            b, _ = offsets[last]
            prefix = (nodes[first].text or "")[:start - a]
            suffix = (nodes[last].text or "")[end - b:]
            _set_text(nodes[first], prefix + _GEL_NAME + (suffix if first == last else ""))
            for i in range(first + 1, last + 1):
                _set_text(nodes[i], suffix if i == last else "")
            count += 1
    return count


def _footer_text_runs(paragraph, value, *, size=16):
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    fonts.set(qn("w:ascii"), "Garamond")
    fonts.set(qn("w:hAnsi"), "Garamond")
    props.append(fonts)
    point_size = OxmlElement("w:sz")
    point_size.set(qn("w:val"), str(size))
    props.append(point_size)
    run.append(props)
    text = OxmlElement("w:t")
    _set_text(text, value)
    run.append(text)
    paragraph.append(run)


def _footer_page_field(paragraph):
    for kind in ("begin", None, "separate", "value", "end"):
        run = OxmlElement("w:r")
        if kind in ("begin", "separate", "end"):
            field = OxmlElement("w:fldChar")
            field.set(qn("w:fldCharType"), kind)
            run.append(field)
        elif kind is None:
            instruction = OxmlElement("w:instrText")
            _set_text(instruction, " PAGE ")
            run.append(instruction)
        else:
            text = OxmlElement("w:t")
            text.text = "1"
            run.append(text)
        paragraph.append(run)
    _footer_text_runs(paragraph, " | Page")


def _balance_floating_footer(footer_element, course_name):
    """Replace SLC's three floating boxes with stable, symmetric table cells."""
    anchors = footer_element.xpath(".//wp:anchor")
    if not anchors:
        return False
    labels = []
    page_anchor = None
    for anchor in anchors:
        value = "".join(node.text or "" for node in anchor.iter(qn("w:t"))).strip()
        if not value:
            continue
        labels.append(value)
        if "| Page" in value:
            page_anchor = anchor
    copyright_text = next((value for value in labels if value.startswith("©")), "")
    centre_text = course_name or next(
        (value for value in labels if value != copyright_text and "| Page" not in value), ""
    )
    if page_anchor is None or not copyright_text or not centre_text:
        return False
    position = page_anchor.find(qn("wp:positionH"))
    offset = position.find(qn("wp:posOffset")) if position is not None else None
    page_on_right = offset is not None and int(offset.text or "0") > 3_000_000

    for child in list(footer_element):
        footer_element.remove(child)
    table = OxmlElement("w:tbl")
    props = OxmlElement("w:tblPr")
    width = OxmlElement("w:tblW")
    width.set(qn("w:w"), "9024")
    width.set(qn("w:type"), "dxa")
    props.append(width)
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    props.append(layout)
    borders = OxmlElement("w:tblBorders")
    top = OxmlElement("w:top")
    for key, value in (("val", "single"), ("sz", "18"), ("color", _ACCENT)):
        top.set(qn(f"w:{key}"), value)
    borders.append(top)
    props.append(borders)
    table.append(props)
    grid = OxmlElement("w:tblGrid")
    widths = (2100, 4824, 2100)
    for cell_width in widths:
        col = OxmlElement("w:gridCol")
        col.set(qn("w:w"), str(cell_width))
        grid.append(col)
    table.append(grid)
    row = OxmlElement("w:tr")
    items = ("page", "course", "copyright") if not page_on_right else ("copyright", "course", "page")
    for item, cell_width, alignment in zip(items, widths, ("left", "center", "right")):
        cell = OxmlElement("w:tc")
        cell_props = OxmlElement("w:tcPr")
        cell_size = OxmlElement("w:tcW")
        cell_size.set(qn("w:w"), str(cell_width))
        cell_size.set(qn("w:type"), "dxa")
        cell_props.append(cell_size)
        valign = OxmlElement("w:vAlign")
        valign.set(qn("w:val"), "center")
        cell_props.append(valign)
        cell.append(cell_props)
        paragraph = OxmlElement("w:p")
        paragraph_props = OxmlElement("w:pPr")
        justify = OxmlElement("w:jc")
        justify.set(qn("w:val"), alignment)
        paragraph_props.append(justify)
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:before"), "120")
        spacing.set(qn("w:after"), "0")
        paragraph_props.append(spacing)
        paragraph.append(paragraph_props)
        if item == "page":
            _footer_page_field(paragraph)
        else:
            _footer_text_runs(paragraph, centre_text if item == "course" else copyright_text, size=13 if item == "course" else 16)
        cell.append(paragraph)
        row.append(cell)
    table.append(row)
    footer_element.append(table)
    trailing = OxmlElement("w:p")
    trailing_props = OxmlElement("w:pPr")
    trailing_spacing = OxmlElement("w:spacing")
    for key, value in (("before", "0"), ("after", "0"), ("line", "20"), ("lineRule", "exact")):
        trailing_spacing.set(qn(f"w:{key}"), value)
    trailing_props.append(trailing_spacing)
    trailing.append(trailing_props)
    footer_element.append(trailing)
    return True


def _recolor_teal_accents(element):
    """Retint SLC decorative shapes, including their VML fallbacks."""
    for node in element.iter():
        for key, value in list(node.attrib.items()):
            if value.upper() in ("1999A0", "#1999A0"):
                node.set(key, f"#{_ACCENT}" if value.startswith("#") else _ACCENT)


def _add_side_rule(paragraph):
    if paragraph._p.xpath(".//w:drawing") or paragraph._p.xpath(".//w:pict"):
        return
    ppr = paragraph._p.get_or_add_pPr()
    border = ppr.find(qn("w:pBdr"))
    if border is None:
        border = OxmlElement("w:pBdr")
        ppr.append(border)
    left = border.find(qn("w:left"))
    if left is None:
        left = OxmlElement("w:left")
        border.append(left)
    for key, value in (("val", "single"), ("sz", "24"), ("space", "4"), ("color", _ACCENT)):
        left.set(qn(f"w:{key}"), value)


def _cover_textbox_paragraph(document):
    """Find an editable cover text box before the first section break."""
    for paragraph in document.paragraphs[1:]:
        if paragraph._p.xpath(".//w:sectPr"):
            break
        if paragraph._p.xpath(".//w:txbxContent"):
            return paragraph
    return None


def _body_text_except_paragraph(document, excluded):
    return [node.text for child in document.element.body if child is not excluded
            for node in child.iter(qn("w:t"))]


def _set_cover_textbox_line(paragraph_element, value, size):
    """Retain textbox geometry, but replace its line and normalize its font."""
    runs = paragraph_element.findall(qn("w:r"))
    if not runs:
        runs = [OxmlElement("w:r")]
        paragraph_element.append(runs[0])
    texts = list(paragraph_element.iter(qn("w:t")))
    if not texts:
        text = OxmlElement("w:t")
        runs[0].append(text)
        texts = [text]
    _set_text(texts[0], value)
    for text in texts[1:]:
        _set_text(text, "")
    for run in runs:
        rpr = run.find(qn("w:rPr"))
        if rpr is None:
            rpr = OxmlElement("w:rPr")
            run.insert(0, rpr)
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.insert(0, fonts)
        for key in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{key}"), "Garamond")
        color = rpr.find(qn("w:color"))
        if color is None:
            color = OxmlElement("w:color")
            rpr.append(color)
        color.set(qn("w:val"), "FFFFFF")
        color.attrib.pop(qn("w:themeColor"), None)
        point_size = rpr.find(qn("w:sz"))
        if point_size is None:
            point_size = OxmlElement("w:sz")
            rpr.append(point_size)
        point_size.set(qn("w:val"), str(size * 2))
        if rpr.find(qn("w:b")) is None:
            rpr.append(OxmlElement("w:b"))


def _replace_cover_textbox(paragraph, course_name, unit_number, unit_title):
    boxes = paragraph._p.xpath(".//w:txbxContent")
    if not boxes or not any(node.text for box in boxes for node in box.iter(qn("w:t"))):
        raise GelFormatterError("No editable cover title was found before the lesson pages.")
    for box in boxes:
        lines = box.findall(qn("w:p"))
        while len(lines) < 2:
            line = OxmlElement("w:p")
            box.append(line)
            lines.append(line)
        _set_cover_textbox_line(lines[0], course_name, 20)
        _set_cover_textbox_line(lines[1], f"Unit {unit_number}: {unit_title}", 14)
        for line in lines[2:]:
            for node in line.iter(qn("w:t")):
                _set_text(node, "")


def _restyle_cover(document, course_name=None, unit_number=None, unit_title=None):
    """Replace the baked-in teal panel and position cover text on page one."""
    if not document.paragraphs:
        return False
    first = document.paragraphs[0]
    blips = first._p.xpath(".//a:blip")
    if not blips:
        return False
    image_id = blips[0].get(qn("r:embed"))
    if not image_id or image_id not in document.part.related_parts:
        return False
    image_part = document.part.related_parts[image_id]
    band = detect_teal_band_top_fraction(image_part.blob)
    if band is None:
        return False
    cover_section = document.sections[0]
    cover_section.left_margin = Inches(.75)
    cover_section.right_margin = Inches(.75)
    cover_section.bottom_margin = Inches(.25)

    with Image.open(BytesIO(image_part.blob)) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        width, height = image.size
        panel_top = round(height * max(.60, band - .06))
        gold_top = panel_top + round(height * .02)
        gold_height = max(5, round(height * .006))
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, panel_top, width, height), fill="#11161B")
        draw.rectangle((0, gold_top, width, gold_top + gold_height), fill="#F1AA16")
        draw.line((0, gold_top, width, gold_top), fill="#FFF2B2", width=max(1, gold_height // 4))
        draw.line((0, gold_top + gold_height, width, gold_top + gold_height), fill="#9A5B08", width=1)
        output = BytesIO()
        image.save(output, format="PNG" if image_part.content_type == "image/png" else "JPEG", quality=94)
        image_part._blob = output.getvalue()

    # SLC covers use many 20-point empty paragraphs to position their title.
    # Their accumulated height can send the title to page two. Keep the XML
    # paragraphs (and every word) but reduce those empty spacer lines.
    title = None
    for paragraph in document.paragraphs[1:]:
        if paragraph.text.strip():
            title = paragraph
            break
        if paragraph._p.xpath(".//w:txbxContent"):
            if course_name:
                _replace_cover_textbox(paragraph, course_name, unit_number, unit_title)
            return True
        if paragraph._p.xpath(".//w:sectPr") or paragraph._p.xpath(".//w:drawing"):
            if course_name:
                raise GelFormatterError("No editable cover title was found before the lesson pages.")
            return True
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = Pt(1)
        for run in paragraph.runs:
            run.font.size = Pt(1)
    if title is None and course_name:
        raise GelFormatterError("No editable cover title was found before the lesson pages.")
    if title is not None:
        title.paragraph_format.space_before = Pt(555)
        title.paragraph_format.space_after = Pt(0 if not course_name else 12)
        title.paragraph_format.line_spacing = 1.0
        title.paragraph_format.left_indent = Inches(0)
        title.paragraph_format.right_indent = Inches(0)
        title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        title.paragraph_format.keep_with_next = bool(course_name)
        if course_name:
            title.text = course_name
        for run in title.runs:
            run.font.color.rgb = RGBColor(255, 255, 255)
            run.font.name = "Garamond"
            if course_name:
                run.font.size = Pt(20)
                run.font.bold = True
        if course_name:
            unit_element = OxmlElement("w:p")
            title._p.addnext(unit_element)
            unit = Paragraph(unit_element, title._parent)
            unit.paragraph_format.left_indent = Inches(0)
            unit.paragraph_format.right_indent = Inches(0)
            unit.paragraph_format.space_before = Pt(0)
            unit.paragraph_format.space_after = Pt(0)
            unit.paragraph_format.line_spacing = 1.0
            unit.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            run = unit.add_run(f"Unit {unit_number}: {unit_title}")
            run.font.name = "Garamond"
            run.font.size = Pt(14)
            run.font.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)
    return True


def format_gel_document(payload: bytes, course_name: str = "", unit_number: str = "", unit_title: str = "") -> tuple[bytes, dict]:
    try:
        document = Document(BytesIO(payload))
    except Exception as exc:
        raise GelFormatterError("Upload a valid DOCX document.") from exc
    course_name, unit_number, unit_title = (value.strip() for value in (course_name, unit_number, unit_title))
    cover_text_requested = any((course_name, unit_number, unit_title))
    if cover_text_requested and not all((course_name, unit_number, unit_title)):
        raise GelFormatterError("Enter course name, unit number, and unit title together.")
    unit_number = re.sub(r"^Unit\s+", "", unit_number, flags=re.IGNORECASE).rstrip(":").strip()
    if cover_text_requested and not unit_number:
        raise GelFormatterError("Enter a unit number.")
    original_body_text = [node.text for node in document.element.body.iter(qn("w:t"))]
    original_paragraphs = [paragraph.text for paragraph in document.paragraphs]
    cover_box = _cover_textbox_paragraph(document) if cover_text_requested else None
    original_noncover_text = (_body_text_except_paragraph(document, cover_box._p)
                              if cover_box is not None else None)

    # These values are taken from the supplied formatted reference.
    for section in document.sections:
        section.page_width = Inches(8.27)
        section.page_height = Inches(11.69)
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1)
        section.right_margin = Inches(1)
    styles = document.styles
    normal = styles["Normal"]
    _set_font(normal, 12, (0, 0, 0))
    normal.paragraph_format.space_after = Pt(12)
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    for name, size, color in (
        ("Heading 1", 18, (0, 0, 0)),
        ("Heading 2", 16, (0, 0, 0)),
        ("Heading 3", 12, (0, 0, 0)),
        ("TOC Heading", 16, (0, 0, 0)),
    ):
        if name in styles:
            _set_font(styles[name], size, color, name != "TOC Heading")
            if name.startswith("Heading "):
                styles[name].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if "Heading 1" in styles:
        styles["Heading 1"].paragraph_format.space_after = Pt(0)
    if "Heading 2" in styles:
        styles["Heading 2"].paragraph_format.space_before = Pt(2)
        styles["Heading 2"].paragraph_format.space_after = Pt(18)

    # Preserve direct emphasis/sizing and all paragraph text. Only the family
    # is normalised, so the PDF converter can render the reference font.
    for style in styles:
        if style.type in (1, 2) and style.name not in ("Header", "Footer"):
            _set_font(style)
    for paragraph in document.paragraphs:
        if paragraph.style.name in ("Heading 1", "TOC Heading"):
            _add_side_rule(paragraph)
        for run in paragraph.runs:
            if run.font.name:
                run.font.name = "Garamond"
            if paragraph.style.name.startswith("Heading ") and run.text:
                run.font.color.rgb = RGBColor(0, 0, 0)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        if run.font.name:
                            run.font.name = "Garamond"

    cover_restyled = _restyle_cover(document, course_name, unit_number, unit_title)
    if cover_text_requested and not cover_restyled:
        raise GelFormatterError("This document does not have an editable SLC-style cover image for custom cover text.")
    _recolor_teal_accents(document.element.body)
    footer_parts = [rel.target_part for rel in document.part.rels.values() if rel.reltype == RT.FOOTER]
    for part in footer_parts:
        _recolor_teal_accents(part.element)
    replacements = sum(_replace_footer_name(part.element) for part in footer_parts)
    balanced_footers = sum(_balance_floating_footer(part.element, course_name) for part in footer_parts)

    output = BytesIO()
    document.save(output)
    result = output.getvalue()
    saved = Document(BytesIO(result))
    if cover_text_requested:
        if cover_box is not None:
            saved_cover_box = _cover_textbox_paragraph(saved)
            if (saved_cover_box is None or [p.text for p in saved.paragraphs] != original_paragraphs
                    or _body_text_except_paragraph(saved, saved_cover_box._p) != original_noncover_text):
                raise GelFormatterError("Formatting was stopped because lesson text changed.")
        else:
            original_title = next((i for i, value in enumerate(original_paragraphs[1:], 1) if value.strip()), None)
            if original_title is None or [p.text for p in saved.paragraphs[original_title + 2:]] != original_paragraphs[original_title + 1:]:
                raise GelFormatterError("Formatting was stopped because lesson text changed.")
    elif [node.text for node in saved.element.body.iter(qn("w:t"))] != original_body_text:
        raise GelFormatterError("Formatting was stopped because document body text changed.")
    return result, {"footer_replacements": replacements, "balanced_footers": balanced_footers, "style_reference": "Global Edulink", "content_preserved": True, "cover_restyled": cover_restyled, "cover_text_updated": cover_text_requested}

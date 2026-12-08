"""Identify redundant details pages at the start of an uploaded chapter."""

from dataclasses import dataclass, field
import re

from .heading_detection import paragraph_style, paragraph_text, property_value, title_parts
from .heading_styles import qn

REL_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
QUALIFICATION_REF = re.compile(r"\(\s*(\d{3}\s*/\s*\d{4}\s*/\s*\d)\s*\)\s*$")
UNIT_REF = re.compile(r"\(\s*([A-Z]\s*/\s*\d{3}\s*/\s*\d{4})\s*\)\s*$", re.I)
QUALIFICATION_NUMBER_LINE = re.compile(
    r"qualification\s+(?:reference\s+)?number\s*[:：]?\s*(\d{3}\s*/\s*\d{4}\s*/\s*\d)", re.I,
)
UNIT_NUMBER_AND_REFERENCE = re.compile(
    r"unit\s+(\d{1,3})\s*\|\s*([A-Z]\s*/\s*\d{3}\s*/\s*\d{4})", re.I,
)
CHAPTER_NUMBER_LINE = re.compile(r"chapter\s+(\d{1,3})", re.I)
AWARDING_BODY = re.compile(
    r"^(NCFE\s+CACHE|NCFE|CACHE|OTHM|QUALIFI|ATHE|Pearson(?:\s+BTEC)?|"
    r"Highfield|City\s*(?:&|and)\s*Guilds|AIM(?:\s+Qualifications)?|TQUK|Open Awards)\b",
    re.I,
)
CREDENTIAL = re.compile(r"^(?:level\s+\d{1,2}\s+)?(?:award|certificate|diploma|degree)\s+(?:in|of)\b", re.I)
LABELS = {
    "awarding body": "awarding_body", "awarding organisation": "awarding_body",
    "qualification": "qualification", "qualification name": "qualification",
    "qualification title": "qualification", "course name": "qualification",
    "qualification reference": "qualification_reference", "qualification reference number": "qualification_reference",
    "qualification ref": "qualification_reference", "qualification ref number": "qualification_reference",
    "qualification code": "qualification_reference", "qualification number": "qualification_reference",
    "qualification accreditation number": "qualification_reference", "qan": "qualification_reference",
    "unit number": "unit_number", "unit no": "unit_number",
    "unit name": "unit_name", "unit title": "unit_name",
    "unit reference": "unit_reference", "unit reference number": "unit_reference",
    "unit ref": "unit_reference", "unit ref number": "unit_reference", "unit code": "unit_reference",
    "chapter number": "chapter_number", "chapter no": "chapter_number",
    "chapter name": "chapter_title", "chapter title": "chapter_title",
}
LABEL = re.compile(
    r"^(" + "|".join(sorted(LABELS, key=len, reverse=True)) + r")"
    r"(?:\s*[:：=–—]\s*|\s+-\s+|\s*$)(.*)$", re.I,
)
NUMBERED_LABEL = re.compile(r"^(Unit|Chapter)\s+(\d{1,3})(?:\s*[:.–—-]\s*|\s+)?(.*)$", re.I)
PROTECTED = {qn(tag) for tag in (
    "hyperlink", "bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentReference",
    "footnoteReference", "endnoteReference", "fldSimple", "fldChar", "instrText",
    "object", "ins", "del", "moveTo", "moveFrom", "numPr",
)}
ACADEMIC_TITLE = re.compile(
    r"^(?:(?:unit |chapter )?introduction|unit overview|learning (?:outcomes?|objectives?)|"
    r"assessment criteria|what you will learn|references|resources(?: for further reference)?)\b", re.I,
)
DETAILS_TITLE = {"details page", "document details", "qualification details", "unit details", "chapter details"}


def _words(text):
    return " ".join(text.split())


def _section_break(node):
    return node.find(qn("pPr") + "/" + qn("sectPr")) is not None


def _page_break(node):
    return any(n.get(qn("type")) == "page" for n in node.iter(qn("br")))


def _layout_only(node):
    return (node.tag == qn("p") and not _words(paragraph_text(node))
            and not any(n.tag in PROTECTED or n.tag.rsplit("}", 1)[-1] in {
                "drawing", "pict", "txbxContent", "oMath", "oMathPara", "sym", "contentPart",
            } for n in node.iter()))


def _is_toc_block(node, toc_nodes):
    if node in toc_nodes:
        return True
    if node.tag != qn("sdt"):
        return False
    visible = [p for p in node.iter(qn("p")) if _words(paragraph_text(p))]
    return bool(visible) and all(p in toc_nodes for p in visible)


def _academic(paragraph, text):
    style = paragraph_style(paragraph).casefold()
    return (style.startswith("heading") or style.startswith("list")
            or bool(ACADEMIC_TITLE.match(text))
            or bool(re.match(r"^(?:[•●▪◦]|[-*]\s|\d+\s*\.\s*\d+\b|\d+[.)]\s)", text))
            or any(node.tag in PROTECTED for node in paragraph.iter()))


@dataclass
class DetailsPage:
    status: str = "not_detected"
    kind: str = "academic_details"
    fields: dict[str, str] = field(default_factory=dict)
    nodes: tuple = ()
    reason: str = ""

    def remove_from(self, body):
        for node in self.nodes:
            body.remove(node)


def _bookended_prefix(nodes, end, toc_nodes):
    """Include redundant layout separators while leaving the original TOC accessible."""
    prefix = list(nodes[:end])
    for node in nodes[end:]:
        if _is_toc_block(node, toc_nodes):
            continue
        if not _layout_only(node):
            break
        prefix.append(node)
    return tuple(prefix)


def details_cover_images(node):
    return sum((n.get(REL_EMBED) or "").startswith("rIdSLCCover") for n in node.iter())


def _slc_cover(nodes, toc_nodes):
    if len(nodes) < 3:
        return None
    first, second = nodes[:2]
    if first.tag != qn("p") or details_cover_images(first) != 1:
        return None
    textbox = next(second.iter(qn("txbxContent")), None)
    if second.tag != qn("p") or textbox is None or not _section_break(nodes[2]):
        return None
    values = [_words(paragraph_text(p)) for p in textbox.findall(qn("p"))]
    fields = {key: text for key, text in zip(
        ("awarding_body", "qualification", "chapter_title"), values
    ) if text}
    return DetailsPage("identified", "slc_cover", fields, _bookended_prefix(nodes, 3, toc_nodes))


def _field_lines(node):
    """Read ordinary text and labelled two-column metadata tables."""
    if node.tag == qn("p"):
        return [_words(line) for line in paragraph_text(node).splitlines() if _words(line)]
    if node.tag != qn("tbl"):
        return None
    lines = []
    for row in node.findall(qn("tr")):
        cells = [c for c in row if c.tag == qn("tc")]
        if len(cells) != 2 or any(
            child.tag not in {qn("p"), qn("tcPr")} for cell in cells for child in cell
        ):
            return None
        label, value = [" ".join(_words(paragraph_text(p)) for p in c.findall(qn("p"))).strip()
                        for c in cells]
        if not value or label.casefold().rstrip(":") not in LABELS:
            return None
        lines.append(f"{label.rstrip(':')}: {value}")
    return lines or None


def _labelled(line):
    match = LABEL.fullmatch(line)
    if not match:
        return None
    return LABELS[match[1].casefold()], match[2].strip()


def _split_reference(value, pattern):
    match = pattern.search(value)
    if match is None:
        return value, ""
    return value[:match.start()].strip(), re.sub(r"\s+", "", match[1])


def _valid_value(key, value):
    if not value or len(value) > 250 or ACADEMIC_TITLE.match(value):
        return False
    if key.endswith("_number"):
        return bool(re.fullmatch(r"\d{1,3}", value))
    if key.endswith("_reference"):
        return bool(re.fullmatch(r"[A-Z0-9]+(?:[/-]\s*[A-Z0-9]+)*", value, re.I))
    return not value.endswith((".", "?", "!"))


def _record(fields, key, value):
    if not _valid_value(key, value):
        return False
    if key == "qualification":
        value, reference = _split_reference(value, QUALIFICATION_REF)
        award = AWARDING_BODY.match(value)
        if award:
            fields.setdefault("awarding_body", award[0])
            value = value[award.end():].strip(" :-")
        if reference:
            fields.setdefault("qualification_reference", reference)
    elif key == "unit_name":
        value, reference = _split_reference(value, UNIT_REF)
        if reference:
            fields.setdefault("unit_reference", reference)
    if not value or (key in fields and fields[key] != value):
        return False
    fields[key] = value
    return True


def _complete(fields, after_slc_cover):
    qualification = fields.get("qualification") or fields.get("qualification_reference")
    if not qualification and after_slc_cover:
        qualification = fields.get("unit_reference") and fields.get("chapter_number")
    return (bool(qualification) and bool(fields.get("unit_number") or fields.get("unit_reference"))
            and bool(fields.get("chapter_number") or fields.get("chapter_title")))


def detect_details_page(body, toc):
    """Recognise a coherent metadata block in the leading document flow."""
    nodes = list(body)
    cover = _slc_cover(nodes, toc.nodes)
    if cover is None:
        return _academic_details(nodes, toc)

    removed = set(cover.nodes)
    start = next((index for index, node in enumerate(nodes)
                  if node not in removed and not _is_toc_block(node, toc.nodes)), len(nodes))
    details = _academic_details(nodes[start:], toc, after_slc_cover=True)
    if details.status == "identified":
        return DetailsPage("identified", "slc_cover_and_academic_details",
                           {**cover.fields, **details.fields}, cover.nodes + details.nodes)
    cover.reason = details.reason
    return cover


def _followed_by_separator(nodes, toc_nodes):
    for node in nodes:
        if _is_toc_block(node, toc_nodes):
            return True
        if not _layout_only(node):
            return False
        if _page_break(node) or _section_break(node):
            return True
    return False


def _owns_only_toc_bookmarks(paragraph, toc_anchors):
    """Permit paired TOC targets that will disappear with the source TOC."""
    starts = []
    ends = []
    for node in paragraph.iter():
        if node.tag == qn("bookmarkStart") and node.get(qn("name")) in toc_anchors:
            starts.append(node.get(qn("id")))
        elif node.tag == qn("bookmarkEnd"):
            ends.append(node.get(qn("id")))
        elif node.tag in PROTECTED or node.tag.rsplit("}", 1)[-1] in {
            "drawing", "pict", "txbxContent", "oMath", "oMathPara", "sym", "contentPart",
        }:
            return False
    return None not in starts + ends and sorted(starts) == sorted(ends)


def _numbered_details(nodes, toc_nodes, toc_anchors):
    """Recognise the centred qualification, unit and chapter title page."""
    lines = []
    for index, node in enumerate(nodes[:80]):
        if _is_toc_block(node, toc_nodes):
            return None
        if _layout_only(node) and not (_page_break(node) or _section_break(node)):
            continue
        if (node.tag != qn("p") or property_value(node, "pPr/jc") != "center"
                or not _owns_only_toc_bookmarks(node, toc_anchors)):
            return None
        line = _words(paragraph_text(node))
        if not line or len(line) > 250:
            return None
        lines.append(line)
        ends_page = _page_break(node) or _section_break(node)
        if len(lines) == 6:
            break
        if ends_page:
            return None
    else:
        return None

    qualification, number_line, unit_line, unit_name, chapter_line, chapter_title = lines
    number = QUALIFICATION_NUMBER_LINE.fullmatch(number_line)
    unit = UNIT_NUMBER_AND_REFERENCE.fullmatch(unit_line)
    chapter = CHAPTER_NUMBER_LINE.fullmatch(chapter_line)
    if not (number and unit and chapter and
            (ends_page or _followed_by_separator(nodes[index + 1:], toc_nodes))):
        return None
    fields = {}
    if not _record(fields, "qualification", qualification):
        return None
    fields.update(
        qualification_reference=re.sub(r"\s+", "", number[1]), unit_number=unit[1],
        unit_reference=re.sub(r"\s+", "", unit[2]), unit_name=unit_name,
        chapter_number=chapter[1], chapter_title=chapter_title,
    )
    return DetailsPage("identified", fields=fields, nodes=_bookended_prefix(nodes, index + 1, toc_nodes))


def _academic_details(nodes, toc, *, after_slc_cover=False):
    toc_nodes = toc.nodes
    toc_anchors = {entry.anchor for entry in toc.entries if entry.anchor.casefold().startswith("_toc")}
    numbered = _numbered_details(nodes, toc_nodes, toc_anchors)
    if numbered is not None:
        return numbered
    toc_titles = {entry.key for entry in toc.entries}
    fields = {}
    metadata_prefix = False
    labelled = False
    pending = None
    boundary = False
    end = 0
    cover_title = ""
    for index, node in enumerate(nodes[:80]):
        if _is_toc_block(node, toc_nodes):
            boundary = True
            break
        if _layout_only(node):
            if _page_break(node) or _section_break(node):
                boundary = True
                break
            continue

        lines = _field_lines(node)
        if not lines or any(
            n.tag in PROTECTED or n.tag in {qn("drawing"), qn("pict")} for n in node.iter()
        ):
            boundary = bool(lines and node.tag == qn("p") and _academic(node, lines[0]))
            break

        next_fields = fields.copy()
        for line in lines:
            pair = _labelled(line)
            if pair:
                key, value = pair
                # An explicit metadata label can be styled as a heading.
                labelled = True
                if not value:
                    if pending:
                        break
                    pending = key
                    continue
            elif pending:
                key, value = pending, line
                if _academic(node, line):
                    break
                pending = None
            elif line.casefold().rstrip(":") in DETAILS_TITLE and not fields:
                metadata_prefix = True
                continue
            elif _academic(node, line) or title_parts(line)[1] in toc_titles:
                boundary = True
                break
            elif match := NUMBERED_LABEL.fullmatch(line):
                role = match[1].casefold()
                if not fields and not (after_slc_cover and role == 'unit'):
                    break
                if not _record(next_fields, role + "_number", match[2]):
                    break
                if not match[3]:
                    continue
                key, value = ("unit_name" if role == "unit" else "chapter_title"), match[3]
            elif not fields and (
                QUALIFICATION_REF.search(line) or CREDENTIAL.match(line) or AWARDING_BODY.match(line)
            ):
                if AWARDING_BODY.fullmatch(line):
                    key, value = "awarding_body", line
                else:
                    key, value = "qualification", line
            elif "awarding_body" in fields and "qualification" not in fields and CREDENTIAL.match(line):
                key, value = "qualification", line
            elif "unit_number" in fields and "unit_name" not in fields and UNIT_REF.search(line):
                key, value = "unit_name", line
            elif ("chapter_number" in fields and "chapter_title" not in fields
                  and property_value(node, "pPr/jc") == "center"
                  and _followed_by_separator(nodes[index + 1:], toc_nodes)):
                key, value = "chapter_title", line
            elif not fields and not cover_title and len(lines) == 1 and len(line.split()) <= 12 and not line.endswith((".", "?", "!")):
                cover_title = line
                continue
            else:
                break
            if not _record(next_fields, key, value):
                break
        else:
            fields = next_fields
            end = index + 1
            if _page_break(node) or _section_break(node):
                boundary = True
                break
            continue
        break

    complete = _complete(fields, after_slc_cover)
    if complete and not cover_title and pending is None and (boundary or labelled):
        return DetailsPage("identified", fields=fields, nodes=_bookended_prefix(nodes, end, toc_nodes))
    if (not after_slc_cover and boundary and cover_title and set(fields) <= {"qualification", "awarding_body"}
            and "qualification" in fields and not pending):
        return DetailsPage("identified", "title_cover", {**fields, "chapter_title": cover_title},
                           _bookended_prefix(nodes, end, toc_nodes))
    if metadata_prefix or labelled or len(fields) >= 2 or "qualification_reference" in fields:
        return DetailsPage("uncertain", fields=fields,
                           reason="The opening metadata did not establish a distinct details page. The source content was retained.")
    return DetailsPage()


def clear_leading_page_break(body, toc_nodes):
    """Avoid stacking a source page break on the generated TOC page break."""
    for node in body:
        if _is_toc_block(node, toc_nodes):
            continue
        if node.tag != qn("p"):
            return
        props = node.find(qn("pPr"))
        if props is not None:
            page_before = props.find(qn("pageBreakBefore"))
            if page_before is not None:
                props.remove(page_before)
        for run in node.findall(qn("r")):
            for child in list(run):
                if child.tag == qn("br") and child.get(qn("type")) == "page":
                    run.remove(child)
                elif child.tag not in {qn("rPr"), qn("lastRenderedPageBreak")}:
                    return
        return

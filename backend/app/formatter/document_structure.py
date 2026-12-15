"""Document structure helpers for the SLC Word formatter.

The functions in this module operate directly on WordprocessingML so that the
formatter can add a predictable front-matter TOC and enforce page starts for
Heading 1-3 paragraphs without relying on Microsoft Word during generation.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .heading_detection import flow_paragraphs, paragraph_text
from .image_placement import extract_placeholder_number

WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XMLNS = "http://www.w3.org/XML/1998/namespace"


def wt(tag: str) -> str:
    return "{" + WNS + "}" + tag


def _paragraph_style(paragraph: ET.Element) -> str:
    p_pr = paragraph.find(wt("pPr"))
    p_style = p_pr.find(wt("pStyle")) if p_pr is not None else None
    return p_style.get(wt("val"), "") if p_style is not None else ""


def _paragraph_text(paragraph: ET.Element) -> str:
    return "".join(t.text or "" for t in paragraph.iter(wt("t"))).strip()


def _ensure_p_pr(paragraph: ET.Element) -> ET.Element:
    p_pr = paragraph.find(wt("pPr"))
    if p_pr is None:
        p_pr = ET.Element(wt("pPr"))
        paragraph.insert(0, p_pr)
    return p_pr


def _is_heading_style(style_id: str) -> bool:
    return style_id in {"Heading1", "Heading2", "Heading3"}


def _first_meaningful_top_level_block(body: ET.Element) -> ET.Element | None:
    """Return the first visible top-level block in the document body."""
    for child in list(body):
        if child.tag == wt("sectPr"):
            continue
        if child.tag == wt("tbl"):
            return child
        if child.tag != wt("p"):
            continue

        has_visible_content = bool(
            _paragraph_text(child)
            or child.find(".//" + wt("drawing")) is not None
            or child.find(".//" + wt("pict")) is not None
        )
        if has_visible_content:
            return child
    return None


def _insert_page_break_before(p_pr: ET.Element) -> None:
    existing = p_pr.find(wt("pageBreakBefore"))
    if existing is not None:
        p_pr.remove(existing)

    page_break_before = ET.Element(wt("pageBreakBefore"))
    page_break_before.set(wt("val"), "1")

    # Keep the element in the schema-friendly part of w:pPr: after style and
    # pagination controls, but before numbering, spacing, indentation, etc.
    allowed_before = {
        wt("pStyle"),
        wt("keepNext"),
        wt("keepLines"),
    }
    insert_at = 0
    for index, child in enumerate(list(p_pr)):
        if child.tag in allowed_before:
            insert_at = index + 1
    p_pr.insert(insert_at, page_break_before)


def collapse_excess_blank_paragraphs(
    body: ET.Element,
    *,
    max_consecutive: int = 1,
) -> int:
    """Collapse long runs of empty paragraphs down to at most
    ``max_consecutive`` in a row.

    Uploaded source documents sometimes carry a long run of blank lines
    (leftover spacer paragraphs from manual formatting) that has no visible
    effect other than pushing a full extra blank page into the output. This
    removes empty headings that only carry styling, and trims other runs
    while leaving a single blank paragraph in place. It never touches a paragraph that
    carries pagination-relevant properties (a manual page break, a section
    break, list numbering, or an explicit page-break-before flag) since
    those are never purely decorative.

    ``bookmarkStart``/``bookmarkEnd`` markers are treated as transparent:
    they neither count towards nor interrupt a run of blank paragraphs,
    since Word commonly wraps headings in bookmarks and that should not
    prevent the blank paragraphs around them from being collapsed.
    """

    def is_collapsible_blank(paragraph: ET.Element) -> bool:
        if paragraph.tag != wt("p"):
            return False
        if _paragraph_text(paragraph):
            return False
        if paragraph.find(".//" + wt("drawing")) is not None:
            return False
        if paragraph.find(".//" + wt("pict")) is not None:
            return False

        p_pr = paragraph.find(wt("pPr"))
        if p_pr is not None:
            if p_pr.find(wt("sectPr")) is not None:
                return False
            if p_pr.find(wt("pageBreakBefore")) is not None:
                return False
            if p_pr.find(wt("numPr")) is not None:
                return False
        if paragraph.find(".//" + wt("br")) is not None:
            return False

        return True

    removed = 0
    run: list[ET.Element] = []

    def flush() -> None:
        nonlocal removed
        for extra in run[max_consecutive:]:
            body.remove(extra)
            removed += 1
        run.clear()

    for child in list(body):
        if child.tag in (wt("bookmarkStart"), wt("bookmarkEnd")):
            continue
        if is_collapsible_blank(child):
            if _is_heading_style(_paragraph_style(child)) and all(
                node.tag in {wt("p"), wt("pPr"), wt("pStyle"), wt("r"), wt("t")}
                for node in child.iter()
            ):
                body.remove(child)
                removed += 1
                continue
            run.append(child)
        else:
            flush()
    flush()

    return removed


def remove_repeated_adjacent_headings(body: ET.Element) -> int:
    """Remove only identical consecutive headings with no teaching text between."""
    previous = None
    removed = 0
    for child in list(body):
        if child.tag in (wt("bookmarkStart"), wt("bookmarkEnd")):
            continue
        if child.tag != wt("p"):
            previous = None
            continue
        title = " ".join(_paragraph_text(child).split()).casefold()
        style = _paragraph_style(child)
        if not title:
            if child.find(".//" + wt("br")) is not None:
                previous = None
            continue
        current = (style, title) if _is_heading_style(style) else None
        if current is not None and current == previous:
            body.remove(child)
            removed += 1
            continue
        previous = current
    return removed


def trim_excess_body_spacing(body: ET.Element) -> int:
    """Cap extreme direct paragraph spacing without changing teaching words."""
    changed = 0
    for paragraph in body.iter(wt("p")):
        if _is_heading_style(_paragraph_style(paragraph)):
            continue
        properties = paragraph.find(wt("pPr"))
        spacing = properties.find(wt("spacing")) if properties is not None else None
        if spacing is None:
            continue
        adjusted = False
        for attribute in ("before", "after"):
            try:
                value = int(spacing.get(wt(attribute), "0"))
            except ValueError:
                continue
            if value > 240:
                spacing.set(wt(attribute), "120")
                adjusted = True
        if adjusted:
            changed += 1
    return changed


def _headings_without_intervening_content(
    body: ET.Element,
) -> set[ET.Element]:
    """Find adjacent headings and subsections separated only by image markers."""
    result: set[ET.Element] = set()
    prev_style = ""
    image_marker_between = False

    for child in list(body):
        if child.tag in (wt("bookmarkStart"), wt("bookmarkEnd")):
            # Transparent markers: Word commonly wraps headings in
            # bookmarks, so these should not break true adjacency.
            continue

        if child.tag != wt("p"):
            prev_style = ""
            image_marker_between = False
            continue

        style = _paragraph_style(child)
        text = paragraph_text(child)
        if _is_heading_style(style) and text.strip():
            if prev_style and (not image_marker_between or style > prev_style):
                result.add(child)
            prev_style = style
            image_marker_between = False
        elif (prev_style and extract_placeholder_number(text) is not None
              and not any(node.tag in {wt("drawing"), wt("pict"), wt("sectPr"), wt("br"), wt("pageBreakBefore")}
                          for node in child.iter())):
            image_marker_between = True
        else:
            prev_style = ""
            image_marker_between = False

    return result


def force_headings_to_new_pages(
    body: ET.Element,
    *,
    skip_first_top_level_heading: bool = True,
) -> int:
    """Start headings on new pages without stranding adjacent heading pairs.

    When a generated TOC is immediately followed by a manual page break, the
    first top-level heading does not need a second page-break instruction. It
    is therefore skipped only when it is also the first visible content block.

    The returned count is the number of Heading 1-3 paragraphs governed by the
    rule, including a first heading that is already separated by the TOC break.
    """
    first_heading_to_skip = None
    if skip_first_top_level_heading:
        # Unit metadata immediately after the TOC belongs with the first
        # teaching heading. A break before that heading strands the unit name
        # and reference on their own almost-empty page and shifts every TOC
        # number by one.
        for child in list(body):
            if child.tag == wt("sectPr"):
                continue
            if child.tag != wt("p"):
                break
            if not _paragraph_text(child) and child.find(".//" + wt("drawing")) is None:
                continue
            style = _paragraph_style(child)
            if _is_heading_style(style):
                first_heading_to_skip = child
                break
            if style not in {"UnitDetail", "UnitReference"}:
                break

    parent_map = {
        child: parent
        for parent in body.iter()
        for child in list(parent)
    }
    headings_after_headings = _headings_without_intervening_content(body)

    governed = 0
    for paragraph in body.iter(wt("p")):
        style = _paragraph_style(paragraph)
        if not _is_heading_style(style) or not paragraph_text(paragraph).strip():
            continue

        # Text inside a drawing/text box is not part of the document's normal
        # page flow and should not be forced onto a separate page.
        ancestor = parent_map.get(paragraph)
        inside_text_box = False
        while ancestor is not None and ancestor is not body:
            if ancestor.tag == wt("txbxContent"):
                inside_text_box = True
                break
            ancestor = parent_map.get(ancestor)
        if inside_text_box:
            continue

        p_pr = _ensure_p_pr(paragraph)
        existing = p_pr.find(wt("pageBreakBefore"))
        if existing is not None:
            p_pr.remove(existing)
        # Replace an explicit standalone break with pageBreakBefore, so one
        # heading cannot create two consecutive page starts (a blank page).
        siblings = list(body)
        if paragraph in siblings:
            position = siblings.index(paragraph)
            if position:
                previous = siblings[position - 1]
                breaks = previous.findall(".//" + wt("br"))
                if (previous.tag == wt("p") and not _paragraph_text(previous)
                        and len(breaks) == 1
                        and breaks[0].get(wt("type")) == "page"
                        and previous.find(".//" + wt("drawing")) is None
                        and previous.find(".//" + wt("pict")) is None):
                    body.remove(previous)

        governed += 1
        if paragraph is first_heading_to_skip:
            # The generated page break after the TOC already starts this
            # heading on a new page.
            continue

        if (paragraph in headings_after_headings
                and _paragraph_text(paragraph).casefold().rstrip(":").strip()
                != "suggested resources for further reference"):
            # An adjacent parent heading and its first subheading share the
            # parent's new page rather than creating an orphan title page.
            continue

        _insert_page_break_before(p_pr)

    return governed


def apply_clean_pagination(body: ET.Element) -> int:
    """Apply conservative pagination controls to visible body paragraphs.

    ``keepLines`` asks Word/LibreOffice to move a paragraph to the next page
    when it cannot fit cleanly in the remaining space instead of splitting it
    across pages. ``widowControl`` avoids single orphan lines. Headings also
    receive ``keepNext`` so a heading is not stranded at the bottom of a page
    without the paragraph that follows it.

    Text inside drawing/text boxes is deliberately ignored because it belongs
    to positioned artwork such as the generated cover rather than normal page
    flow. Table rows are protected separately: paragraph-level keep controls
    do not stop Word/LibreOffice from splitting different cells of the same
    row at a page boundary.
    """

    parent_map = {
        child: parent
        for parent in body.iter()
        for child in list(parent)
    }

    def ensure_control(p_pr: ET.Element, tag: str) -> bool:
        element = p_pr.find(wt(tag))
        changed_here = False
        if element is None:
            element = ET.Element(wt(tag))
            changed_here = True
        else:
            # Reinsert pagination controls in schema-friendly order.
            p_pr.remove(element)

        element.set(wt("val"), "1")

        allowed_before = {wt("pStyle")}
        if tag in {"keepLines", "pageBreakBefore", "widowControl"}:
            allowed_before.add(wt("keepNext"))
        if tag in {"pageBreakBefore", "widowControl"}:
            allowed_before.add(wt("keepLines"))
        if tag == "widowControl":
            allowed_before.update({wt("pageBreakBefore"), wt("framePr")})

        insert_at = 0
        for index, child in enumerate(list(p_pr)):
            if child.tag in allowed_before:
                insert_at = index + 1
        p_pr.insert(insert_at, element)
        return changed_here

    def is_bold_subheading(paragraph: ET.Element, p_pr: ET.Element, in_table: bool) -> bool:
        """Recognise short bold Normal paragraphs used as unstyled subheads."""
        value = _paragraph_text(paragraph)
        if (in_table or _paragraph_style(paragraph) not in {"", "Normal"}
                or len(value) > 100 or len(value.split()) > 12
                or value.endswith((".", "!", "?"))
                or p_pr.find(wt("numPr")) is not None
                or paragraph.find(".//" + wt("hyperlink")) is not None):
            return False
        text_runs = [run for run in paragraph.iter(wt("r"))
                     if any((node.text or "").strip() for node in run.iter(wt("t")))]
        if not text_runs:
            return False
        for run in text_runs:
            bold = run.find(wt("rPr") + "/" + wt("b"))
            if bold is None or bold.get(wt("val"), "1").lower() in {"0", "false", "off"}:
                return False
        return True

    changed = 0
    for paragraph in body.iter(wt("p")):
        if not _paragraph_text(paragraph):
            continue

        ancestor = parent_map.get(paragraph)
        inside_text_box = False
        in_table = False
        while ancestor is not None and ancestor is not body:
            if ancestor.tag == wt("txbxContent"):
                inside_text_box = True
                break
            if ancestor.tag == wt("tc"):
                in_table = True
            ancestor = parent_map.get(ancestor)
        if inside_text_box:
            continue

        p_pr = _ensure_p_pr(paragraph)
        paragraph_changed = False

        if (_is_heading_style(_paragraph_style(paragraph))
                or is_bold_subheading(paragraph, p_pr, in_table)):
            paragraph_changed = ensure_control(p_pr, "keepNext") or paragraph_changed

        paragraph_changed = ensure_control(p_pr, "keepLines") or paragraph_changed
        paragraph_changed = ensure_control(p_pr, "widowControl") or paragraph_changed

        if paragraph_changed:
            changed += 1

    # A table row is the smallest useful pagination unit for ordinary teaching
    # tables. Without w:cantSplit, Word and LibreOffice may put the remaining
    # paragraphs from one cell on the next page while leaving the neighbouring
    # cells visually empty on the first page. That is the characteristic
    # broken-table layout seen in exported PDFs.
    for row in body.iter(wt("tr")):
        tr_pr = row.find(wt("trPr"))
        if tr_pr is None:
            tr_pr = ET.Element(wt("trPr"))
            row.insert(0, tr_pr)

        cant_split = tr_pr.find(wt("cantSplit"))
        if cant_split is None:
            cant_split = ET.SubElement(tr_pr, wt("cantSplit"))
        cant_split.set(wt("val"), "1")

    return changed


def fit_tables_to_page(body: ET.Element, available_width: int = 9026) -> int:
    """Scale only overwide teaching tables to the A4 text area.

    Keep their existing column proportions, cell alignment, borders and header
    styling. The generated footer lives in another part and is not touched.
    """
    changed = 0
    for table in body.iter(wt("tbl")):
        properties = table.find(wt("tblPr"))
        if properties is None:
            continue
        alignment_fixed = False
        for row in table.findall(wt("tr")):
            row_props = row.find(wt("trPr"))
            if row_props is not None and row_props.find(wt("tblHeader")) is not None:
                continue
            for cell in row.findall(wt("tc")):
                for paragraph in cell.iter(wt("p")):
                    p_pr = paragraph.find(wt("pPr"))
                    alignment = p_pr.find(wt("jc")) if p_pr is not None else None
                    if alignment is not None and alignment.get(wt("val")) in {"both", "distribute"}:
                        alignment.set(wt("val"), "left")
                        alignment_fixed = True
        grid = table.find(wt("tblGrid"))
        columns = list(grid.findall(wt("gridCol"))) if grid is not None else []

        def width_of(node: ET.Element | None) -> int:
            try:
                return int(node.get(wt("w"), "0")) if node is not None else 0
            except ValueError:
                return 0

        table_width = properties.find(wt("tblW"))
        declared = width_of(table_width) if table_width is not None and table_width.get(wt("type")) == "dxa" else 0
        grid_total = sum(width_of(col) for col in columns)
        current = max(declared, grid_total)
        if current <= available_width:
            if alignment_fixed:
                changed += 1
            continue
        scale = available_width / current
        if table_width is not None:
            table_width.set(wt("w"), str(available_width))
            table_width.set(wt("type"), "dxa")
        if columns:
            remaining = min(available_width, round(grid_total * scale))
            for column in columns[:-1]:
                scaled = max(1, min(remaining - 1, round(width_of(column) * scale)))
                column.set(wt("w"), str(scaled))
                remaining -= scaled
            columns[-1].set(wt("w"), str(max(1, remaining)))
        for cell in table.iter(wt("tc")):
            cell_properties = cell.find(wt("tcPr"))
            cell_width = cell_properties.find(wt("tcW")) if cell_properties is not None else None
            if cell_width is not None and cell_width.get(wt("type")) == "dxa":
                cell_width.set(wt("w"), str(max(1, round(width_of(cell_width) * scale))))
        indent = properties.find(wt("tblInd"))
        if indent is not None and width_of(indent) > 0:
            indent.set(wt("w"), "0")
        changed += 1
    return changed


def make_page_break_paragraph() -> ET.Element:
    paragraph = ET.Element(wt("p"))
    run = ET.SubElement(paragraph, wt("r"))
    page_break = ET.SubElement(run, wt("br"))
    page_break.set(wt("type"), "page")
    return paragraph


def collect_toc_entries_and_bookmark_headings(
    body: ET.Element,
    *,
    start_page: int = 1,
) -> list[tuple[str, int, str, int]]:
    """Walk the finalized body, bookmark every Heading 1-3 paragraph, and
    return the data needed to build real TOC entries: one
    ``(bookmark_name, level, text, page_number)`` tuple per heading, in
    document order.

    Run after heading detection and pagination because the TOC uses each heading's
    already-decided ``pageBreakBefore`` state directly rather than
    re-deriving it: a heading that carries the flag starts a new numbered
    page; a heading without it (either the very first heading, or one
    following another heading without intervening content) shares the
    previous heading's page.

    The resulting page numbers are a best-effort approximation, not a true
    layout calculation: a heading's own section may run across more than
    one physical page if it holds a lot of body text, and this model has
    no way to know that without actually laying out the document. Word
    will silently correct these the moment the file is opened there
    (``updateFields`` is set), so this only matters for viewers that never
    evaluate the field — but it means the numbers can drift low for very
    long sections.
    """
    entries: list[tuple[str, int, str, int]] = []
    current_page = start_page
    used_ids = {node.get(wt("id")) for node in body.iter(wt("bookmarkStart"))}
    used_names = {node.get(wt("name")) for node in body.iter(wt("bookmarkStart"))}
    bookmark_id = 1000

    for paragraph in flow_paragraphs(body):
        style = _paragraph_style(paragraph)
        if not _is_heading_style(style):
            continue

        text = " ".join(paragraph_text(paragraph).split())
        if not text:
            continue

        p_pr = paragraph.find(wt("pPr"))
        if entries:
            has_page_break = (
                p_pr is not None and p_pr.find(wt("pageBreakBefore")) is not None
            )
            if has_page_break:
                current_page += 1

        level = {"Heading1": 1, "Heading2": 2, "Heading3": 3}.get(style, 1)
        while True:
            bookmark_id += 1
            bookmark_name = f"_Toc{bookmark_id:08d}"
            if str(bookmark_id) not in used_ids and bookmark_name not in used_names:
                break

        bookmark_start = ET.Element(wt("bookmarkStart"))
        bookmark_start.set(wt("id"), str(bookmark_id))
        bookmark_start.set(wt("name"), bookmark_name)
        # w:pPr, if present, must stay the first child of w:p per the OOXML
        # schema — insert the bookmark right after it rather than at index 0.
        insert_at = 1 if p_pr is not None else 0
        paragraph.insert(insert_at, bookmark_start)

        bookmark_end = ET.Element(wt("bookmarkEnd"))
        bookmark_end.set(wt("id"), str(bookmark_id))
        paragraph.append(bookmark_end)

        entries.append((bookmark_name, level, text, current_page))

    return entries


def _make_toc_entry_paragraph(
    bookmark_name: str, level: int, text: str, page_number: int
) -> ET.Element:
    paragraph = ET.Element(wt("p"))
    p_pr = ET.SubElement(paragraph, wt("pPr"))
    ET.SubElement(p_pr, wt("pStyle")).set(wt("val"), f"TOC{level}")

    tabs = ET.SubElement(p_pr, wt("tabs"))
    tab = ET.SubElement(tabs, wt("tab"))
    tab.set(wt("val"), "right")
    tab.set(wt("leader"), "dot")
    tab.set(wt("pos"), "9026")

    hyperlink = ET.SubElement(paragraph, wt("hyperlink"))
    hyperlink.set(wt("anchor"), bookmark_name)
    hyperlink.set(wt("history"), "1")

    text_run = ET.SubElement(hyperlink, wt("r"))
    text_rpr = ET.SubElement(text_run, wt("rPr"))
    ET.SubElement(text_rpr, wt("rStyle")).set(wt("val"), "Hyperlink")
    text_elem = ET.SubElement(text_run, wt("t"))
    text_elem.text = text

    tab_run = ET.SubElement(paragraph, wt("r"))
    ET.SubElement(tab_run, wt("tab"))

    page_run = ET.SubElement(paragraph, wt("r"))
    page_elem = ET.SubElement(page_run, wt("t"))
    page_elem.text = str(page_number)

    return paragraph


def make_toc_elements(
    entries: list[tuple[str, int, str, int]] | None = None,
) -> list[ET.Element]:
    """Create an automatic Word TOC followed by a page break.

    Word recalculates the field when the document opens because the
    package's settings are also marked with ``updateFields`` by the
    formatter, so the TOC is always correct in Word regardless of what is
    written here.

    When ``entries`` is provided (see
    ``collect_toc_entries_and_bookmark_headings``), the field's cached
    result is pre-filled with real, hyperlinked, page-numbered entries
    instead of a placeholder message, so the TOC already looks correct in
    viewers that don't evaluate Word fields (PDF export, LibreOffice,
    etc). It remains a genuine, live TOC field either way — Word can still
    refresh it manually (F9) if the document is edited further.
    """
    heading = ET.Element(wt("p"))
    heading_pr = ET.SubElement(heading, wt("pPr"))
    ET.SubElement(heading_pr, wt("pStyle")).set(wt("val"), "TOCHeading")
    heading_run = ET.SubElement(heading, wt("r"))
    heading_text = ET.SubElement(heading_run, wt("t"))
    heading_text.text = "Table of Contents"

    field_paragraph = ET.Element(wt("p"))

    begin_run = ET.SubElement(field_paragraph, wt("r"))
    begin = ET.SubElement(begin_run, wt("fldChar"))
    begin.set(wt("fldCharType"), "begin")
    begin.set(wt("dirty"), "true")

    instruction_run = ET.SubElement(field_paragraph, wt("r"))
    instruction = ET.SubElement(instruction_run, wt("instrText"))
    instruction.set("{" + XMLNS + "}space", "preserve")
    instruction.text = ' TOC \\o "1-3" \\h \\z \\u '

    separator_run = ET.SubElement(field_paragraph, wt("r"))
    separator = ET.SubElement(separator_run, wt("fldChar"))
    separator.set(wt("fldCharType"), "separate")

    elements = [heading, field_paragraph]

    if entries:
        for bookmark_name, level, text, page_number in entries:
            elements.append(
                _make_toc_entry_paragraph(bookmark_name, level, text, page_number)
            )
        end_paragraph = ET.Element(wt("p"))
        end_run = ET.SubElement(end_paragraph, wt("r"))
        end = ET.SubElement(end_run, wt("fldChar"))
        end.set(wt("fldCharType"), "end")
        elements.append(end_paragraph)
    else:
        placeholder_run = ET.SubElement(field_paragraph, wt("r"))
        placeholder_text = ET.SubElement(placeholder_run, wt("t"))
        placeholder_text.text = (
            "The table of contents will update automatically when opened in "
            "Microsoft Word."
        )

        end_run = ET.SubElement(field_paragraph, wt("r"))
        end = ET.SubElement(end_run, wt("fldChar"))
        end.set(wt("fldCharType"), "end")

    elements.append(make_page_break_paragraph())
    return elements

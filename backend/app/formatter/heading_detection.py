"""Read source TOCs and resolve teaching headings before applying the SLC template."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from .heading_styles import expected_heading_style, normalise_heading_text, qn

HEADING_STYLES = {"Heading1", "Heading2", "Heading3"}
OUTLINE = re.compile(r"^(\d{1,3}(?:\s*\.\s*\d{1,3})*)(?:[.)])?(?=\s|[:–—-]|$)")
TOC_STYLE = re.compile(r"toc[\s_-]*(\d+)$", re.I)
PLAIN_PAGE_SUFFIX = re.compile(r"\s+(?:\d+|[ivxlcdm]+)\s*$", re.I)
PAGE_SUFFIX = re.compile(r"(?:\t+|[.·…]{2,}|\s{2,})\s*(?:\d+|[ivxlcdm]+)\s*$", re.I)
TOC_FIELD = re.compile(r"^\s*TOC(?:\s|$)", re.I)
EXAMPLE = re.compile(r"^(?:for example\b|examples?\s*(?:\d+\b|[:.–—-]))", re.I)
BULLET = re.compile(r"^[•●▪◦‣⁃]\s*|^[-*]\s+")
BLOCK_CONTAINERS = {qn(tag) for tag in ("sdt", "sdtContent", "customXml", "ins", "moveTo")}


def property_value(node, path):
    child = node.find("/".join(qn(tag) for tag in path.split("/")))
    return child.get(qn("val"), "") if child is not None else ""


def paragraph_style(paragraph):
    return property_value(paragraph, "pPr/pStyle")


def paragraph_text(paragraph):
    def fragments(node):
        if node.tag in {qn("txbxContent"), qn("del"), qn("moveFrom"), qn("pPr")}:
            return
        if node.tag == qn("t"):
            yield node.text or ""
        elif node.tag in {qn("tab"), qn("br"), qn("cr")}:
            yield "\t" if node.tag == qn("tab") else "\n"
        else:
            for child in node:
                yield from fragments(child)
    return "".join(fragments(paragraph)).strip(" \r\n")


def flow_paragraphs(container, excluded=()):
    """Yield paragraphs in the main flow, including ordinary content controls."""
    for child in container:
        if child in excluded:
            continue
        if child.tag == qn("p"):
            yield child
        elif child.tag in BLOCK_CONTAINERS:
            yield from flow_paragraphs(child, excluded)


def title_parts(text):
    clean = normalise_heading_text(text)
    match = OUTLINE.match(clean)
    number = tuple(int(value) for value in match[1].split(".")) if match else ()
    title = clean[match.end():] if match else clean
    # Match typography and spacing variants without rewriting the actual text.
    key = "".join(char for char in title.casefold().replace("&", "and")
                  if char.isalnum() or char in "+%")
    return number, key


def is_toc_title(paragraph):
    style = re.sub(r"[\s_-]", "", paragraph_style(paragraph)).casefold()
    return style == "tocheading" or title_parts(paragraph_text(paragraph)) == (
        (), "tableofcontents"
    )


def is_toc_control(control):
    gallery = property_value(control, "sdtPr/docPartObj/docPartGallery")
    return gallery.casefold() == "table of contents"


def _field_paragraphs(paragraphs):
    """Track complex field results across paragraphs and through nested PAGEREFs."""
    stack = []
    complete = set()
    for index, paragraph in enumerate(paragraphs):
        for node in paragraph.iter():
            if node.tag == qn("fldSimple") and TOC_FIELD.match(node.get(qn("instr"), "")):
                complete.add(paragraph)
            elif node.tag == qn("fldChar"):
                phase = node.get(qn("fldCharType"))
                if phase == "begin":
                    stack.append([index, "", False])
                elif phase == "separate" and stack:
                    stack[-1][2] = True
                elif phase == "end" and stack:
                    start, instruction, _ = stack.pop()
                    if TOC_FIELD.match(instruction):
                        complete.update(paragraphs[start:index + 1])
            elif node.tag == qn("instrText") and stack and not stack[-1][2]:
                stack[-1][1] += node.text or ""
    # A damaged, unclosed field must not consume body paragraphs. Discard
    # its field-only control paragraphs while preserving any visible content.
    for start, instruction, _ in stack:
        if TOC_FIELD.match(instruction):
            for paragraph in paragraphs[start:]:
                if paragraph_text(paragraph) or not any(node.tag in {qn("fldChar"), qn("instrText")}
                                                       for node in paragraph.iter()):
                    break
                complete.add(paragraph)
    return complete


@dataclass(frozen=True)
class TocEntry:
    title: str
    level: int
    number: tuple[int, ...]
    key: str
    anchor: str


@dataclass
class SourceToc:
    nodes: set
    entries: list[TocEntry]

    def remove_from(self, container):
        count = 0
        for child in list(container):
            if child in self.nodes:
                container.remove(child)
                count += 1
            elif child.tag in BLOCK_CONTAINERS:
                removed = self.remove_from(child)
                count += removed
                if removed and child.tag == qn("sdt"):
                    content = child.find(qn("sdtContent"))
                    if content is not None and len(content) == 0:
                        container.remove(child)
        return count


def _toc_entry(paragraph, manual_title=None):
    original = manual_title if manual_title is not None else paragraph_text(paragraph)
    title = PAGE_SUFFIX.sub("", original).strip()
    if not title or is_toc_title(paragraph) or title == (
        "The table of contents will update automatically when opened in Microsoft Word."
    ):
        return None
    number, key = title_parts(title)
    if not key:
        return None
    level_style = TOC_STYLE.fullmatch(paragraph_style(paragraph))
    indent = property_value(paragraph, "pPr/outlineLvl")
    level = max(1, len(number) - 1) if len(number) >= 2 else (
        int(level_style[1]) if level_style else int(indent) + 1 if indent.isdecimal() else 1
    )
    anchor = next((link.get(qn("anchor")) for link in paragraph.iter(qn("hyperlink"))
                   if link.get(qn("anchor"))), "")
    if not anchor:
        # Word can use a PAGEREF field instead of a hyperlink for the target.
        instructions = " ".join(node.text or "" for node in paragraph.iter(qn("instrText")))
        reference = re.search(r"\bPAGEREF\s+([^\s\\]+)", instructions, re.I)
        anchor = reference[1].strip('"') if reference else ""
    return TocEntry(title, min(max(level, 1), 3), number, key, anchor)


def extract_source_toc(body):
    """Find styled, field-based, gallery and manually typed TOCs."""
    paragraphs = list(flow_paragraphs(body))
    gallery_paragraphs = set()
    nodes = set()
    for control in body.iter(qn("sdt")):
        if is_toc_control(control):
            nodes.add(control)
            gallery_paragraphs.update(flow_paragraphs(control))
    field_paragraphs = set(_field_paragraphs(paragraphs))
    marked = {p for p in paragraphs if TOC_STYLE.fullmatch(paragraph_style(p))}
    marked.update(gallery_paragraphs | field_paragraphs)
    titles = {p for p in paragraphs if is_toc_title(p)}

    lines = [paragraph_text(p).strip() for p in paragraphs]
    last_occurrence = {title_parts(line): index for index, line in enumerate(lines) if line}
    manual_titles = {}
    in_toc = False
    for index, (paragraph, line) in enumerate(zip(paragraphs, lines)):
        if title_parts(line) == ((), "contents"):
            following = next((i for i in range(index + 1, len(lines)) if lines[i]), None)
            if following is not None:
                next_line = lines[following]
                typed_title = PLAIN_PAGE_SUFFIX.sub("", next_line)
                if (paragraphs[following] in marked or PAGE_SUFFIX.search(next_line)
                        or (typed_title != next_line and
                            last_occurrence.get(title_parts(typed_title), -1) > following)):
                    titles.add(paragraph)
        if paragraph in titles or paragraph in marked:
            in_toc = True
            continue
        if not line:
            if any(node.get(qn("type")) == "page" for node in paragraph.iter(qn("br"))):
                in_toc = False
            continue
        if not in_toc:
            continue
        if any(node.tag in {qn("drawing"), qn("pict"), qn("object")} for node in paragraph.iter()):
            in_toc = False
            continue
        title = PAGE_SUFFIX.sub("", line).strip()
        if title != line or any((link.get(qn("anchor")) or "").casefold().startswith("_toc")
                                for link in paragraph.iter(qn("hyperlink"))):
            marked.add(paragraph)
            continue
        # Some typed TOCs use one space before the page. Require the title
        # (including its outline number, when present) to occur again in the body.
        title = PLAIN_PAGE_SUFFIX.sub("", line).strip()
        if title != line and last_occurrence.get(title_parts(title), -1) > index:
            marked.add(paragraph)
            manual_titles[paragraph] = title
        else:
            in_toc = False

    nodes.update(titles | marked)
    return SourceToc(nodes, [entry for p in paragraphs if p in marked
                             if (entry := _toc_entry(p, manual_titles.get(p))) is not None])


class SourceStyles:
    def __init__(self, root=None, numbering=None):
        self.abstract_numbers = {
            node.get(qn("abstractNumId")): node for node in numbering.findall(qn("abstractNum"))
        } if numbering is not None else {}
        self.list_numbers = {
            node.get(qn("numId")): node for node in numbering.findall(qn("num"))
        } if numbering is not None else {}
        self.definitions = {
            node.get(qn("styleId")): node for node in root.iter(qn("style"))
        } if root is not None else {}

    def chain(self, paragraph):
        style_id = paragraph_style(paragraph)
        seen = set()
        while style_id and style_id not in seen:
            yield style_id, self.definitions.get(style_id)
            seen.add(style_id)
            node = self.definitions.get(style_id)
            style_id = property_value(node, "basedOn") if node is not None else ""

    def heading_level(self, paragraph):
        value = property_value(paragraph, "pPr/outlineLvl")
        if value.isdecimal():
            return min(int(value) + 1, 3) if int(value) < 9 else None
        for style_id, node in self.chain(paragraph):
            name = property_value(node, "name") if node is not None else ""
            match = re.fullmatch(r"heading\s*(\d+)", style_id, re.I) or re.fullmatch(
                r"heading\s*(\d+)", name, re.I
            )
            if match:
                return min(max(1, int(match[1])), 3)
            value = property_value(node, "pPr/outlineLvl") if node is not None else ""
            if value.isdecimal():
                return min(int(value) + 1, 3) if int(value) < 9 else None
        return None

    def list_style(self, paragraph):
        return any(re.match(r"list[\s_-]*(?:bullet|number|paragraph)|bullet", style_id, re.I)
                   for style_id, _ in self.chain(paragraph))

    def numbering(self, paragraph):
        direct = paragraph.find(qn("pPr") + "/" + qn("numPr"))
        if direct is not None:
            return direct
        for _, node in self.chain(paragraph):
            inherited = node.find(qn("pPr") + "/" + qn("numPr")) if node is not None else None
            if inherited is not None:
                return inherited
        return None

    def has_bullet_numbering(self, numbering):
        instance = self.list_numbers.get(property_value(numbering, "numId"))
        if instance is None:
            return False
        level = property_value(numbering, "ilvl") or "0"
        abstract = self.abstract_numbers.get(property_value(instance, "abstractNumId"))
        for override in instance.findall(qn("lvlOverride")):
            if override.get(qn("ilvl")) == level and (value := property_value(override, "lvl/numFmt")):
                return value == "bullet"
        return abstract is not None and any(
            node.get(qn("ilvl")) == level and property_value(node, "numFmt") == "bullet"
            for node in abstract.findall(qn("lvl"))
        )


@dataclass
class HeadingPlan:
    levels: dict
    findings: list[tuple[str, str]]
    matched: int


def _protected(paragraph, text, styles):
    if BULLET.match(text) or EXAMPLE.match(text) or styles.list_style(paragraph):
        return True
    numbering = styles.numbering(paragraph)
    if numbering is not None and property_value(numbering, "numId") != "0":
        return styles.heading_level(paragraph) is None or styles.has_bullet_numbering(numbering)
    return bool(re.search(r"\bimage\s+\d+\s*$", text, re.I))


def _prose(text):
    words = text.split()
    return len(words) > 22 or (len(words) > 6 and text.endswith((".", "!", "?")))


def plan_headings(body, toc, styles):
    """Resolve TOC entries individually, then use conservative body evidence."""
    candidates = {}
    by_title = defaultdict(list)
    by_anchor = defaultdict(list)
    for paragraph in flow_paragraphs(body, toc.nodes):
        text = normalise_heading_text(paragraph_text(paragraph))
        if not text:
            continue
        number, key = title_parts(text)
        if not key or _protected(paragraph, text, styles):
            continue
        level = styles.heading_level(paragraph)
        candidates[paragraph] = (text, number, level)
        if level or not _prose(text):
            by_title[key].append(paragraph)
        if level or not _prose(text):
            for bookmark in paragraph.iter(qn("bookmarkStart")):
                by_anchor[bookmark.get(qn("name"), "")].append(paragraph)

    findings = []
    proposals = defaultdict(list)
    blocked = set()
    for entry in toc.entries:
        anchored = by_anchor.get(entry.anchor, []) if entry.anchor else []
        choices = by_title[entry.key]
        precise = [p for p in choices if candidates[p][1] == entry.number]
        compatible = [p for p in choices if not entry.number or not candidates[p][1]
                      or len(candidates[p][1]) == len(entry.number)]
        if len(anchored) == 1:
            paragraph = anchored[0]
            target_text, target_number, _ = candidates[paragraph]
            if title_parts(target_text)[1] != entry.key:
                alternate = precise or compatible
                if alternate:
                    blocked.update([paragraph, *alternate])
                    findings.append(("toc_target_conflict",
                                     f'Original TOC entry "{entry.title}" disagrees with its bookmarked destination "{target_text}".'))
                    continue
                findings.append(("toc_title_changed",
                                 f'Original TOC title "{entry.title}" differs from its bookmarked heading "{target_text}".'))
                if not entry.number or target_number != entry.number:
                    continue
        matches = anchored or precise or compatible
        if len(matches) == 1:
            proposals[matches[0]].append(entry)
        elif matches:
            blocked.update(matches)
            findings.append(("toc_heading_ambiguous",
                             f'Original TOC entry "{entry.title}" matches multiple body paragraphs.'))
        else:
            blocked.update(choices)
            findings.append(("toc_heading_missing",
                             f'No confident body heading was found for original TOC entry "{entry.title}".'))

    levels = {}
    matched = 0
    for paragraph, entries in proposals.items():
        choices = {entry.level for entry in entries}
        if len(entries) > 1:
            findings.append(("source_toc_duplicate",
                             f'Multiple original TOC entries point to "{candidates[paragraph][0]}".'))
        if len(choices) > 1:
            blocked.add(paragraph)
            findings.append(("toc_level_conflict",
                             f'Original TOC entries disagree on the level of "{candidates[paragraph][0]}".'))
        elif paragraph not in blocked:
            levels[paragraph] = f"Heading{choices.pop()}"
            matched += 1

    # When a readable source TOC exists, it is the authority for which body
    # paragraphs are headings. Do not promote additional paragraphs merely
    # because their text looks like a heading; that makes the generated TOC
    # grow beyond the author's original structure.
    if toc.entries:
        for paragraph, (text, _number, _explicit) in candidates.items():
            if text.casefold().rstrip(":").strip() == "suggested resources for further reference":
                levels[paragraph] = "Heading1"
        return HeadingPlan(levels, findings, matched)

    for paragraph, (text, number, explicit) in candidates.items():
        if paragraph in blocked or paragraph in levels:
            continue
        inferred = expected_heading_style(text)
        if explicit:
            if text.casefold() == "references":
                continue
            levels[paragraph] = inferred or f"Heading{explicit}"
        elif inferred and text.casefold().rstrip(":").strip() == "resources for further reference":
            levels[paragraph] = inferred
        elif inferred and len(number) >= 2 and not _prose(text) and not text.endswith((".", ";")):
            levels[paragraph] = inferred
        elif inferred and (not _prose(text) or len(number) >= 2):
            findings.append(("heading_uncertain", f'Review whether "{text}" is a heading.'))

    # A run of unstyled numbered peers can be a manually typed list. Nested
    # adjacent titles, as in a chapter heading followed by its first section,
    # still qualify as structural evidence.
    flow = [p for p in flow_paragraphs(body, toc.nodes)
            if paragraph_text(p).strip() or p.find(".//" + qn("drawing")) is not None]
    number_counts = Counter(number for _, number, _ in candidates.values() if len(number) >= 2)
    for index, paragraph in enumerate(flow):
        if paragraph not in levels or paragraph in proposals:
            continue
        text, number, explicit = candidates[paragraph]
        if explicit or len(number) < 2:
            continue
        neighbors = flow[max(0, index - 1):index] + flow[index + 1:index + 2]
        peer = any(other in candidates and len(candidates[other][1]) == len(number)
                   and candidates[other][1][:-1] == number[:-1] and not candidates[other][2]
                   and other not in proposals for other in neighbors)
        following = flow[index + 1] if index + 1 < len(flow) else None
        next_text, next_number, _ = candidates.get(following, ("", (), None))
        parent = any(other in candidates and candidates[other][1] == number[:-1]
                     for other in neighbors if other in levels)
        child = next_number[:-1] == number
        body_follows = bool(next_text and not next_number and following not in levels)
        layout_hint = paragraph.find(qn("pPr") + "/" + qn("keepNext"))
        has_layout_hint = layout_hint is not None and layout_hint.get(qn("val"), "1") not in {"0", "false", "off"}
        if number_counts[number] > 1 or peer or not (parent or child or body_follows or has_layout_hint):
            del levels[paragraph]
            findings.append(("heading_uncertain", f'Review whether "{text}" is a heading or a numbered item.'))

    if toc.nodes and not toc.entries:
        findings.append(("source_toc_empty", "The original TOC had no readable entries. Heading detection used body structure."))
    return HeadingPlan(levels, findings, matched)

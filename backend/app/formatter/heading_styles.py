"""Shared WordprocessingML heading style and numbering helpers."""

from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def qn(tag: str) -> str:
    return "{" + W_NS + "}" + tag


# Characters commonly copied from web pages/PDFs that are invisible but can
# prevent a regular expression from matching at the start of a paragraph.
_INVISIBLE_RE = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f"
    "\u200b\u200c\u200d\u2060\ufeff]"
)
_SPACE_RE = re.compile(r"[\s\u00a0\u202f]+")

# Outline numbering must contain at least two components here (for example,
# 12.1 or 12.1.3).  Spaces around dots are accepted because Word documents
# assembled from copied content sometimes contain them.
_OUTLINE_RE = re.compile(
    r"^(?P<number>\d{1,3}(?:\s*\.\s*\d{1,3})+)"
    r"(?:\s*[.)])?"
    r"(?=\s|[:\-\u2013\u2014]|$)"
)

# A single manual number is allowed only up to three digits.  This prevents a
# year-like title such as "2026 Report" from being promoted accidentally.
_SINGLE_LEVEL_RE = re.compile(
    r"^(?P<number>\d{1,3})(?:\s*[.)])?"
    r"(?=\s|[:\-\u2013\u2014]|$)"
)

_UNIT_RE = re.compile(
    r"^(?:unit|chapter|module|section)\s+\d{1,3}\b",
    re.IGNORECASE,
)

# Direct paragraph properties that otherwise override the template's heading
# spacing, alignment and outline settings.
_PARAGRAPH_OVERRIDES = {
    "spacing",
    "jc",
    "ind",
    "pBdr",
    "shd",
    "tabs",
    "contextualSpacing",
    "keepNext",
    "keepLines",
    "pageBreakBefore",
    "widowControl",
    "outlineLvl",
}

# Direct character formatting and linked Heading character styles can make a
# corrected Heading 2 paragraph still look partly like Heading 1.  Remove only
# visual properties; language, fields, proofing and other semantic properties
# remain untouched.
_RUN_OVERRIDES = {
    "rFonts",
    "b",
    "bCs",
    "i",
    "iCs",
    "caps",
    "smallCaps",
    "strike",
    "dstrike",
    "color",
    "sz",
    "szCs",
    "u",
    "vertAlign",
    "position",
    "spacing",
    "w",
    "kern",
    "highlight",
    "shd",
    "effect",
    "outline",
    "shadow",
    "emboss",
    "imprint",
}


def normalise_heading_text(text: str) -> str:
    """Return a matching-friendly version without altering document content."""
    text = unicodedata.normalize("NFKC", text or "")
    text = _INVISIBLE_RE.sub("", text)
    text = _SPACE_RE.sub(" ", text)
    return text.strip()


def expected_heading_style(text: str) -> str | None:
    """Infer Heading1-3 from a visible manual heading number.

    More deeply nested headings are deliberately capped at Heading 3 because
    the formatter's document template uses three principal numbered levels.
    """
    clean = normalise_heading_text(text)
    if not clean:
        return None

    lowered = clean.casefold()

    # This recurring end-of-document section must always use the main
    # Heading 1 style, even though it is unnumbered. Accept an optional final
    # colon so minor authoring differences do not affect the result.
    if lowered.rstrip(":").strip() in {
        "resources for further reference",
        "suggested resources for further reference",
    }:
        return "Heading1"

    if lowered in {"references", "table of contents"}:
        return None

    # Missing numbered-image placeholders must remain ordinary body text so
    # they are visible to the validation workflow rather than styled as Unit
    # headings.
    if re.search(r"\bimage\s+\d+\s*$", clean, re.IGNORECASE):
        return None

    if _UNIT_RE.match(clean):
        return "Heading1"

    match = _OUTLINE_RE.match(clean)
    if match:
        number = re.sub(r"\s+", "", match.group("number"))
        depth = number.count(".") + 1
        # Two-component headings such as 4.1 are main headings in the SLC
        # source documents and must therefore use Heading 1. Each additional
        # component moves down one level, capped at Heading 3.
        mapped_level = max(1, depth - 1)
        return f"Heading{min(mapped_level, 3)}"

    match = _SINGLE_LEVEL_RE.match(clean)
    if match:
        # Require actual title text after the number/separator.  A paragraph
        # containing only a number is more likely to be a list item or data.
        remainder = clean[match.end():].lstrip(" :-\u2013\u2014")
        if remainder:
            return "Heading1"

    return None


def _ensure_ppr(paragraph: ET.Element) -> ET.Element:
    ppr = paragraph.find(qn("pPr"))
    if ppr is None:
        ppr = ET.Element(qn("pPr"))
        paragraph.insert(0, ppr)
    return ppr


def _set_style(ppr: ET.Element, style_name: str) -> None:
    style = ppr.find(qn("pStyle"))
    if style is None:
        style = ET.Element(qn("pStyle"))
        ppr.insert(0, style)
    style.set(qn("val"), style_name)


def _remove_children_by_local_name(
    parent: ET.Element | None,
    names: set[str],
) -> None:
    if parent is None:
        return
    for child in list(parent):
        local_name = child.tag.rsplit("}", 1)[-1]
        if local_name in names:
            parent.remove(child)


def _clear_conflicting_formatting(
    paragraph: ET.Element, ppr: ET.Element, *, preserve_numbering: bool
) -> None:
    _remove_children_by_local_name(ppr, _PARAGRAPH_OVERRIDES)

    # Formatting the source keeps real heading numbering. The manual editor
    # can also convert a list item to a heading and removes list numbering.
    num_pr = ppr.find(qn("numPr"))
    if num_pr is not None and not preserve_numbering:
        ppr.remove(num_pr)

    paragraph_run_properties = ppr.find(qn("rPr"))
    _remove_children_by_local_name(paragraph_run_properties, _RUN_OVERRIDES)

    for run_properties in paragraph.iter(qn("rPr")):
        character_style = run_properties.find(qn("rStyle"))
        if character_style is not None:
            value = character_style.get(qn("val"), "")
            if value.startswith("Heading"):
                run_properties.remove(character_style)
        _remove_children_by_local_name(run_properties, _RUN_OVERRIDES)


def apply_heading_style(
    paragraph: ET.Element, style_name: str = "Heading1", *, preserve_numbering: bool = False
) -> None:
    """Apply a template heading style and remove direct formatting that masks it.

    This is used by the lightweight document editor so that choosing Heading 1
    produces the same visual result as headings created by the main formatter.
    """
    if style_name not in {"Heading1", "Heading2", "Heading3"}:
        raise ValueError(f"Unsupported heading style: {style_name}")

    ppr = _ensure_ppr(paragraph)
    _set_style(ppr, style_name)
    _clear_conflicting_formatting(paragraph, ppr, preserve_numbering=preserve_numbering)


def demote_heading_style(paragraph: ET.Element) -> None:
    """Remove TOC semantics but keep a visible subheading with its next paragraph."""
    ppr = _ensure_ppr(paragraph)
    _set_style(ppr, "Normal")
    _remove_children_by_local_name(ppr, {"outlineLvl"})
    keep_next = ppr.find(qn("keepNext"))
    if keep_next is None:
        keep_next = ET.Element(qn("keepNext"))
        ppr.insert(1, keep_next)
    keep_next.set(qn("val"), "1")


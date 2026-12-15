from pathlib import Path
from xml.etree import ElementTree as ET

from app.formatter.heading_styles import qn
from app.formatter.source_numbering import convert_manual_numbered_lists


def paragraph(text, style=None):
    node = ET.Element(qn("p"))
    if style:
        ET.SubElement(ET.SubElement(node, qn("pPr")), qn("pStyle"), {qn("val"): style})
    ET.SubElement(ET.SubElement(node, qn("r")), qn("t")).text = text
    return node


def test_consecutive_manual_lists_restart_and_preserve_other_text(tmp_path: Path):
    path = tmp_path / "numbering.xml"
    ET.ElementTree(ET.Element(qn("numbering"))).write(path)
    body = ET.Element(qn("body"))
    body.extend([paragraph("1. First step"), paragraph("2. Second step"),
                 paragraph("Some ordinary content."), paragraph("1) New first"),
                 paragraph("2) New second"), paragraph("1. Section title", "Heading1")])

    assert convert_manual_numbered_lists(body, path) == 4
    assert ["".join(t.text or "" for t in p.iter(qn("t"))) for p in body] == [
        "First step", "Second step", "Some ordinary content.", "New first", "New second", "1. Section title"]
    ids = [p.find("./" + qn("pPr") + "/" + qn("numPr") + "/" + qn("numId")) for p in body]
    assert ids[0].get(qn("val")) == ids[1].get(qn("val"))
    assert ids[3].get(qn("val")) == ids[4].get(qn("val"))
    assert ids[0].get(qn("val")) != ids[3].get(qn("val"))
    assert ids[2] is None and ids[5] is None

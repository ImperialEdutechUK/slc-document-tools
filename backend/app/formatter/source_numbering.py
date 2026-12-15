"""Preserve the source's Word list definitions alongside the SLC template."""

from copy import deepcopy
import re
import xml.etree.ElementTree as ET

from .heading_styles import qn


def transplant_source_numbering(source, template_path, body, styles):
    if source is None:
        return
    template = ET.parse(template_path)
    target = template.getroot()
    mappings = {}
    groups = ("numPicBullet", "abstractNum", "num")
    for tag in groups:
        attr = qn(tag + "Id")
        nodes = [node for node in source.findall(qn(tag))
                 if node.get(attr) is not None and (tag != "num" or node.get(attr) != "0")]
        if not nodes:
            continue
        used = [int(node.get(attr)) for node in target.findall(qn(tag))
                if (node.get(attr) or "").isdecimal()]
        start = max(used, default=0) + 1
        mappings[tag] = {node.get(attr): str(start + index)
                         for index, node in enumerate(nodes)}
        following = {qn(name) for name in groups[groups.index(tag) + 1:]}
        following.add(qn("numIdMacAtCleanup"))
        position = next((index for index, child in enumerate(target) if child.tag in following),
                        len(target))
        for node in nodes:
            imported = deepcopy(node)
            imported.set(attr, mappings[tag][node.get(attr)])
            for reference, group in (("lvlPicBulletId", "numPicBullet"), ("abstractNumId", "abstractNum")):
                for child in imported.iter(qn(reference)):
                    value = child.get(qn("val"))
                    if value in mappings.get(group, {}):
                        child.set(qn("val"), mappings[group][value])
            target.insert(position, imported)
            position += 1

    ids = mappings.get("num", {})
    for paragraph in body.iter(qn("p")):
        original = styles.numbering(paragraph)
        if original is None:
            continue
        number = original.find(qn("numId"))
        if number is None or number.get(qn("val")) not in ids:
            continue
        props = paragraph.find(qn("pPr"))
        if props is None:
            props = ET.Element(qn("pPr"))
            paragraph.insert(0, props)
        numbering = props.find(qn("numPr"))
        if numbering is None:
            numbering = deepcopy(original)
            # numPr precedes borders, tabs, spacing, alignment and run properties.
            index = max((i + 1 for i, node in enumerate(props)
                         if node.tag in {qn("pStyle"), qn("keepNext"), qn("keepLines"),
                                         qn("pageBreakBefore"), qn("widowControl")}), default=0)
            props.insert(index, numbering)
        num_id = numbering.find(qn("numId"))
        num_id.set(qn("val"), ids[num_id.get(qn("val"))])
    template.write(template_path, encoding="UTF-8", xml_declaration=True)


def convert_manual_numbered_lists(body, numbering_path):
    """Convert unambiguous consecutive `1.`, `2.` body lists to Word numbering.

    Each run receives its own numId, so numbering restarts at one. Headings,
    tables and existing Word lists remain untouched.
    """
    groups = []
    run = []
    marker = re.compile(r"^\s*(\d{1,2})[.)]\s+(.+)$")

    def flush():
        if len(run) >= 2:
            groups.append(list(run))
        run.clear()

    for paragraph in list(body):
        if paragraph.tag != qn("p"):
            flush()
            continue
        props = paragraph.find(qn("pPr"))
        style = props.find(qn("pStyle")) if props is not None else None
        if (props is not None and props.find(qn("numPr")) is not None
                or style is not None and (style.get(qn("val"), "").startswith("Heading")
                                          or style.get(qn("val"), "").startswith("TOC"))):
            flush()
            continue
        nodes = list(paragraph.iter(qn("t")))
        first = next((node for node in nodes if (node.text or "").strip()), None)
        match = marker.match(first.text or "") if first is not None else None
        if not match:
            flush()
            continue
        number = int(match.group(1))
        if number == 1:
            flush()
        elif number != len(run) + 1:
            flush()
            continue
        run.append((paragraph, first, match))
    flush()
    if not groups:
        return 0

    tree = ET.parse(numbering_path)
    root = tree.getroot()
    abstract_ids = [int(node.get(qn("abstractNumId"))) for node in root.findall(qn("abstractNum"))
                    if (node.get(qn("abstractNumId")) or "").isdecimal()]
    number_ids = [int(node.get(qn("numId"))) for node in root.findall(qn("num"))
                  if (node.get(qn("numId")) or "").isdecimal()]
    abstract_id = max(abstract_ids, default=0) + 1
    next_number_id = max(number_ids, default=0) + 1

    abstract = ET.Element(qn("abstractNum"), {qn("abstractNumId"): str(abstract_id)})
    ET.SubElement(abstract, qn("multiLevelType"), {qn("val"): "singleLevel"})
    level = ET.SubElement(abstract, qn("lvl"), {qn("ilvl"): "0"})
    ET.SubElement(level, qn("start"), {qn("val"): "1"})
    ET.SubElement(level, qn("numFmt"), {qn("val"): "decimal"})
    ET.SubElement(level, qn("lvlText"), {qn("val"): "%1."})
    ET.SubElement(level, qn("lvlJc"), {qn("val"): "left"})
    indent = ET.SubElement(ET.SubElement(level, qn("pPr")), qn("ind"))
    indent.set(qn("left"), "720")
    indent.set(qn("hanging"), "360")
    first_num = next((index for index, child in enumerate(root) if child.tag == qn("num")), len(root))
    root.insert(first_num, abstract)

    converted = 0
    for group in groups:
        number_id = next_number_id
        next_number_id += 1
        number = ET.SubElement(root, qn("num"), {qn("numId"): str(number_id)})
        ET.SubElement(number, qn("abstractNumId"), {qn("val"): str(abstract_id)})
        for paragraph, first, match in group:
            first.text = match.group(2)
            props = paragraph.find(qn("pPr"))
            if props is None:
                props = ET.Element(qn("pPr"))
                paragraph.insert(0, props)
            num_props = ET.Element(qn("numPr"))
            ET.SubElement(num_props, qn("ilvl"), {qn("val"): "0"})
            ET.SubElement(num_props, qn("numId"), {qn("val"): str(number_id)})
            position = max((i + 1 for i, child in enumerate(props)
                            if child.tag in {qn("pStyle"), qn("keepNext"), qn("keepLines"),
                                             qn("pageBreakBefore"), qn("widowControl")}), default=0)
            props.insert(position, num_props)
            converted += 1
    tree.write(numbering_path, encoding="UTF-8", xml_declaration=True)
    return converted

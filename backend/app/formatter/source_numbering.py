"""Preserve the source's Word list definitions alongside the SLC template."""

from copy import deepcopy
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

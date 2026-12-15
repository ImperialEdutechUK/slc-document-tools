"""Conservative, source-aware QA for the formatter. No academic rewriting.

Rendered checks are optional and fail visibly when the rendering environment is
unavailable. Agent repairs are limited to guarded heading/empty-paragraph fixes and TOC updates;
all uncertain issues are surfaced for review. The original document is never overwritten.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import os
import posixpath
import re
import zipfile
from pathlib import Path

import fitz
from lxml import etree as ET

from ..formatter.details_page import details_cover_images, detect_details_page
from ..formatter.heading_detection import (
    HEADING_STYLES, SourceStyles, extract_source_toc, flow_paragraphs,
    paragraph_text as heading_text, plan_headings,
)
from ..formatter.heading_styles import expected_heading_style
from ..formatter.simple_editing import check_page_spacing, regenerate_toc
from .word_to_pdf import convert_word_files
from .course_image_relevance import RelevanceContext, metadata_decision
from .course_image_vision import OpenRouterVision
from .course_visual_context import _domain

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
V = '{urn:schemas-microsoft-com:vml}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
WP = '{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}'
MODES = {'structural', 'full', 'agent'}
MAX_FINDINGS = 500


def parse(data):
    return ET.fromstring(data, parser=ET.XMLParser(resolve_entities=False, no_network=True))


def style(p):
    node = p.find(W+'pPr/'+W+'pStyle')
    return node.get(W+'val', '') if node is not None else ''


def norm(text):
    # Whitespace normalisation only; do not silently change scientific symbols,
    # punctuation, case, or numbers.
    return ' '.join((text or '').split())


def text(p):
    return norm(''.join((n.text or '') if n.tag in {W+'t',M+'t'} else ' ' for n in p.iter()
                        if n.tag in {W+'t',M+'t',W+'tab',W+'br',W+'cr'}
                        and not any(a.tag == W+'txbxContent' for a in n.iterancestors())))


def excluded(p):
    if style(p).lower().startswith('toc') or text(p).casefold() == 'table of contents':
        return True
    for node in p.iterancestors():
        if node.tag == W+'txbxContent':
            return True
        if node.tag == W+'sdt':
            props = node.find(W+'sdtPr')
            if props is not None and any('table of contents' in str(v).casefold()
                                        for item in props.iter() for v in item.attrib.values()):
                return True
    if any(re.search(r'\bTOC\b', t.text or '') for t in p.iter(W+'instrText')):
        return True
    return text(p) == 'The table of contents will update automatically when opened in Microsoft Word.'


def teaching_paragraphs(root, toc=None):
    body = root.find(W+'body')
    if body is None:
        raise ValueError('Missing Word document body')
    toc = toc if toc is not None else extract_source_toc(body)
    return [p for p in body.iter(W+'p') if not excluded(p) and p not in toc.nodes
            and not any(ancestor in toc.nodes for ancestor in p.iterancestors())]


def document_profile(root, toc=None):
    return [(text(p), style(p), any(a.tag == W+'tc' for a in p.iterancestors()))
            for p in teaching_paragraphs(root, toc) if text(p)]


def profile(payload):
    with zipfile.ZipFile(BytesIO(payload)) as z:
        return document_profile(parse(z.read('word/document.xml')))


def original_heading_plan(payload):
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        root = parse(archive.read('word/document.xml'))
        body = root.find(W+'body')
        if body is None:
            raise ValueError('Missing original Word document body')
        styles = parse(archive.read('word/styles.xml')) if 'word/styles.xml' in archive.namelist() else None
        numbering = parse(archive.read('word/numbering.xml')) if 'word/numbering.xml' in archive.namelist() else None
        toc = extract_source_toc(body)
        details_page = detect_details_page(body, toc)
        removed_text = Counter()
        if details_page.status == 'identified':
            removed_nodes = set(details_page.nodes)
            for p in teaching_paragraphs(root, toc):
                if p in removed_nodes or any(a in removed_nodes for a in p.iterancestors()):
                    if value := text(p):
                        removed_text[(value, any(a.tag == W+'tc' for a in p.iterancestors()))] += 1
            details_page.remove_from(body)
        plan = plan_headings(body, toc, SourceStyles(styles, numbering))
        return document_profile(root, toc), body, toc, plan, details_page, removed_text


def source_expectations(root, source, add=None):
    if source is None:
        return {}
    _, body, toc, plan, _, _ = source
    original = defaultdict(list)
    current = defaultdict(list)
    for paragraph in flow_paragraphs(body, toc.nodes):
        original[norm(heading_text(paragraph))].append((plan.levels.get(paragraph), style(paragraph)))
    for paragraph in body_heading_flow(root):
        current[norm(heading_text(paragraph))].append(paragraph)

    expected = {}
    for title, levels in original.items():
        if not title:
            continue
        paragraphs = current.get(title, [])
        if len(paragraphs) == len(levels):
            for paragraph, (level, source_style) in zip(paragraphs, levels):
                if level:
                    expected[paragraph] = level
                elif add and style(paragraph) in HEADING_STYLES and style(paragraph) != source_style:
                    add('headings', 'review', 'heading_unconfirmed',
                        f'Formatted heading "{title}" has no confident heading match in the original.')
        elif not add or not any(level for level, _ in levels):
            continue
        elif not paragraphs:
            add('headings', 'review', 'source_heading_missing',
                f'Source heading "{title}" is missing from the formatted body or its text has changed.')
        elif add:
            add('headings', 'review', 'source_heading_ambiguous',
                f'The number of occurrences of "{title}" changed. Review its heading style manually.')
    return expected


def auxiliary_content(payload, root=None):
    """Keep note/text-box content and referenced artwork visible to QA.

    Source covers may also contain these objects, so a removed object is a
    review item, not an automatic assertion of academic loss.
    """
    result=Counter()
    with zipfile.ZipFile(BytesIO(payload)) as z:
        if root is None:
            root=parse(z.read('word/document.xml'))
        for box in root.iter(W+'txbxContent'):
            value=norm(' '.join(''.join(n.text or '' for n in p.iter(W+'t')) for p in box.iter(W+'p')))
            if value:
                result[('text box',value)]+=1
        for part in ('word/footnotes.xml','word/endnotes.xml'):
            if part not in z.namelist():
                continue
            for p in parse(z.read(part)).iter(W+'p'):
                value=text(p)
                if value:
                    result[(part.split('/')[-1],value)]+=1
        rels={}
        if 'word/_rels/document.xml.rels' in z.namelist():
            rels={r.get('Id'):r.get('Target','') for r in parse(z.read('word/_rels/document.xml.rels')) if r.get('TargetMode')!='External'}
        for n in list(root.iter(A+'blip'))+list(root.iter(V+'imagedata')):
            rid=n.get(R+'embed') or n.get(R+'id')
            target=rels.get(rid,'')
            location=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('word',target))
            if target and location in z.namelist():
                result[('embedded image',sha256(z.read(location)).hexdigest())]+=1
    return result


def protected_signature(payload):
    # No style IDs: a formatting repair may change only style/layout and TOC.
    return ([(t,table) for t,_,table in profile(payload)],auxiliary_content(payload))


def replace_document_xml(payload, root):
    out=BytesIO()
    with zipfile.ZipFile(BytesIO(payload)) as src, zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info,ET.tostring(root,encoding='UTF-8',xml_declaration=True) if info.filename=='word/document.xml' else src.read(info))
    return out.getvalue()


def guarded_structural_repairs(payload, source):
    """Only unambiguous heading and consecutive empty paragraph fixes.

    Never delete a paragraph with a field, section break, bookmark, drawing,
    annotation, hyperlink, revision, or visible content. Do not touch the
    branded cover or TOC. All protected body content must still match.
    """
    with zipfile.ZipFile(BytesIO(payload)) as z:
        root=parse(z.read('word/document.xml'))
    body=root.find(W+'body')
    if body is None or not any(style(p).casefold()=='tocheading' for p in body.iter(W+'p')):
        return payload,[]
    repairs=[]; changed=0; removed=0
    teaching=after_toc(root)
    for p, expected in source_expectations(root, source).items():
        if style(p) == expected:
            continue
        ppr=p.find(W+'pPr')
        if ppr is None:
            ppr=ET.Element(W+'pPr'); p.insert(0,ppr)
        node=ppr.find(W+'pStyle')
        if node is None:
            node=ET.Element(W+'pStyle');ppr.insert(0,node)
        node.set(W+'val',expected)
        # Preserve source numbering while clearing an overriding outline level.
        for el in ppr.findall(W+'outlineLvl'):
            ppr.remove(el)
        changed+=1
    # Remove repeated entirely empty *unformatted* paragraphs only. A lone
    # blank may be intentional, and the TOC page break must remain unchanged.
    prior=False; teaching_set=set(teaching)
    for p in list(body):
        blank=(p in teaching_set and p.tag==W+'p' and not text(p) and
               all(n.tag in {W+'p',W+'r',W+'rPr',W+'rFonts',W+'t',W+'proofErr'} for n in p.iter()))
        if blank and prior:
            body.remove(p);removed+=1
        prior=blank
    if not changed and not removed:
        return payload,[]
    candidate=replace_document_xml(payload,root)
    if protected_signature(candidate)!=protected_signature(payload):
        raise ValueError('Proposed formatting repair changed protected content.')
    if changed: repairs.append(f'Corrected {changed} unambiguous heading style(s).')
    if removed: repairs.append(f'Removed {removed} consecutive empty body paragraph(s).')
    return candidate,repairs


def fingerprint(payload):
    return sha256(payload).hexdigest()


def cached_toc(root):
    entries = []
    for p in root.iter(W+'p'):
        if not re.fullmatch(r'TOC[123]', style(p), flags=re.I):
            continue
        # The formatter writes a heading hyperlink, then a tab and numeric run.
        h = p.find(W+'hyperlink')
        nodes = list(p.iter(W+'t'))
        if h is None or len(nodes) < 2 or not (nodes[-1].text or '').strip().isdigit():
            continue
        title = text(h)
        if title:
            entries.append((title, int(nodes[-1].text), nodes[-1]))
    return entries


def rendered_layout(pdf, entries, add):
    """Check actual rendered pages and printed footer numbers, not estimates."""
    with fitz.open(stream=pdf, filetype='pdf') as doc:
        pages = []
        outline = doc.get_toc()
        titles={title for title,_,_ in entries}
        first_content=min((p for _,title,p in outline if norm(title) in titles and p>1),default=None)
        for i, page in enumerate(doc):
            body_rect = fitz.Rect(0, page.rect.height*0.04, page.rect.width, page.rect.height*0.89)
            footer = norm(page.get_text(clip=fitz.Rect(0, page.rect.height*0.89, page.rect.width, page.rect.height)))
            footer_matches = re.findall(r'\b(\d+)\s*\|\s*Page\b|\bPage\s+(\d+)\b', footer, re.I)
            page_numbers = {int(a or b) for a,b in footer_matches}
            printed = next(iter(page_numbers)) if len(page_numbers)==1 else None
            body = norm(page.get_text(clip=body_rect))
            boxes = []
            for b in page.get_text('blocks'):
                rect = fitz.Rect(b[:4]) & body_rect
                if not rect.is_empty and len(b)>4 and (str(b[4]).strip() or (len(b)>6 and b[6]==1)):
                    boxes.append(rect)
            for image in page.get_image_info():
                rect = fitz.Rect(image['bbox']) & body_rect
                if not rect.is_empty:
                    boxes.append(rect)
            # Ignore the branded cover. Vector diagrams should not be called blank.
            if i > 0:
                for draw in page.get_drawings():
                    rect = draw['rect'] & body_rect
                    if not rect.is_empty and rect.get_area() > 25:
                        boxes.append(rect)
                if not body and not boxes:
                    add('layout', 'review', 'blank_page', f'Rendered page {i+1} has no detected body text or artwork.', page=i+1)
                elif boxes and 'Table of Contents' not in body and (first_content is None or i+1>=first_content):
                    top = min(r.y0 for r in boxes); bottom = max(r.y1 for r in boxes)
                    if bottom-top < body_rect.height*0.32:
                        add('layout','review','sparse_page', f'Rendered teaching page {i+1} uses less than 32% of the body height; check whether white space is intentional.', page=i+1)
                    else:
                        intervals=sorted((r.y0,r.y1) for r in boxes)
                        end=intervals[0][1]; max_gap=0
                        for start,stop in intervals[1:]:
                            max_gap=max(max_gap,start-end);end=max(end,stop)
                        if max_gap>body_rect.height*0.40:
                            add('layout','review','large_gap',f'Rendered teaching page {i+1} contains a large internal vertical gap; inspect page layout.',page=i+1)
            pages.append((body, printed))
        # PDF outline destinations are preferred, but require visible text on the
        # destination page. Otherwise require a unique body-text match. Never
        # infer printed numbers from physical page offsets.
        mapping = {}
        title_counts = Counter(title for title,_,_ in entries)
        title_occurrences = Counter()
        for title, cached, _ in entries:
            occurrence = title_occurrences[title]
            title_occurrences[title] += 1
            key = title if title_counts[title] == 1 else (title, occurrence)
            outline_targets = [p for _,t,p in outline if norm(t)==title and 1<=p<=len(pages) and title in pages[p-1][0]]
            if title_counts[title] > 1 and len(outline_targets) == title_counts[title]:
                targets = {outline_targets[occurrence]}
            else:
                targets = set(outline_targets)
                if len(targets)!=1 and title_counts[title] == 1:
                    targets = {i+1 for i,(body,_) in enumerate(pages) if i>0 and title in body
                               and 'Table of Contents' not in body and not re.search(r'\.{4,}\s*\d+',body)}
            if len(targets)!=1:
                add('toc','unverified','heading_location', f'Could not locate a unique rendered destination for {title[:150]}.')
                continue
            page = next(iter(targets)); printed = pages[page-1][1]
            if printed is None:
                add('toc','unverified','footer_number',f'Printed page number could not be read for {title[:150]} (physical page {page}).',page=page)
                continue
            mapping[key] = printed
            if cached != printed:
                add('toc','review','page_mismatch', f'{title[:150]}: cached TOC page {cached}, rendered footer page {printed}.', page=page)
            # Ensure the actual PDF's TOC also shows this number. It may have
            # been recalculated during export, so check separately from DOCX.
            toc_candidates = [body for i,(body,_) in enumerate(pages) if i+1<page and i>0 and title in body]
            if not any(re.search(re.escape(title)+r'\s*[.\u2026\s]*'+str(printed)+r'(?!\d)', b) for b in toc_candidates):
                add('toc','unverified','pdf_toc_entry',f'Could not confirm the printed PDF TOC entry for {title[:150]}.')
        return len(pages), mapping


def patch_toc(payload, mapping):
    with zipfile.ZipFile(BytesIO(payload)) as src:
        root = parse(src.read('word/document.xml'))
        changed = 0
        entries = cached_toc(root)
        title_counts = Counter(title for title,_,_ in entries)
        title_occurrences = Counter()
        for title, number, node in entries:
            occurrence = title_occurrences[title]
            title_occurrences[title] += 1
            key = title if title_counts[title] == 1 else (title, occurrence)
            if key in mapping and mapping[key] != number:
                node.text = str(mapping[key]); changed += 1
        if not changed:
            return payload, 0
        return replace_document_xml(payload,root), changed


def source_image_contexts(source):
    if source is None:
        return {}
    contexts={}
    with zipfile.ZipFile(BytesIO(source)) as z:
        root=parse(z.read('word/document.xml'))
        if 'word/_rels/document.xml.rels' not in z.namelist():
            return contexts
        rels={r.get('Id'):r.get('Target','') for r in parse(z.read('word/_rels/document.xml.rels')) if r.get('TargetMode')!='External'}
        heading=''
        for p in teaching_paragraphs(root):
            t=text(p)
            if t and (style(p).lower().startswith('heading') or expected_heading_style(t)):
                heading=t
            if not heading:
                continue
            for node in list(p.iter(A+'blip'))+list(p.iter(V+'imagedata')):
                rid=node.get(R+'embed') or node.get(R+'id')
                target=rels.get(rid,'')
                location=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('word',target))
                if target and location in z.namelist():
                    contexts.setdefault(fingerprint(z.read(location)),set()).add(heading)
    return contexts


def image_checks(z, paragraphs, course, vision, add, original_contexts=None):
    relationships = {}
    if 'word/_rels/document.xml.rels' in z.namelist():
        for rel in parse(z.read('word/_rels/document.xml.rels')):
            relationships[rel.get('Id')] = (rel.get('Target',''), rel.get('TargetMode',''))
    seen = Counter(); count = 0; verified = 0; heading = ''; excerpt = ''; no_context = 0; metadata_checked=0; positions=[]
    key = os.getenv('OPENROUTER_API_KEY','').strip()
    model = os.getenv('OPENROUTER_VISION_MODEL','').strip()
    checker = OpenRouterVision(key,model) if vision and key and model else None
    if vision and checker is None:
        add('images','unverified','vision_config','Visual verification requested but OpenRouter key/model is missing.')
    for p in paragraphs:
        # Generated cover image is in a paragraph preceding TOC, usually with
        # a floating anchor. Only teaching material after the TOC is passed in.
        t = text(p)
        if style(p) in {'Heading1','Heading2','Heading3'}:
            heading=t; excerpt=''
        elif t:
            excerpt=t
        for node in list(p.iter(A+'blip')) + list(p.iter(V+'imagedata')):
            if any(a.tag == W+'txbxContent' for a in node.iterancestors()):
                continue
            rid = node.get(R+'embed') or node.get(R+'link') or node.get(R+'id')
            if not rid:
                continue
            count += 1
            target, mode = relationships.get(rid, ('',''))
            location = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('word',target))
            if mode=='External' or location not in z.namelist() or not target:
                add('images','error','broken_image',f'Image {count}: missing or external embedded image relationship ({rid}).')
                continue
            data = z.read(location); digest = fingerprint(data); seen[digest]+=1
            record={'number':count,'heading':heading,'metadata':'unavailable','visual':'not_checked'}
            positions.append(record)
            if heading and (original_contexts or {}).get(digest) and heading not in original_contexts[digest]:
                add('images','review','changed_image_heading',f'Image {count} is now under {heading[:100]}, rather than its original teaching heading; verify placement.')
            if seen[digest]>1:
                add('images','review','repeated_image',f'Image {count} repeats artwork already used; verify this is intentional.')
            if not heading:
                no_context+=1
                add('images','review','no_heading',f'Image {count} has no preceding teaching heading; review its placement.')
            context = RelevanceContext(_domain(course,heading,excerpt),course,heading,excerpt or heading,heading,verify_pixels=True)
            # Image metadata is supporting evidence only. Generic Image 1
            # filenames / IDs are not evidence that an illustration is relevant.
            container=next((a for a in node.iterancestors() if a.tag==W+'drawing'),None)
            if container is not None and heading:
                docpr=next(iter(container.iter(WP+'docPr')),None)
                description=norm((docpr.get('descr') or docpr.get('title') or '') if docpr is not None else '')
                description=re.sub(r'\.(?:jpg|jpeg|png|webp|gif|tiff|bmp)$','',description,flags=re.I).replace('_',' ').replace('-',' ')
                if len(re.findall(r'[A-Za-z]{3,}',description))>=3 and not re.fullmatch(r'(?:image|picture|photo|figure)\s*[\d ]*',description,re.I):
                    decision=metadata_decision(description,context);metadata_checked+=1
                    record['metadata']='supporting' if decision.eligible else 'review'
                    if not decision.eligible:
                        add('images','review','weak_metadata',f'Image {count} under {heading[:100]}: {decision.reason}. Metadata is not pixel-level evidence.')
            if checker and count<=20 and heading:
                decision = checker.check(data,context)
                record['visual']='accepted' if decision.eligible else 'review'
                if decision.eligible:
                    verified+=1
                else:
                    add('images','review','visual_relevance',f'Image {count} under {heading[:100]}: {decision.reason} (model confidence {decision.score}/100).')
    if count and not checker:
        add('images','unverified','visual_not_checked',f'{count} image reference(s) inspected structurally; semantic relevance has not been verified.')
    if checker and no_context:
        add('images','unverified','vision_no_context',f'{no_context} image reference(s) have no teaching heading for visual verification.')
    if checker and count>20:
        add('images','unverified','vision_cap','Visual verification is capped at 20 image references per chapter; remaining images need review.')
    return {'references':count,'visually_accepted':verified,'metadata_checked':metadata_checked,'without_heading':no_context,'positions':positions[:MAX_FINDINGS]}


def after_toc(root):
    body = root.find(W+'body')
    children = list(body)
    toc_indices = [i for i,p in enumerate(children) if p.tag==W+'p' and style(p).lower().startswith('toc')]
    if not toc_indices:
        return teaching_paragraphs(root)
    return [p for el in children[max(toc_indices)+1:] for p in el.iter(W+'p') if not excluded(p)]


def body_heading_flow(root):
    body = root.find(W+'body')
    toc = extract_source_toc(body)
    return flow_paragraphs(body, toc.nodes)


def validate_toc_structure(root, entries, add=None):
    headings = [(p, norm(heading_text(p)), style(p)[-1:]) for p in body_heading_flow(root)
                if style(p) in HEADING_STYLES and norm(heading_text(p))]
    by_anchor = defaultdict(list)
    for paragraph, title, level in headings:
        for bookmark in paragraph.iter(W+'bookmarkStart'):
            by_anchor[bookmark.get(W+'name')].append((paragraph, title, level))

    seen = set()
    order = []
    issues = 0

    def report(code, message):
        nonlocal issues
        issues += 1
        if add:
            add('toc', 'review', code, message)

    for title, _, number_node in entries:
        row = next(number_node.iterancestors(W+'p'))
        link = row.find(W+'hyperlink')
        matches = by_anchor.get(link.get(W+'anchor'), [])
        if len(matches) != 1:
            report('toc_invalid_target', f'TOC entry "{title}" has no unique body heading destination.')
            continue
        paragraph, body_title, level = matches[0]
        if paragraph in seen:
            report('toc_duplicate_entry', f'The TOC links more than once to "{body_title}".')
        seen.add(paragraph)
        order.append(paragraph)
        if title != body_title:
            report('toc_title_mismatch', f'TOC entry "{title}" links to heading "{body_title}".')
        if style(row)[-1:] != level:
            report('toc_level_mismatch', f'TOC entry "{title}" has the wrong level for Heading {level}.')
    for paragraph, title, _ in headings:
        if paragraph not in seen:
            report('toc_missing_entry', f'The TOC has no entry for heading "{title}".')
    expected_order = [p for p, _, _ in headings if p in seen]
    if len(order) == len(expected_order) and order != expected_order:
        report('toc_entry_order', 'The TOC entries are in a different order from the body headings.')
    rows = [p for p in root.iter(W+'p') if re.fullmatch(r'TOC[1-3]', style(p), flags=re.I)]
    if len(entries) != len(rows):
        report('toc_unreadable_entry', 'One or more TOC rows have a missing title, link, or page number.')

    if add:
        for title, count in Counter(title for _, title, _ in headings).items():
            if count > 1:
                add('headings', 'review', 'duplicate_heading_title',
                    f'{count} body headings use the title "{title}". Review whether the repetition is intentional.')
    return len(headings), issues


@dataclass
class QualityResult:
    document: bytes
    report: dict
    pdf: bytes | None = None


def run_quality(payload, source=None, *, mode='structural', course='', vision=False, image_details=None):
    if mode not in MODES:
        raise ValueError('Invalid QA mode')
    findings = []; omitted=0; repairs=[]
    def add(check,severity,code,message,**extra):
        nonlocal omitted
        if len(findings)>=MAX_FINDINGS:
            omitted+=1; return
        findings.append(dict(check=check,severity=severity,code=code,message=message,**extra))
    pdf=None; page_count=None; toc_count=0; verified_toc=0; images={}; source_count=None; missing_count=None; added_count=None
    heading_summary = {}
    details_summary = {'status': 'source_unavailable'}
    try:
        original = original_heading_plan(source) if source is not None else None
        baseline = original[0] if original is not None else None
        if original is not None:
            _, _, toc, heading_plan, details_page, _ = original
            details_summary = dict(status=details_page.status, kind=details_page.kind, fields=details_page.fields)
            if details_page.reason:
                add('front_matter', 'review', 'details_page_uncertain', details_page.reason)
            heading_summary.update(source_toc_entries=len(toc.entries), matched_source_entries=heading_plan.matched)
            for code, message in heading_plan.findings:
                add('headings', 'review', code, message)
        if baseline is None:
            add('content','unverified','source_unavailable','Original source is unavailable; content preservation cannot be verified.')
        # Agent mode refreshes the live TOC structure only when the existing
        # entries no longer agree with headings. Guard body content before use.
        if mode=='agent':
            try:
                payload,structural_repairs=guarded_structural_repairs(payload,original)
                repairs.extend(structural_repairs)
            except Exception as exc:
                add('document','review','structural_repair_failed',f'Structural repair not applied: {str(exc)[:200]}')
            try:
                with zipfile.ZipFile(BytesIO(payload)) as z:
                    root=parse(z.read('word/document.xml'))
                _, toc_issues = validate_toc_structure(root, cached_toc(root))
                if toc_issues:
                    candidate, n = regenerate_toc(payload)
                    if protected_signature(candidate)==protected_signature(payload):
                        payload=candidate; repairs.append(f'Rebuilt live TOC structure ({n} headings).')
                    else:
                        add('toc','review','unsafe_refresh','TOC rebuild would change non-TOC content; original retained.')
            except Exception as exc:
                add('toc','unverified','refresh_failed',f'TOC structure could not be rebuilt: {str(exc)[:200]}')
        with zipfile.ZipFile(BytesIO(payload)) as z:
            root=parse(z.read('word/document.xml'))
            paragraphs=after_toc(root)
            current=document_profile(root)
            if baseline is not None:
                source_count=len(baseline)
                left=Counter((t,table) for t,_,table in baseline); right=Counter((t,table) for t,_,table in current)
                lost=left-right; added=right-left
                # A literal "1. Item" becomes "Item" in document XML when
                # converted to a genuine Word list. Count it as preserved only
                # when the output paragraph really has Word numbering.
                numbered_text = Counter(text(p) for p in teaching_paragraphs(root)
                                        if (props := p.find(W+'pPr')) is not None
                                        and props.find(W+'numPr') is not None)
                for (original_text, in_table), count in list(lost.items()):
                    if in_table:
                        continue
                    manual = re.match(r'^\s*\d{1,2}[.)]\s+(.+)$', original_text)
                    if not manual:
                        continue
                    replacement = manual.group(1)
                    matched = min(count, added[(replacement, False)], numbered_text[replacement])
                    if matched:
                        lost[(original_text, False)] -= matched
                        added[(replacement, False)] -= matched
                        numbered_text[replacement] -= matched
                # The formatter removes only immediately repeated, identical
                # heading paragraphs. Recognise that precise redundancy so
                # content QA does not mistake it for lost teaching material.
                repeated_source = Counter()
                previous_heading = None
                for source_paragraph in original[1]:
                    if source_paragraph.tag != W+'p':
                        previous_heading = None
                        continue
                    source_text = text(source_paragraph)
                    if not source_text:
                        continue
                    source_style = style(source_paragraph)
                    current_heading = (source_style, source_text) if source_style.startswith('Heading') else None
                    if current_heading and current_heading == previous_heading:
                        repeated_source[source_text] += 1
                    previous_heading = current_heading
                for heading, count in repeated_source.items():
                    lost[(heading, False)] -= min(count, lost[(heading, False)], right[(heading, False)])
                lost += Counter(); added += Counter()
                missing_count=sum(lost.values()); added_count=sum(added.values())
                if details_page.status == 'identified':
                    removed_text = original[5]
                    remaining = sum((added & removed_text).values())
                    source_cover_count = sum(details_cover_images(node) for node in details_page.nodes)
                    repeated_cover = source_cover_count and details_cover_images(root) > source_cover_count
                    if remaining or repeated_cover:
                        details_summary['status'] = 'retained'
                        add('front_matter', 'review', 'details_page_retained',
                            'The formatted document still contains material matching the original details or cover page.')
                    else:
                        details_summary.update(status='removed', removed_elements=len(details_page.nodes))
                for (t,table),n in lost.items():
                    # Titles/front matter and image anchor replacement can be
                    # legitimate. Do not auto-exempt them from human review.
                    add('content','review' if len(t.split())<8 and not table else 'error','missing_text',f'{n} source paragraph(s) not matched verbatim'+(' in table' if table else '')+f': {t[:180]}')
                for (kind,value),n in (auxiliary_content(source, original[1].getparent())-auxiliary_content(payload)).items():
                    add('content','review','missing_auxiliary',f'{n} source {kind} object(s) not matched: '+(value[:16]+' (image fingerprint)' if kind=='embedded image' else value[:150])+'. Cover/image replacements may be intentional; verify.')
                for (t,table),n in added.items():
                    add('content','review','new_text',f'{n} new or changed paragraph(s)'+(' in table' if table else '')+f': {t[:180]}')
                # Detect reordered paragraphs even where counts match.
                if not lost and not added and [(t,b) for t,_,b in baseline] != [(t,b) for t,_,b in current]:
                    add('content','review','reordered_text','Source paragraphs appear in a different order.')
            for paragraph, expected in source_expectations(root, original, add).items():
                actual = style(paragraph)
                if actual != expected:
                    add('headings', 'review', 'heading_style',
                        f'{norm(heading_text(paragraph))[:150]}: expected {expected}, found {actual or "Normal"}.')
            for p in paragraphs:
                t = text(p)
                if re.fullmatch(r'(?:image|figure)\s*[-:#]?\s*\d+\s*', t, re.I):
                    add('images', 'review', 'possible_placeholder', f'Possible unfilled image position: {t}')
            entries = cached_toc(root)
            toc_count = len(entries)
            heading_count, toc_issues = validate_toc_structure(root, entries, add)
            heading_summary.update(body_headings=heading_count, toc_structure_issues=toc_issues)
            images=image_checks(z,paragraphs,course,vision,add,source_image_contexts(source))
        for issue in check_page_spacing(payload):
            add('layout','review','structural_'+issue['kind'],issue['description'],paragraph_index=issue['paragraph_index'])
        for k in ('missing','unplaced_downloads','unused','duplicates'):
            if (image_details or {}).get(k):
                add('images','review','formatter_'+k,f'Formatter reported {k}: {str(image_details[k])[:300]}')
        if mode=='structural':
            add('layout','unverified','render_not_run','Rendered white-space, blank-page and exact TOC checks require Full QA or Agent mode.')
        else:
            try:
                _,pdf,_,_=convert_word_files([('chapter.docx',payload)], preserve_pages=True)
                temp=[]
                page_count,mapping=rendered_layout(pdf,entries,lambda *a,**kw:temp.append((a,kw)))
                if mode=='agent' and mapping:
                    candidate,n=patch_toc(payload,mapping)
                    if n and protected_signature(candidate)==protected_signature(payload):
                        # Re-render after patching; accept only if the corrected
                        # numbers still agree with the actual final layout.
                        try:
                            _,new_pdf,_,_=convert_word_files([('chapter.docx',candidate)],preserve_pages=True)
                            with zipfile.ZipFile(BytesIO(candidate)) as z:
                                new_entries=cached_toc(parse(z.read('word/document.xml')))
                            new_findings=[]
                            new_pages,new_mapping=rendered_layout(new_pdf,new_entries,lambda *a,**kw:new_findings.append((a,kw)))
                            if all(new_mapping.get(t)==v for t,v in mapping.items()) and not any(a[2]=='page_mismatch' for a,_ in new_findings):
                                payload,pdf,entries,page_count,mapping,temp=candidate,new_pdf,new_entries,new_pages,new_mapping,new_findings
                                repairs.append(f'Corrected and re-rendered {n} cached TOC page number(s).')
                            else:
                                add('toc','review','repair_not_stable','TOC correction changed pagination or could not be independently confirmed; previous version retained.')
                        except Exception as exc:
                            add('toc','unverified','repair_render_failed',f'Could not verify proposed TOC repair: {str(exc)[:200]}')
                title_counts = Counter(title for title,_,_ in entries)
                title_occurrences = Counter()
                verified_toc = 0
                for title, number, _ in entries:
                    occurrence = title_occurrences[title]
                    title_occurrences[title] += 1
                    key = title if title_counts[title] == 1 else (title, occurrence)
                    verified_toc += mapping.get(key) == number
                for args,kw in temp:
                    add(*args,**kw)
            except Exception as exc:
                pdf=None
                add('layout','unverified','render_failed',f'Rendered QA / PDF export unavailable: {str(exc)[:300]}')
    except Exception as exc:
        pdf=None
        add('document','error','qa_failed',f'Document QA could not finish: {str(exc)[:300]}')
    if omitted:
        findings.append(dict(check='report',severity='unverified',code='truncated',message=f'{omitted} further findings omitted by report limit.'))
    counts=dict(Counter(item['severity'] for item in findings))
    status='review_required' if counts.get('error') or counts.get('review') else 'incomplete' if counts.get('unverified') else 'passed_checks'
    return QualityResult(payload,dict(mode=mode,status=status,counts=counts,findings=findings,repairs=repairs,
        source_paragraphs=source_count,unmatched_source_paragraphs=missing_count,new_paragraphs=added_count,
        rendered_pages=page_count,toc_entries=toc_count,toc_numbers_verified=verified_toc,images=images,headings=heading_summary,details_page=details_summary,
        document_sha256=fingerprint(payload)),pdf)


def report_text(reports, *, skipped=0, failures=()):
    lines=['SLC Formatter Quality Assurance','Automated checks are not a substitute for academic or visual approval.','']
    lines.append(f'Formatted chapters checked: {len(reports)} | intentionally skipped: {skipped} | formatting failures: {len(failures)}')
    for failure in failures:
        lines.append(f'FORMAT FAILED: {failure.get("filename")}: {failure.get("reason")}')
    for name,r in reports.items():
        lines.extend(['',name,'='*min(80,len(name)),f'Status: {r["status"]} | Mode: {r["mode"]} | Counts: {r["counts"]}',
                      f'Source paragraphs: {r["source_paragraphs"]}; unmatched: {r["unmatched_source_paragraphs"]}; new/changed: {r["new_paragraphs"]}',
                      f'Rendered pages: {r["rendered_pages"]}; verified TOC numbers: {r["toc_numbers_verified"]}/{r["toc_entries"]}'])
        if heading_summary := r.get('headings'):
            lines.append(f'Headings: {heading_summary.get("body_headings", 0)} in the formatted body; '
                         f'{heading_summary.get("toc_structure_issues", 0)} generated TOC structure issues.')
            if heading_summary.get("source_toc_entries"):
                lines.append(f'Original TOC: {heading_summary["matched_source_entries"]} of '
                             f'{heading_summary["source_toc_entries"]} entries matched to body headings.')
            elif "source_toc_entries" in heading_summary:
                lines.append('No original TOC entries were available. Heading detection used body structure.')
        if details := r.get('details_page'):
            descriptions = {
                'removed': 'Identified and removed the original ' + details.get('kind', 'academic details').replace('_', ' ') + ' page.',
                'formatted': 'Qualification, unit and chapter details page retained and styled.',
                'retained': 'Identified source front matter that is still present in the output.',
                'uncertain': 'Possible original details page retained for manual review.',
                'not_detected': 'No original details page detected.',
                'source_unavailable': 'Original source unavailable for details page verification.',
                'identified': 'Original details page identified. Removal could not be verified.',
            }
            lines.append('Details page: ' + descriptions[details['status']])
            for key, value in details.get('fields', {}).items():
                lines.append(f'  {key.replace("_", " ").capitalize()}: {value}')
        image_summary=r.get('images',{})
        lines.append(f'Images: {image_summary.get("references",0)} references; {image_summary.get("metadata_checked",0)} metadata checks; {image_summary.get("visually_accepted",0)} accepted by optional vision model.')
        for position in image_summary.get('positions',[]):
            lines.append(f'IMAGE {position["number"]}: {position["heading"] or "No preceding heading"} | metadata: {position["metadata"]} | vision: {position["visual"]}')
        lines.extend('REPAIR: '+x for x in r['repairs'])
        lines.extend(f'[{x["severity"].upper()} / {x["check"]}] {x["message"]}' for x in r['findings'])
    return '\n'.join(lines)+'\n'

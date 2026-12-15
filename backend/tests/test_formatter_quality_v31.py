from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zipfile

import fitz
import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.formatter.engine import process
from app.formatter.simple_editing import apply_simple_edits, get_editable_paragraphs, replace_paragraph_text
from app.main import app, storage
from app.services.formatter_quality import run_quality, patch_toc, profile, protected_signature, rendered_layout, cached_toc, parse
from app.services.formatter_workflow import chapter_bytes, chapter_members, quality_workflow
from app.services.batch_formatter import format_zip_batch
from app.services.word_to_pdf import _font_match, _is_exact_font_match


def docx(title='1.1 The heart', body='The heart pumps blood around the body.', *, table=False):
    d=Document()
    d.add_paragraph(title,style='Heading 1')
    d.add_paragraph(body)
    d.add_paragraph('1.1.1 Valves',style='Heading 3')
    d.add_paragraph('Valves prevent backflow.')
    if table:
        d.add_table(rows=1,cols=1).cell(0,0).text='Aortic valve'
    b=BytesIO();d.save(b);return b.getvalue()


def formatted(source):
    return process(source,None,'jpg','AIM','Nursing','Chapter 1',[])[0]


def archive(items):
    b=BytesIO()
    with zipfile.ZipFile(b,'w',zipfile.ZIP_DEFLATED) as z:
        for name,payload in items:z.writestr(name,payload)
    return b.getvalue()


def test_source_integrity_detects_text_and_table_change():
    source=docx(table=True); output=formatted(source)
    assert run_quality(output,source).report['unmatched_source_paragraphs']==0
    paragraphs=get_editable_paragraphs(output)
    target=next(p['index'] for p in paragraphs if p['text']=='The heart pumps blood around the body.')
    edited,_=replace_paragraph_text(output,target,'The heart does not pump blood.')
    q=run_quality(edited,source).report
    assert q['status']=='review_required'
    assert q['unmatched_source_paragraphs']==1
    assert any(f['code']=='missing_text' for f in q['findings'])
    # Confirm table cells are also checked, not only top-level paragraphs.
    assert ('Aortic valve','',True) in profile(source) or any(t=='Aortic valve' and table for t,_,table in profile(source))


def test_manual_numbered_list_conversion_keeps_qa_content_match():
    d = Document()
    d.add_paragraph('1.1 Main heading', style='Heading 1')
    d.add_paragraph('Steps to take:')
    d.add_paragraph('1. Identify the hazard')
    d.add_paragraph('2. Report the hazard')
    source = BytesIO(); d.save(source)
    output = formatted(source.getvalue())
    result = run_quality(output, source.getvalue())
    assert result.report['unmatched_source_paragraphs'] == 0
    with zipfile.ZipFile(BytesIO(output)) as archive:
        root = parse(archive.read('word/document.xml'))
    items = [p for p in root.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p')
             if any(t in ''.join(n.text or '' for n in p.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t'))
                    for t in ('Identify the hazard', 'Report the hazard'))]
    assert len(items) == 2
    assert all(p.find('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numPr') is not None for p in items)


def test_adjacent_duplicate_heading_removal_keeps_qa_content_match():
    d = Document()
    d.add_paragraph('1.1 Main heading', style='Heading 1')
    d.add_paragraph('1.1 Main heading', style='Heading 1')
    d.add_paragraph('Teaching content remains unchanged.')
    source = BytesIO(); d.save(source)
    output = formatted(source.getvalue())
    result = run_quality(output, source.getvalue())
    assert result.report['unmatched_source_paragraphs'] == 0
    assert sum(t == '1.1 Main heading' for t, _, _ in profile(output)) == 1


def test_agent_corrects_heading_without_altering_body_and_marks_render_failure():
    source=docx(); output=formatted(source)
    heading=next(p['index'] for p in get_editable_paragraphs(output) if p['text']=='1.1.1 Valves')
    broken,_=apply_simple_edits(output,[heading],'normal')
    assert any(f['code']=='heading_style' for f in run_quality(broken,source).report['findings'])
    with patch('app.services.formatter_quality.convert_word_files',side_effect=ValueError('Garamond missing')):
        result=run_quality(broken,source,mode='agent')
    assert any('heading style' in repair for repair in result.report['repairs'])
    assert protected_signature(broken)==protected_signature(result.document)
    assert any(f['code']=='render_failed' for f in result.report['findings'])
    assert result.pdf is None
    assert not any(f['code']=='heading_style' for f in result.report['findings'])


def sample_pdf():
    pdf=fitz.open()
    pdf.new_page().insert_text((80,80),'Cover')
    p=pdf.new_page();p.insert_text((80,80),'Table of Contents');p.insert_text((80,110),'1.1 The heart ........ 2');p.insert_text((60,800),'1 | Page')
    p=pdf.new_page();p.insert_text((80,80),'1.1 The heart');p.insert_text((80,130),'The heart pumps blood.');p.insert_text((60,800),'2 | Page')
    p=pdf.new_page();p.insert_text((60,800),'3 | Page')
    pdf.set_toc([[1,'1.1 The heart',3]])
    payload=pdf.tobytes();pdf.close();return payload


def test_rendered_checks_use_printed_page_number_and_flag_blank_page():
    findings=[]
    n,mapping=rendered_layout(sample_pdf(),[('1.1 The heart',9,None)],lambda *args,**kw:findings.append((args,kw)))
    assert n==4 and mapping=={'1.1 The heart':2}
    assert any(args[2]=='page_mismatch' for args,_ in findings)
    assert any(args[2]=='blank_page' and kw['page']==4 for args,kw in findings)
    assert not any(args[2]=='sparse_page' and kw.get('page')==2 for args,kw in findings)


def test_rendered_toc_maps_repeated_headings_by_outline_order():
    pdf=fitz.open()
    pdf.new_page().insert_text((80,80),'Cover')
    contents=pdf.new_page()
    contents.insert_text((80,80),'Table of Contents')
    contents.insert_text((80,110),'Applying what you have learnt ........ 1')
    contents.insert_text((80,130),'Applying what you have learnt ........ 2')
    for number in (2,3):
        page=pdf.new_page()
        page.insert_text((80,80),'Applying what you have learnt')
        page.insert_text((80,130),'Different teaching section.')
        page.insert_text((60,800),f'{number} | Page')
    pdf.set_toc([[1,'Applying what you have learnt',3],[1,'Applying what you have learnt',4]])
    findings=[]
    _,mapping=rendered_layout(
        pdf.tobytes(),
        [('Applying what you have learnt',1,None),('Applying what you have learnt',2,None)],
        lambda *args,**kw:findings.append((args,kw)),
    )
    pdf.close()
    assert mapping=={('Applying what you have learnt',0):2,('Applying what you have learnt',1):3}
    assert not any(args[2]=='duplicate_title' for args,_ in findings)


def test_patch_toc_preserves_other_content():
    source=docx();output=formatted(source)
    changed,n=patch_toc(output,{'1.1 The heart':99})
    assert n==1
    assert protected_signature(changed)==protected_signature(output)
    with zipfile.ZipFile(BytesIO(changed)) as z:
        assert any(t=='1.1 The heart' and page==99 for t,page,_ in cached_toc(parse(z.read('word/document.xml'))))


@pytest.mark.skipif(not _is_exact_font_match('Garamond',_font_match('Garamond')),reason='Exact Garamond not available')
def test_agent_actual_libreoffice_corrects_wrong_toc_and_exports():
    source=docx(body='The heart pumps blood throughout the body. '*75)
    output=formatted(source)
    bad,n=patch_toc(output,{'1.1 The heart':99})
    assert n==1
    result=run_quality(bad,source,mode='agent')
    assert result.pdf and result.pdf.startswith(b'%PDF')
    assert result.report['toc_numbers_verified']==result.report['toc_entries']
    assert any('cached TOC' in r for r in result.report['repairs'])
    assert protected_signature(result.document)==protected_signature(bad)


def test_batch_maps_duplicate_source_names_and_retains_skipped_files():
    source=archive([('a/chapter.docx',docx('1.1 First chapter')),('b/chapter.docx',docx('1.1 Second chapter')),('Assignment Brief.docx',b'unchanged assignment')])
    batch=format_zip_batch(source,zip_filename='course.zip',auto_download_links=False)
    payload,qa,report,pdfname,pdf=quality_workflow(batch.payload,batch.output_filename,batch.details,source)
    assert len(qa['chapters'])==2 and qa['skipped']==1
    assert all(r['unmatched_source_paragraphs']==0 for r in qa['chapters'].values())
    assert pdf is None and pdfname is None
    with zipfile.ZipFile(BytesIO(payload)) as z:
        assert z.read('skipped/Assignment Brief.docx')==b'unchanged assignment'
    assert 'intentionally skipped: 1' in report


def test_batch_partial_pdf_failure_keeps_success_and_report():
    source=archive([('First.docx',docx('1.1 First')),('Second.docx',docx('1.1 Second'))])
    batch=format_zip_batch(source,zip_filename='course.zip',auto_download_links=False)
    with patch('app.services.formatter_quality.convert_word_files',side_effect=[('one.pdf',sample_pdf(),'application/pdf',{}),ValueError('conversion failed')]):
        payload,qa,report,name,pdf=quality_workflow(batch.payload,batch.output_filename,batch.details,source,mode='full')
    assert qa['pdf_count']==1 and qa['pdf_expected']==2
    assert name.endswith('_PDFs.zip')
    with zipfile.ZipFile(BytesIO(pdf)) as z:
        assert len([n for n in z.namelist() if n.endswith('.pdf')])==1
        assert b'conversion failed' in z.read('validation_report.txt')
    assert payload==batch.payload


@pytest.fixture
def api():
    engine=create_engine('sqlite+pysqlite:///:memory:',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine); factory=sessionmaker(bind=engine)
    def db():
        with factory() as s:yield s
    app.dependency_overrides[get_db]=db
    with TemporaryDirectory() as tmp,patch.object(storage,'local_dir',Path(tmp)),patch.object(storage,'s3',None):
        client=TestClient(app)
        yield client
        client.close()
    app.dependency_overrides.pop(get_db,None);engine.dispose()


def test_batch_api_edit_creates_revision_and_refreshes_qa(api):
    raw=archive([('Chapter 01.docx',docx()),('Assignment Brief.docx',b'original')])
    res=api.post('/api/v1/formatter/batch',files={'document':('course.zip',raw,'application/zip')},data={'auto_download_links':'false'})
    assert res.status_code==200,res.text
    first=res.json(); base=f'/api/v1/formatter/jobs/{first["id"]}'
    assert first['details']['quality']['skipped']==1
    chapters=api.get(base+'/chapters').json()['chapters']; assert len(chapters)==1
    assert api.get(base+'/chapter-paragraphs',params={'chapter':'skipped/Assignment Brief.docx'}).status_code==422
    ps=api.get(base+'/chapter-paragraphs',params={'chapter':chapters[0]}).json()['paragraphs']
    target=next(p['index'] for p in ps if p['text']=='The heart pumps blood around the body.')
    edit=api.post(base+'/chapter-edit',json={'chapter':chapters[0],'action':'replace_text','paragraph_indices':[target],'text':'Revised teaching paragraph.'})
    assert edit.status_code==200,edit.text
    revision=edit.json(); assert revision['id']!=first['id']
    assert revision['details']['quality']['status']=='review_required'
    assert revision['details']['quality']['pdf_count']==0
    old_bytes=api.get(first['download_url']).content;new_bytes=api.get(revision['download_url']).content
    assert old_bytes!=new_bytes
    assert any(t=='Revised teaching paragraph.' for t,_,_ in profile(chapter_bytes(new_bytes,chapters[0])))
    with zipfile.ZipFile(BytesIO(new_bytes)) as z:assert z.read('skipped/Assignment Brief.docx')==b'original'
    history=api.get(f'/api/v1/jobs/{revision["id"]}/history').json()['history']
    assert [item['job_id'] for item in history]==[revision['id'],first['id']]


def test_single_api_marks_old_export_stale_after_edit(api):
    res=api.post('/api/v1/formatter/format',files={'document':('chapter.docx',docx())},data={'auto_download_links':'false'})
    assert res.status_code==200,res.text
    first=res.json();assert first['report_url'] and first['details']['quality']
    # Simulate a rendered export, then edit and confirm the new job has no
    # inherited report or PDF pointer.
    with patch('app.services.formatter_quality.convert_word_files',return_value=('chapter.pdf',sample_pdf(),'application/pdf',{})):
        export=api.post(f'/api/v1/formatter/jobs/{first["id"]}/quality',json={'mode':'full'}).json()
    assert export['details']['qa_pdf']['url']
    assert api.get(export['details']['qa_pdf']['url']).status_code==200
    ps=api.get(f'/api/v1/jobs/{export["id"]}/editable-paragraphs').json()['paragraphs']
    target=next(p['index'] for p in ps if p['text']=='The heart pumps blood around the body.')
    edit=api.post(f'/api/v1/jobs/{export["id"]}/edit-text',json={'paragraph_index':target,'text':'Revised paragraph.'})
    assert edit.status_code==200,edit.text
    changed=edit.json(); assert changed['details']['qa_stale'] and not changed['report_url'] and 'qa_pdf' not in changed['details']
    refreshed=api.post(f'/api/v1/formatter/jobs/{changed["id"]}/quality',json={'mode':'structural'})
    assert refreshed.status_code==200,refreshed.text
    assert refreshed.json()['details']['quality']['status']=='review_required'


def test_embedded_image_placement_and_unverified_relevance():
    from PIL import Image
    from docx.shared import Inches
    image=BytesIO();Image.new('RGB',(64,48),'red').save(image,format='PNG');image.seek(0)
    d=Document();d.add_paragraph('1.1 Heart structure',style='Heading 1');d.add_paragraph('Teaching material.');d.add_picture(image,width=Inches(1))
    source=BytesIO();d.save(source);raw=source.getvalue();output=formatted(raw)
    result=run_quality(output,raw,course='Nursing')
    assert result.report['images']['references']==1
    assert result.report['images']['positions'][0]['heading']=='1.1 Heart structure'
    assert any(f['code']=='visual_not_checked' for f in result.report['findings'])
    from app.services.course_image_vision import VisionDecision
    with patch.dict('os.environ',{'OPENROUTER_API_KEY':'mock','OPENROUTER_VISION_MODEL':'mock'}),patch('app.services.formatter_quality.OpenRouterVision.check',return_value=VisionDecision(False,45,'Does not depict the heart')):
        verified=run_quality(output,raw,course='Nursing',vision=True)
    assert any(f['code']=='visual_relevance' for f in verified.report['findings'])
    assert verified.report['images']['positions'][0]['visual']=='review'

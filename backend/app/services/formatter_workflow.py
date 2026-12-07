"""Batch and single-document QA/export orchestration with immutable outputs."""
from __future__ import annotations
from collections import Counter
from io import BytesIO
from pathlib import PurePosixPath
import zipfile

from .batch_formatter import extract_batch_documents
from .formatter_quality import run_quality, report_text
from .zip_utils import safe_zip_member


def chapter_members(payload):
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        return [i.filename for i in archive.infolist() if not i.is_dir() and safe_zip_member(i.filename)
                and i.filename.startswith('formatted/') and len(PurePosixPath(i.filename).parts)==2
                and i.filename.lower().endswith('.docx')]


def chapter_bytes(payload, name):
    if name not in chapter_members(payload):
        raise ValueError('Select a formatted chapter from this batch.')
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        return archive.read(name)


def replace_chapters(payload, replacements):
    out=BytesIO()
    with zipfile.ZipFile(BytesIO(payload)) as src, zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            dst.writestr(item,replacements.get(item.filename,src.read(item)))
    return out.getvalue()


def quality_workflow(payload, filename, details, source=None, *, mode='structural', vision=False):
    """Check/export all eligible chapters independently; never convert skipped work."""
    batch=filename.lower().endswith('.zip')
    reports={}; pdfs={}; changes={}
    course=details.get('qa_course_name','')
    if batch:
        originals=extract_batch_documents(source) if source is not None else []
        for member in chapter_members(payload):
            name=PurePosixPath(member).name
            index=details.get('qa_source_indices',{}).get(name)
            original=originals[index].payload if isinstance(index,int) and 0<=index<len(originals) else None
            result=run_quality(chapter_bytes(payload,member),original,mode=mode,course=course,vision=vision,
                               image_details=details.get('qa_image_reports',{}).get(name))
            reports[name]=result.report
            changes[member]=result.document
            if result.pdf:
                pdfs[str(PurePosixPath(name).with_suffix('.pdf'))]=result.pdf
        if changes and mode=='agent':
            payload=replace_chapters(payload,changes)
    else:
        result=run_quality(payload,source,mode=mode,course=course,vision=vision,image_details=details.get('images'))
        payload=result.document; reports[filename]=result.report
        if result.pdf:
            pdfs[str(PurePosixPath(filename).with_suffix('.pdf'))]=result.pdf
    counts=dict(Counter(r['status'] for r in reports.values()))
    failed=details.get('failures',[]) if batch else []
    status='review_required' if failed or counts.get('review_required') else 'incomplete' if not reports or counts.get('incomplete') else 'passed_checks'
    summary={'mode':mode,'status':status,'chapter_status_counts':counts,'chapters':reports,
             'pdf_count':len(pdfs),'pdf_expected':len(reports) if mode!='structural' else 0,
             'formatting_failures':len(failed),'skipped':details.get('skipped',0) if batch else 0}
    report=report_text(reports,skipped=summary['skipped'],failures=failed)
    report=(f'Course QA outcome: {status}\nMode: {mode}\nChapter outcomes: {counts}\nPDFs generated: {summary["pdf_count"]}/{summary["pdf_expected"]} (0 expected in structural mode)\n\n'+report)
    pdf_payload=None; pdf_name=None
    if pdfs:
        if batch:
            pdf_name=str(PurePosixPath(filename).with_suffix(''))+'_PDFs.zip'
            buffer=BytesIO()
            with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
                for name,pdf in pdfs.items():
                    archive.writestr(name,pdf)
                archive.writestr('validation_report.txt',report.encode('utf-8'))
            pdf_payload=buffer.getvalue()
        else:
            pdf_name,pdf_payload=next(iter(pdfs.items()))
    return payload,summary,report,pdf_name,pdf_payload

"""Unverified DRAFT presentation, strictly separate from the verified export.

The caller records unresolved content and coverage in its draft diagnostic.
Every slide carries a visible marker; the verified export remains blocked.
"""
import hashlib
import json
import shutil
import time
from pathlib import Path
from uuid import uuid4

from app import storage
from app.config import settings

DIRECTORY='draft'
PPTX='presentation-draft.pptx'
PDF='presentation-draft.pdf'
MARKER='DRAFT · NOT VERIFIED · ЧЕРНОВИК · НЕ ПРОВЕРЕНО · ТЕКСЕРІЛМЕГЕН'
MARKER_NAME='LectureFlow unverified draft marker'
BADGE_NAME='LectureFlow draft badge'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def transcript_digest(result):
    return hashlib.sha256(json.dumps(result.get('transcript'),ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def mark(path,reason):
    """Add a visible marker to every slide and draft document metadata."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    from pptx.enum.text import MSO_ANCHOR
    from pptx.util import Pt
    presentation=Presentation(path);width,height=presentation.slide_width,presentation.slide_height
    for slide in presentation.slides:
        badge=slide.shapes.add_textbox(int(width*.85),int(height*.035),int(width*.12),int(height*.075))
        badge.name=BADGE_NAME
        badge.fill.solid();badge.fill.fore_color.rgb=RGBColor(0xC6,0x28,0x28)
        badge_frame=badge.text_frame;badge_frame.vertical_anchor=MSO_ANCHOR.MIDDLE
        for side in ('margin_left','margin_right','margin_top','margin_bottom'):setattr(badge_frame,side,0)
        badge_paragraph=badge_frame.paragraphs[0];badge_paragraph.alignment=PP_ALIGN.CENTER
        badge_run=badge_paragraph.add_run();badge_run.text='DRAFT'
        badge_run.font.size=Pt(14);badge_run.font.bold=True;badge_run.font.color.rgb=RGBColor(255,255,255)
        box=slide.shapes.add_textbox(int(width*.30),int(height*.955),int(width*.69),int(height*.04))
        box.name=MARKER_NAME
        frame=box.text_frame;frame.word_wrap=True
        for side in ('margin_left','margin_right','margin_top','margin_bottom'):setattr(frame,side,0)
        paragraph=frame.paragraphs[0];paragraph.alignment=PP_ALIGN.RIGHT
        run=paragraph.add_run();run.text=MARKER
        run.font.size=Pt(9);run.font.bold=True;run.font.color.rgb=RGBColor(0xC6,0x28,0x28)
    properties=presentation.core_properties
    properties.title=('DRAFT (not verified): '+(properties.title or ''))[:250]
    properties.subject=('Unverified draft. '+reason)[:250]
    properties.keywords='draft;needs_review;not verified'
    presentation.save(path)


def render(directory,deck,source_url,reason):
    """Build, mark and render the draft into draft/ via an isolated staging folder."""
    from app.services.slides import create_pptx
    directory=Path(directory);staging=directory/('.draft-'+uuid4().hex);staging.mkdir()
    try:
        pptx=staging/PPTX
        pages=create_pptx(deck,pptx,{},source_url)
        from app.services.source_attribution import credit_pptx
        credit_pptx(pptx,directory)
        mark(pptx,reason)
        report=dict(status='not_run',reason='Rendered previews explicitly disabled',
                    page_map=pages,renderer_version=18,pptx_sha256=sha256(pptx))
        if settings.render_previews:
            from app.services.slide_rendering import render_and_check
            report=render_and_check(pptx,deck,staging/'preview',page_map=pages)
            import fitz
            with fitz.open(staging/'preview'/f'{pptx.stem}.pdf') as pages:
                if len(pages)!=len(report['pages']) or any('DRAFT' not in page.get_text() or
                        'NOT VERIFIED' not in page.get_text() for page in pages):
                    raise ValueError('Draft PDF page count or visible verification marks differ')
        from app.services.export_integrity import check_previews, file_issue, publish
        if (directory/DIRECTORY).resolve().parent!=directory.resolve():raise ValueError('Unsafe draft directory')
        files=[(PPTX,f'{DIRECTORY}/{PPTX}')]
        if report['status']=='passed':
            check_previews(staging/'preview',report)
            for file,key in ((pptx,'pptx_sha256'),(staging/'preview'/PDF,'pdf_sha256')):
                issue=file_issue(file,report[key],file.suffix.upper()[1:])
                if issue:raise ValueError(issue)
            files.extend((f'preview/{p.name}',f'{DIRECTORY}/{p.name}') for p in (staging/'preview').iterdir() if p.is_file())
        from app.services.job_control import checkpoint
        checkpoint('export_commit')
        report['previous_export']=publish(staging,directory,files)
        return report
    finally:
        if staging.resolve().parent!=directory.resolve():raise ValueError('Unsafe draft staging cleanup path')
        shutil.rmtree(staging,ignore_errors=True)


def build(directory,deck,report,reason,result,source_url):
    """Return the draft record stored as result['draft_presentation']."""
    record=dict(status='draft_needs_review',verified=False,label=MARKER,reason=reason[:1500],
        created_at=time.time(),transcript_sha256=transcript_digest(result),
        notes_quality=(result.get('notes') or {}).get('notes_quality'),notes_error=result.get('notes_error'),
        slide_checks=list(report.checks),deck=deck.model_dump(),
        unresolved_coverage_units=(result.get('coverage_report') or {}).get('missing_units'),
        limitation='Source, structural and editorial checks apply to displayed slides; omitted learning units and academic notes require review. This draft is not a verified export.')
    try:
        render_report=render(directory,deck,source_url,reason)
    except Exception as exc:  # A draft failure never hides the notes finding.
        from app.services.job_control import JobCancelled
        if isinstance(exc,JobCancelled):raise
        record.update(status='draft_render_failed',error=str(exc)[:600]);return record
    record['render_report']=render_report
    record['files']={'pptx':dict(name=PPTX,sha256=render_report['pptx_sha256'])}
    if render_report['status']=='passed':
        record['files']['pdf']=dict(name=PDF,sha256=render_report['pdf_sha256'])
    return record


def download_issue(value,directory,kind=None):
    """Reason why a draft cannot be downloaded, or None."""
    draft=(value or {}).get('draft_presentation')
    if not draft or draft.get('status')!='draft_needs_review':return 'No unverified draft presentation is available.'
    if draft.get('transcript_sha256')!=transcript_digest(value):return 'The transcript changed after this draft. Regenerate the slides.'
    target=Path(directory)/DIRECTORY
    from app.services.export_integrity import file_issue
    files=draft.get('files',{})
    names={'pptx':PPTX,'pdf':PDF}
    for key in ([kind] if kind else files):
        item=files.get(key) or {}
        if key not in names or item.get('name')!=names[key]:
            return f'The draft {key.upper()} is not published.'
        issue=file_issue(target/names[key],item.get('sha256'),f'Draft {key.upper()}')
        if issue:return issue
    return None

"""Narrow browser bridge. No remote fetching, credentials or inference implementation."""
import asyncio
import json
import re
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from app import storage
from app.config import settings

router = APIRouter(prefix='/api/extension')
upload_lock = asyncio.Lock()


def lesson_url(value):
    from app.extension_sources import page_url
    return page_url(value)


def saved_jobs():
    with storage.lock, storage.connect() as db:
        return [json.loads(row[0]) for row in db.execute('SELECT payload FROM jobs ORDER BY updated DESC')]


def summary(job):
    summary_fields = ('id', 'name', 'status', 'stage', 'created', 'source_lesson', 'source_id',
                      'attribution', 'media_kind', 'error_code')
    return {**{key: job.get(key) for key in summary_fields}, 'can_retry': can_retry(job)}


def can_retry(job):
    return bool(job.get('extension_request_key') and job.get('retryable')
                and job.get('status') in {'failed', 'interrupted'})


@router.get('/ready')
def ready():
    return dict(api='lectureflow-extension-v1', max_bytes=settings.max_upload_mb * 1024**2,
                min_seconds=min(settings.min_duration_seconds, settings.extension_min_duration_seconds),
                max_seconds=settings.max_duration_seconds)


@router.get('/jobs')
def listing():
    return [summary(job) for job in saved_jobs()[:100]]


@router.get('/jobs/{job_id}')
def detail(job_id: str):
    from app.main import require_job, export_availability
    from app.services import jobs
    from app.presentation_status import verification_label
    job = require_job(job_id)
    result = jobs.read_result(job_id) or {}
    draft = result.get('draft_presentation') or {}
    deck = None
    if draft:
        from app.services.draft_presentation import download_issue
        if any(not download_issue(result, storage.folder(job_id),kind) for kind in ('pptx','pdf')):
            deck = draft.get('deck')
    elif not result.get('slides_stale'):
        deck = result.get('deck')
    exports=export_availability(job,result)
    report=(draft or result).get('render_report') or {}
    preview=None
    if exports['pdf'] and deck and report.get('status')=='passed':
        indices=[p['slide_index'] for p in report['page_map']] if report.get('page_map') else list(range(len(deck['slides'])))
        preview=dict(revision=report.get('pdf_sha256') or draft.get('files',{}).get('pdf',{}).get('sha256',''),
                     titles=[deck['slides'][i]['title'] for i in indices])
    from app.services.study import notes_for_publication
    return dict(**summary(job), verification=verification_label(job,result),
                transcript=result.get('raw_transcript') or result.get('transcript'),
                notes=None if result.get('notes_stale') else notes_for_publication(result.get('notes'),result.get('notes_scientific_hold_ids')),
                deck=deck,
                draft=bool(draft), has_result=bool(result), exports=exports, preview=preview)


@router.get('/jobs/{job_id}/preview/{index}.png')
def preview_image(job_id: str, index: int, v: str = ''):
    from app.main import draft_preview, require_job, slide_preview
    from app.services import jobs
    require_job(job_id)
    result=jobs.read_result(job_id) or {}
    return draft_preview(job_id,index,v) if result.get('draft_presentation') else slide_preview(job_id,index,v)


@router.post('/jobs', status_code=202)
async def upload(file: UploadFile = File(...), source_lesson: str = Form(...),
                 request_key: str = Form(...), media_kind: str = Form(...),
                 source_id:str=Form('',max_length=128), attribution:str=Form('{}',max_length=10000)):
    from app.main import create_job
    from app.extension_sources import Attribution,validate_media
    lesson_url(source_lesson)
    try: metadata=Attribution.model_validate_json(attribution).model_dump()
    except ValueError:raise HTTPException(422,'Invalid attribution')
    metadata['source']=source_lesson
    try:
        if str(UUID(request_key)) != request_key: raise ValueError()
    except ValueError:
        raise HTTPException(422, 'Invalid request key')
    if media_kind not in {'tab_audio', 'download'}:
        raise HTTPException(422, 'Invalid media kind')
    async with upload_lock:
        # Persisted on the job before submit: reconnect after lost responses/reloads.
        for job in saved_jobs():
            if job.get('source_lesson') == source_lesson and job.get('source_id','') == source_id:
                await file.close()
                return {'job_id': job['id']}
            if job.get('extension_request_key') == request_key:
                await file.close()
                raise HTTPException(409, 'Request belongs to another lesson')
        validate_media(file,media_kind)
        return await create_job(file=file, speech_language='auto', presentation_language='source',
                                domain_hint='', template='auto', mode='academic', draft_on_gate_block=True,
                                verification_mode='automatic', source_lesson=source_lesson,
                                extension_request_key=request_key, media_kind=media_kind,
                                source_id=source_id,source_attribution=metadata)


@router.post('/jobs/{job_id}/retry', status_code=202)
def retry_extension_job(job_id: str):
    from app.main import require_job, retry_job
    with storage.lock:
        if not can_retry(require_job(job_id)):
            raise HTTPException(409, 'This extension job is not eligible for retry')
        return retry_job(job_id, draft_on_gate_block=True, verification_mode='automatic')


from app.extension_sources import ResourceRequest,validate_resource
from pydantic import BaseModel,Field
from app.models.schemas import Segment


class CaptionInput(BaseModel):
    source_lesson:str=Field(max_length=2048)
    source_id:str=Field('',max_length=128)
    request_key:str
    language:str=Field('',max_length=20)
    original:str=Field(min_length=1,max_length=2000000)
    segments:list[Segment]=Field(min_length=1,max_length=10000)
    attribution:dict=Field(default_factory=dict)


@router.post('/transcripts',status_code=202)
async def import_captions(value:CaptionInput):
    import time
    from uuid import uuid4
    from app.models.schemas import Transcript,JobOptions
    from app.extension_sources import Attribution
    from app.services import jobs
    from app.services.export import export_transcript
    lesson_url(value.source_lesson)
    try:
        UUID(value.request_key)
        attribution=Attribution.model_validate(value.attribution).model_dump()
    except ValueError:raise HTTPException(422,'Invalid source metadata')
    text=' '.join(s.text for s in value.segments)
    if len(text)<100 or value.segments[-1].end>settings.max_duration_seconds:raise HTTPException(422,'Caption input is incomplete or too long')
    language=value.language.split('-')[0].lower()
    if language not in {'kk','ru','en'}:
        language='kk' if re.search('[әғқңөұүһіӘҒҚҢӨҰҮҺІ]',text) else 'ru' if re.search('[а-яА-Я]',text) else 'en'
    try:
        transcript=Transcript(language=language,segments=value.segments,device='source',model='authorized-captions',recognition_settings={'origin':'captions','visual_evidence':False})
    except ValueError:raise HTTPException(422,'Invalid caption timing')
    async with upload_lock:
        for job in saved_jobs():
            if job.get('source_lesson')==value.source_lesson and job.get('source_id','')==value.source_id:return {'job_id':job['id']}
            if job.get('extension_request_key')==value.request_key:raise HTTPException(409,'Request belongs to another source')
        jobs.check_capacity()
        job_id=str(uuid4());directory=storage.folder(job_id);directory.mkdir(parents=True)
        attribution['source']=value.source_lesson
        job=dict(id=job_id,name=attribution.get('title') or 'Captions',status='queued',stage='queued',video_file='',created=time.time(),
            duration=transcript.segments[-1].end,error='',warning='',device='source',asr_model='not-used',llm_model=settings.ollama_model,
            source_lesson=value.source_lesson,source_id=value.source_id,extension_request_key=value.request_key,attribution=attribution,
            media_kind='captions',verification_mode='automatic',**JobOptions(draft_on_gate_block=True).model_dump())
        storage.write_json(directory/'original-transcript.json',transcript.model_dump())
        (directory/'original-captions.txt').write_text(value.original,encoding='utf-8')
        storage.write_json(directory/'source-attribution.json',attribution)
        storage.write_json(directory/'result.json',dict(raw_transcript=transcript.model_dump(),transcript=transcript.model_dump(),deck=None,facts=[],edited=False,slides_stale=True,cleaning_complete=False))
        export_transcript(transcript,directory);storage.save(job);jobs.submit(job_id,True)
        return {'job_id':job_id}


@router.post('/validate-source')
def resource_permission(value:ResourceRequest):
    return validate_resource(value)


@router.get('/jobs/{job_id}/file/{kind}')
def export(job_id: str, kind: str):
    from app.main import require_job, download, download_draft, download_notes
    from app.services import jobs
    require_job(job_id)
    if kind == 'docx': return download_notes(job_id)
    if kind not in {'pptx', 'pdf'}: raise HTTPException(404)
    result = jobs.read_result(job_id) or {}
    if result.get('draft_presentation'): return download_draft(job_id, kind)
    return download(job_id, kind)

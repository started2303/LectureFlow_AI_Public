import json
import logging
import shutil
import time
from contextlib import asynccontextmanager
from uuid import uuid4
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, Field
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request,Query
from fastapi.responses import FileResponse, JSONResponse,RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from app import storage
from app.config import settings, ROOT
from app.models.schemas import JobOptions, TranscriptEdit, Transcript, Deck,QuizAnswers
from app.services import jobs, video, llm
from app.services.export import export_transcript
from app.models.content import EducationalContent


@asynccontextmanager
async def lifespan(app):
    import asyncio
    from app.services.worker_watchdog import Watchdog,event_loop_heartbeat
    with storage.single_instance():
        interrupted=storage.initialize()
        handler = logging.FileHandler(settings.data_dir / 'app.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)
        if jobs.executor._shutdown:
            from concurrent.futures import ThreadPoolExecutor
            jobs.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='lectureflow')
        logging.getLogger(__name__).info('Worker ready concurrency=1 pending_limit=%s', settings.max_pending_jobs)
        watchdog=Watchdog();watchdog.start()
        event_heartbeat=asyncio.create_task(event_loop_heartbeat())
        jobs.resume_interrupted(interrupted)
        try:
            yield
        finally:
            watchdog.close()
            event_heartbeat.cancel()
            try:await event_heartbeat
            except asyncio.CancelledError:pass
            jobs.executor.shutdown(wait=True)
            logging.getLogger().removeHandler(handler)
            handler.close()


app = FastAPI(title='LectureFlow AI', lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])


@app.middleware('http')
async def local_requests(request: Request, call_next):
    if request.url.path.startswith('/api/extension/'):
        from app.extension_identity import EXTENSION_ID
        expected = 'chrome-extension://' + EXTENSION_ID
        origin = request.headers.get('origin')
        if origin and origin != expected:
            return JSONResponse({'detail': 'Extension origin required'}, status_code=403)
        if request.method == 'OPTIONS' and origin == expected:
            return JSONResponse({}, headers={'Access-Control-Allow-Origin': expected,
                'Access-Control-Allow-Methods': 'GET, POST',
                'Access-Control-Allow-Headers': 'X-LectureFlow-Extension, Content-Type'})
        if request.headers.get('X-LectureFlow-Extension') != '1':
            return JSONResponse({'detail': 'Extension header required'}, status_code=403)
    if request.method in {'POST', 'PUT', 'DELETE'}:
        origin = request.headers.get('origin')
        # Uvicorn may serve a different port than the launcher setting.
        url = request.url
        local_origin = url.scheme == 'http' and url.hostname in {'127.0.0.1', 'localhost'}
        extension_origin = (request.url.path.startswith('/api/extension/') and
                            origin == 'chrome-extension://' + __import__('app.extension_identity', fromlist=['EXTENSION_ID']).EXTENSION_ID
                            and request.headers.get('X-LectureFlow-Extension') == '1')
        if origin and not extension_origin and (not local_origin or origin != f'{url.scheme}://{url.netloc}'):
            return JSONResponse({'detail': 'Жергілікті интерфейсті пайдаланыңыз.'}, status_code=403)
        try:
            length = int(request.headers.get('content-length', '0'))
        except ValueError:
            return JSONResponse({'detail': 'Content-Length қате.'}, status_code=400)
        if length > settings.max_upload_mb * 1024**2 + 1024**2:
            return JSONResponse({'detail': 'Файл көлемі шектен асты.'}, status_code=413)
    response = await call_next(request)
    if request.url.path.startswith('/api/extension/') and request.headers.get('origin'):
        response.headers['Access-Control-Allow-Origin'] = request.headers['origin']
        response.headers['Vary'] = 'Origin'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'self'; img-src 'self' blob:; media-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
    return response


def require_job(job_id):
    job = storage.get(job_id)
    if not job:
        raise HTTPException(404, 'Тапсырма табылмады.')
    return job


def editable(job_id):
    job = require_job(job_id)
    if job['status'] in storage.ACTIVE or job_id in jobs.exporting:
        raise HTTPException(409, 'Өңдеу аяқталғанша күтіңіз.')
    result = jobs.read_result(job_id)
    if not result:
        raise HTTPException(409, 'Расшифровка әлі дайын емес.')
    return job, result


@app.get('/')
def index(request:Request):
    if request.query_params.get('job'):
        from urllib.parse import urlencode
        return RedirectResponse('/workspace?'+urlencode({k:v for k,v in request.query_params.items() if k in {'job','t'}}))
    return FileResponse(ROOT / 'web' / 'index.html')


@app.get('/workspace')
def workspace():
    return FileResponse(ROOT/'web'/'workspace.html',headers={'Cache-Control':'no-store'})


@app.get('/processing')
def processing(job:str|None=None):
    if not job:return RedirectResponse('/workspace')
    require_job(job)
    # The shared shell keeps the live transcript and notes accessible while
    # its processing view follows the same persisted job as the API.
    return FileResponse(ROOT/'web'/'workspace.html',headers={'Cache-Control':'no-store'})


@app.get('/api/jobs')
def projects(limit:int=Query(30,ge=1,le=100),offset:int=Query(0,ge=0),search:str=Query('',max_length=200),status:str=Query('',pattern='^(queued|running|cancelling|cancelled|interrupted|completed|needs_review|draft|failed)?$')):
    return storage.list_jobs(limit,offset,search,status)


@app.get('/api/health')
def health():
    import ctranslate2
    from faster_whisper.tokenizer import _LANGUAGE_CODES
    try:
        cuda_devices = ctranslate2.get_cuda_device_count()
    except RuntimeError:
        cuda_devices = 0
    diagnostics_path = settings.data_dir / 'asr-diagnostics.json'
    diagnostics = json.loads(diagnostics_path.read_text(encoding='utf-8')) if diagnostics_path.is_file() else {}
    from app.services import knowledge,slide_rendering
    return {'api': 'ok', 'knowledge_sources':knowledge.available(),'slide_renderer_ready':bool(slide_rendering.executable()), **video.available(), 'ollama': llm.health(), 'asr': {
        'model': settings.asr_model, 'model_ready': all((settings.asr_path/f).is_file() for f in ['model.bin', 'config.json', 'tokenizer.json']),
        'device_requested': settings.asr_device, 'cuda_devices': cuda_devices,
        'kazakh_supported': 'kk' in _LANGUAGE_CODES,
        'kazakh_model': settings.asr_kazakh_model,
        'kazakh_model_ready': bool(settings.asr_kazakh_model) and all((settings.model_dir/settings.asr_kazakh_model/f).is_file() for f in ['model.bin','config.json','tokenizer.json']),
        'last_model': diagnostics.get('model'),
        'last_device': diagnostics.get('last_device'),
        'cuda_inference_verified': bool(diagnostics.get('cuda_inference_verified')),
        'cuda_verification_scope': 'last_inference',
        'warning': diagnostics.get('warning',''),
    }, 'worker': {'concurrency': 1, 'active_jobs': storage.active_count(),
                  'capacity': settings.max_pending_jobs, 'accepting': not jobs.executor._shutdown},
        'max_upload_mb': settings.max_upload_mb, 'min_duration_seconds': settings.min_duration_seconds, 'max_duration_seconds': settings.max_duration_seconds}


@app.get('/api/desktop/ready')
def desktop_ready():
    import os
    from app.desktop import IDENTITY, TITLE
    return dict(application=TITLE, project=IDENTITY, pid=os.getpid(),
        active_jobs=storage.active_count(), accepting=not jobs.executor._shutdown,
        desktop_control=bool(os.environ.get('LECTUREFLOW_DESKTOP_TOKEN')))


@app.get('/api/diagnostics/worker')
def worker_diagnostics():
    from app.services.worker_watchdog import inspect_once
    return inspect_once()


@app.post('/api/desktop/shutdown')
def desktop_shutdown(request:Request):
    import os
    import secrets
    expected=os.environ.get('LECTUREFLOW_DESKTOP_TOKEN','')
    supplied=request.headers.get('X-LectureFlow-Desktop','')
    if not expected or not secrets.compare_digest(expected,supplied):
        raise HTTPException(403,'Only the launcher that started this backend can close it.')
    with storage.lock:
        if storage.active_count() or jobs.exporting:
            raise HTTPException(409,'Work continues in the background. Saved results will be available when you reopen the application.')
        stop=getattr(app.state,'request_shutdown',None)
        if not stop:raise HTTPException(409,'This backend is managed externally.')
        jobs.executor.shutdown(wait=False)
        stop()
    return dict(stopping=True)


@app.post('/api/jobs', status_code=202)
async def create_job(file: UploadFile = File(...), speech_language: str = Form('auto'), presentation_language: str = Form('source'),domain_hint:str=Form(''),template:str=Form('auto'),mode:str=Form('academic'),draft_on_gate_block:bool=Form(False),
                     verification_mode: Literal['full','quick_draft','automatic'] = Form('automatic'),
                     source_lesson: str = Form(''), extension_request_key: str = Form(''), media_kind: str = Form(''),
                     source_id: str = Form(''), source_attribution: dict | None = None):
    try:
        options = JobOptions(speech_language=speech_language, presentation_language=presentation_language,domain_hint=domain_hint,template=template,mode=mode,draft_on_gate_block=draft_on_gate_block)
        video.validate_name(file.filename or '')
    except ValueError as exc:
        await file.close()
        raise HTTPException(422, str(exc)) from exc
    if source_lesson:
        from app.extension_api import lesson_url
        lesson_url(source_lesson)
        if media_kind not in {'tab_audio', 'download'}: raise HTTPException(422, 'Invalid media kind')
    job_id = str(uuid4())
    directory = storage.folder(job_id)
    directory.mkdir(parents=True)
    filename = 'input' + Path(file.filename).suffix.lower()
    try:
        size = 0
        with (directory / filename).open('wb') as output:
            while block := await file.read(1024**2):
                size += len(block)
                if size > settings.max_upload_mb * 1024**2:
                    raise HTTPException(413, 'Файл көлемі шектен асты.')
                output.write(block)
        if not size:
            raise HTTPException(400, 'Файл бос. Басқа бейнені таңдаңыз.')
    except Exception as exc:
        shutil.rmtree(directory, ignore_errors=True)
        if isinstance(exc, ValueError):
            raise HTTPException(400, str(exc)) from exc
        if isinstance(exc, OSError):
            logging.getLogger(__name__).exception('Upload storage failed job=%s', job_id)
            raise HTTPException(500, 'Бейнені сақтау мүмкін болмады. Бос орынды және жазу рұқсатын тексеріңіз.') from exc
        raise
    finally:
        await file.close()
    job = {'id': job_id, 'status': 'queued', 'stage': 'queued', 'video_file': filename,'name':Path((file.filename or 'Lecture').replace('\\','/')).name,
           'duration': None, 'created': time.time(), 'error': '', 'warning': '',
           'device': 'pending', 'asr_model': settings.asr_kazakh_model if options.speech_language=='kk' and settings.asr_kazakh_model else settings.asr_model, 'llm_model': settings.ollama_model, **options.model_dump()}
    with storage.lock:
        if storage.active_count() >= settings.max_pending_jobs:
            shutil.rmtree(directory)
            raise HTTPException(503, 'Өңдеу кезегі толды. Кейінірек қайта көріңіз.')
        if source_lesson:
            job.update(source_lesson=source_lesson, extension_request_key=extension_request_key, media_kind=media_kind,
                       source_id=source_id,attribution=source_attribution or {})
            storage.write_json(directory/'source-attribution.json',job['attribution'])
        job['verification_mode']=verification_mode
        storage.save(job)
        try:
            jobs.submit(job_id)
        except HTTPException as exc:
            # A persisted, retryable worker failure belongs to the accepted job.
            saved = storage.get(job_id) or {}
            if exc.status_code != 503 or saved.get('error_code') != 'worker_unavailable':
                raise
    logging.getLogger(__name__).info('Upload saved job=%s bytes=%s', job_id, size)
    return {'job_id': job_id}


@app.get('/api/jobs/{job_id}')
def status(job_id: str):
    job = require_job(job_id)
    from app.services.performance import budget_status
    job['performance']=budget_status(job)
    result_path=storage.folder(job_id)/'result.json'
    job['result_revision']=result_path.stat().st_mtime_ns if result_path.is_file() else None
    export_started=jobs.exporting.get(job_id)
    if export_started is not None:
        job.update(status='running',stage='pptx',exporting=True,started_at=export_started)
    progress = storage.folder(job_id) / 'asr-progress.json'
    if job.get('stage') == 'transcription' and progress.is_file():
        try:
            job['recognition'] = json.loads(progress.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    return job


@app.get('/api/jobs/{job_id}/result')
def result(job_id: str):
    job = require_job(job_id)
    value = jobs.read_result(job_id)
    if not value:
        raise HTTPException(409, 'Нәтиже әлі дайын емес.')
    from app.presentation_status import current_assertion_issues, verification_label
    value['current_quality_issues']=current_assertion_issues(value)
    value['exports']=export_availability(job,value)
    value['verification']=verification_label(job,value)
    if value.get('notes_scientific_hold_ids'):
        from app.services.study import notes_for_publication
        value['notes']=notes_for_publication(value.get('notes'),value['notes_scientific_hold_ids'])
    return value


@app.put('/api/jobs/{job_id}/transcript')
def edit_transcript(job_id: str, edit: TranscriptEdit):
    with storage.lock:
        job, result = editable(job_id)
        original = Transcript.model_validate(result['transcript'])
        if len(edit.segments) != len(original.segments) or any((a.start, a.end) != (b.start, b.end) for a, b in zip(edit.segments, original.segments)):
            raise HTTPException(422, 'Уақыт белгілерін және сегмент санын өзгертпеңіз.')
        original.segments = edit.segments
        result.update(transcript=original.model_dump(), edited=True, slides_stale=True,cleaning_complete=True)
        result['facts']=[]
        result['notes_stale']=True
        result.pop('verified_content',None)
        directory = storage.folder(job_id)
        storage.write_json(directory / 'result.json', result)
        storage.write_json(directory/'manual-transcript.json',original.model_dump())
        export_transcript(original, directory)
        return {'saved': True, 'slides_stale': True}


@app.post('/api/jobs/{job_id}/regenerate', status_code=202)
def regenerate(job_id: str, reclean:bool=False,reuse_generated:bool=False,draft_on_gate_block:bool=False):
    with storage.lock:
        job,value=editable(job_id)
        jobs.check_capacity()
        if reclean:
            if value.get('edited'):raise HTTPException(409,'Қолмен түзетілген мәтінді автоматты нұсқамен алмастыруға болмайды.')
            value['cleaning_complete']=False
            value['slides_stale']=True
            value['transcript']=value.get('raw_transcript',value['transcript'])
            storage.write_json(storage.folder(job_id)/'result.json',value)
            storage.update(job_id,transcript_preparation='full_edit')
        # The draft flag is chosen per run and never inherited from a previous one.
        storage.update(job_id, status='queued', stage='queued', error='',operation='generate',automatic_resume_attempts=0,
                       draft_on_gate_block=draft_on_gate_block,draft_mode=False)
        jobs.submit(job_id, True,reuse_generated)
    return {'job_id': job_id}


@app.post('/api/jobs/{job_id}/cancel',status_code=202)
def cancel_job(job_id:str):
    require_job(job_id)
    from app.services.job_control import request_cancel
    try:return request_cancel(job_id)
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc


@app.post('/api/jobs/{job_id}/retry',status_code=202)
def retry_job(job_id:str,draft_on_gate_block:bool=False,verification_mode:Literal['full','quick_draft','automatic']|None=None):
    with storage.lock:
        job=require_job(job_id)
        if job['status'] not in {'failed','needs_review','draft','cancelled','interrupted'}:
            raise HTTPException(409,'Бұл тапсырма әлі орындалуда немесе аяқталған.')
        if job.get('error_code')=='slide_structure' and job.get('retryable') is False:
            import hashlib
            from app.config import ROOT
            if job.get('structure_failure_planner_hash')==hashlib.sha256((ROOT/'app/services/atomic_content.py').read_bytes()).hexdigest():
                raise HTTPException(409,'The same slide structure failure repeated. Review the saved diagnostic before retrying.')
        jobs.check_capacity()
        value=jobs.read_result(job_id)
        if not value:
            raw_path=storage.folder(job_id)/'original-transcript.json'
            if raw_path.is_file():
                try:raw=Transcript.model_validate_json(raw_path.read_text(encoding='utf-8'))
                except ValueError:pass
                else:
                    value=dict(raw_transcript=raw.model_dump(),transcript=raw.model_dump(),deck=None,
                        facts=[],edited=False,slides_stale=True,cleaning_complete=False)
                    storage.write_json(storage.folder(job_id)/'result.json',value)
        resume=bool(value and value.get('transcript'))
        if not resume and not (storage.folder(job_id)/job['video_file']).is_file():
            raise HTTPException(409,'Бейне сақталмаған. Файлды қайта жүктеңіз.')
        storage.update(job_id,status='queued',stage='queued',error='',error_code='',warning='',failed_stage=None,started_at=None,finished_at=None,chunks_processed=0,chunks_total=0,automatic_resume_attempts=0,
                       draft_on_gate_block=draft_on_gate_block,draft_mode=False,
                       verification_mode=verification_mode or job.get('verification_mode','full'))
        jobs.submit(job_id,resume,True)
    return {'job_id':job_id,'resumed_transcript':resume}


@app.put('/api/jobs/{job_id}/slides')
def edit_slides(job_id: str, deck: Deck):
    if not jobs.export_lock.acquire(blocking=False):
        raise HTTPException(503,'Another PowerPoint export is in progress. Please retry shortly.')
    reserved=False
    try:
        with storage.lock:
            job, result = editable(job_id)
            # Normalize schema defaults on both sides. New optional design fields
            # must not turn a theme-only save of an older deck into a factual edit.
            previous=Deck.model_validate(result['deck'])
            before={k:v for k,v in previous.model_dump().items() if k!='theme'}
            theme_only=before=={k:v for k,v in deck.model_dump().items() if k!='theme'}
            if result['slides_stale']:
                raise HTTPException(409, 'Алдымен түзетілген мәтіннен презентацияны қайта жасаңыз.')
            from app.services.languages import check_script
            check_script(deck.lecture_title+' '+' '.join(s.title+' '+s.summary+' '+' '.join(s.bullets) for s in deck.slides),deck.language)
            education=EducationalContent.model_validate(result.get('educational_content',{}))
            from app.services.endmatter import refresh_derived
            deck=refresh_derived(deck,education,previous)
            llm.validate_sources(deck, Transcript.model_validate(result['transcript']),education)
            if result.get('quality') and result.get('deck',{}).get('slides',[{}])[0].get('layout')=='title':
                if deck.slides[0].layout!='title' or deck.slides[0].bullets:
                    raise ValueError('Keep the cover as the first slide.')
            jobs.exporting[job_id]=time.time();reserved=True
        changes=[i for i,(old,new) in enumerate(zip(previous.slides,deck.slides)) if old.model_dump()!=new.model_dump()]
        same_metadata={k:v for k,v in previous.model_dump().items() if k!='slides'}=={k:v for k,v in deck.model_dump().items() if k!='slides'}
        same_headings=[s.title for s in previous.slides]==[s.title for s in deck.slides]
        from zipfile import is_zipfile
        if same_metadata and same_headings and len(previous.slides)==len(deck.slides) and 0<len(changes)<=3 and 0 not in changes and is_zipfile(storage.folder(job_id)/'presentation.pptx'):
            from app.services.slide_revision import render_revision
            result['render_report']=render_revision(job_id,deck,changes)
        else:result['render_report']=jobs.render(job_id,deck)
        with storage.lock:
            result['deck'] = deck.model_dump()
            storage.update(job_id,template=deck.theme,last_export_seconds=result['render_report'].get('seconds'),last_export_theme_only=theme_only)
            if result.get('quality') and not theme_only:
                result['quality']['manual_edits']=True
                result['quality']['language_report']={'status':'not_rechecked_after_manual_edits','requested':deck.language}
            storage.write_json(storage.folder(job_id) / 'result.json', result)
        from app.presentation_status import verification_label
        saved_job=require_job(job_id)
        return {'saved': True, 'render_report': result['render_report'],'quality':result.get('quality'),
                'theme_only':theme_only,'deck':deck.model_dump(),
                'verification':verification_label(saved_job,result),
                'exports':export_availability(saved_job,result,publishing=True)}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    finally:
        if reserved:
            with storage.lock:jobs.exporting.pop(job_id,None)
        jobs.export_lock.release()


@app.post('/api/jobs/{job_id}/slides/{index}/regenerate',status_code=202)
def regenerate_slide(job_id:str,index:int):
    with storage.lock:
        job,value=editable(job_id)
        if value.get('slides_stale') or value.get('quality',{}).get('status')!='passed' or not value.get('deck'):
            raise HTTPException(409,'A current accepted presentation is required.')
        if not 1<=index<len(value['deck']['slides']):raise HTTPException(422,'Select a content slide.')
        selected=value['deck']['slides'][index]
        if selected.get('layout')=='references' or selected.get('recap'):
            raise HTTPException(422,'Select an educational content slide.')
        jobs.check_capacity();storage.update(job_id,status='queued',stage='queued',error='',error_code='',operation='slide_revision',slide_index=index,automatic_resume_attempts=0)
        try:jobs.submit(job_id)
        except RuntimeError as exc:
            storage.update(job_id,status='failed',stage='failed',error='Worker unavailable.',error_code='worker_unavailable',retryable=True)
            raise HTTPException(503,'Worker unavailable.') from exc
    return dict(job_id=job_id,scope='selected_slide_only',slide_index=index)


def study_result(job_id):
    job=require_job(job_id);value=jobs.read_result(job_id)
    from app.presentation_status import presentation_ready
    if job['status'] in storage.ACTIVE or not presentation_ready(value):
        raise HTTPException(409,'Study materials require a current presentation that has passed its quality gate.')
    quality=value['quality']
    if not quality.get('manual_edits') and (quality.get('content_engine')!='atomic-v1' or quality.get('language_report',{}).get('status')!='passed'):
        raise HTTPException(409,'Regenerate this presentation before creating study materials.')
    return value


@app.get('/api/jobs/{job_id}/study')
def study_materials(job_id:str):
    from app.services import study
    with storage.lock:return study.public(study.bundle(storage.folder(job_id),study_result(job_id)))


@app.post('/api/jobs/{job_id}/quiz/grade')
def grade_quiz(job_id:str,answers:QuizAnswers):
    from app.services import study
    with storage.lock:
        value=study.bundle(storage.folder(job_id),study_result(job_id))
        if not value['questions']:raise HTTPException(409,'Not enough distinct source terms to create an exercise.')
        try:grade=study.grade(value,answers.answers)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        path=storage.folder(job_id)/'quiz-attempts.json'
        attempts=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
        attempts.append(dict(created=time.time(),key=value['key'],answers=answers.answers,score=grade['score'],total=grade['total']))
        storage.write_json(path,attempts[-20:])
    return grade


def prepare_notes_export(job_id):
    from app.services import study
    result=jobs.read_result(job_id)
    from app.presentation_status import presentation_ready
    if presentation_ready(result):value=study.build(study_result(job_id))
    elif result and result.get('notes') and not result.get('notes_stale'):
        from app.models.content import VerifiedLecture
        job=require_job(job_id)
        if result['notes'].get('origin')=='deep_academic_notes':
            from app.services.academic_notes import validate_saved
            try:value=validate_saved(result['notes'],VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content']),
                Transcript.model_validate(result['transcript']),EducationalContent.model_validate(result.get('notes_education') or result.get('educational_content',{})))
            except ValueError as exc:raise HTTPException(409,str(exc)) from exc
        else:
            content=VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
            transcript=Transcript.model_validate(result['transcript'])
            value=study.from_verified(content,transcript,
                EducationalContent.model_validate(result.get('notes_education') or result.get('educational_content',{})),job.get('name','Lecture'))
            if result['notes'].get('draft_notes_format')==1 and result.get('verification_pending'):
                from app.services.notes_structure import format_quick_draft_notes
                value=format_quick_draft_notes(value,content,transcript)
        if value!=result['notes']:raise HTTPException(409,'The saved notes no longer match their sources.')
    else:raise HTTPException(409,'Source-checked notes are not available yet.')
    from app.presentation_status import draft_mode
    from app.services.draft_presentation import MARKER
    value=study.notes_for_publication(value,result.get('notes_scientific_hold_ids'))
    label=MARKER if (draft_mode(result) or result.get('verification_pending') or value.get('draft')
                     or value.get('notes_quality')=='needs_review') else None
    return value, label


@app.get('/api/jobs/{job_id}/notes.docx')
def download_notes(job_id:str):
    from app.services import study
    with storage.lock:
        try:
            value, label = prepare_notes_export(job_id)
        except (ValueError, KeyError) as exc:
            raise HTTPException(409,'Source-checked notes are not available.') from exc
        path=storage.folder(job_id)/'notes.docx'
        from app.services.source_attribution import read as read_attribution
        attribution=read_attribution(storage.folder(job_id))
        if attribution:value={**value,'source_attribution':attribution}
        try:study.write_docx(value,path,draft_label=label)
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc
    return FileResponse(path,filename='LectureFlow-notes-DRAFT-NOT-VERIFIED.docx' if label else 'LectureFlow-notes.docx',
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        headers={'X-LectureFlow-Verification':'draft-not-verified'} if label else None)


@app.get('/api/jobs/{job_id}/media')
def media(job_id: str):
    job = require_job(job_id)
    return FileResponse(storage.folder(job_id) / job['video_file'])


@app.get('/api/jobs/{job_id}/frame/{index}')
def frame(job_id: str, index: int):
    require_job(job_id)
    if not 0 <= index < 24:
        raise HTTPException(404)
    path = storage.folder(job_id) / f'frame-{index}.jpg'
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.get('/api/jobs/{job_id}/preview/{index}.png')
def slide_preview(job_id:str,index:int,v:str=''):
    job=require_job(job_id)
    if not 0<=index<144:raise HTTPException(404)
    value=jobs.read_result(job_id)
    if not value or not value.get('deck'):raise HTTPException(404,'No current slide at this index.')
    report=value.get('render_report') or {}
    if v and report.get('renderer_version')==18 and v!=report.get('pdf_sha256'):
        raise HTTPException(404,'The preview belongs to a previous export.')
    if index>=len(report.get('page_map') or value['deck']['slides']):raise HTTPException(404,'No current slide at this index.')
    from app.services.export_integrity import presentation_issues, preview_issue
    directory=storage.folder(job_id)
    if job_id in jobs.exporting or job['status'] in storage.ACTIVE or value.get('slides_stale') or presentation_issues(directory,report)['pdf']:
        raise HTTPException(404,'No current rendered preview.')
    path=directory/'preview'/f'slide-{index}.png'
    if preview_issue(path,report,index):raise HTTPException(404,'No current rendered preview.')
    return FileResponse(path,media_type='image/png',headers={'Cache-Control':'no-store'})


@app.get('/api/jobs/{job_id}/audio-review/{index}')
def audio_review(job_id:str,index:int):
    require_job(job_id)
    if not 0<=index<20000:raise HTTPException(404)
    root=storage.folder(job_id)/'audio-reanalysis'
    for prefix in ['after-cleaning','initial']:
        path=root/f'{prefix}-{index:04d}'/'audio.wav'
        if path.is_file():return FileResponse(path,media_type='audio/wav')
    # A read-only crop from saved audio works without another ASR run.
    import io, wave
    from fastapi.responses import Response
    directory=storage.folder(job_id)
    original=directory/'original-transcript.json'
    audio=directory/'audio.wav'
    if original.is_file() and audio.is_file():
        transcript=Transcript.model_validate_json(original.read_text(encoding='utf-8'))
        if index>=len(transcript.segments):raise HTTPException(404)
        segment=transcript.segments[index]
        with wave.open(str(audio),'rb') as source:
            rate=source.getframerate();start=max(0,segment.start-4)
            end=min(source.getnframes()/rate,segment.end+4)
            source.setpos(min(round(start*rate),source.getnframes()))
            frames=source.readframes(max(0,round((end-start)*rate)))
            output=io.BytesIO()
            with wave.open(output,'wb') as target:
                target.setparams(source.getparams());target.writeframes(frames)
        return Response(output.getvalue(),media_type='audio/wav')
    raise HTTPException(404,'Қайта тексеру дыбысы табылмады.')


class AudioReviewDecision(BaseModel):
    decision: Literal['confirm_original','correct','unclear']
    original_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    current_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    text: str = Field(default='',max_length=4000)


@app.get('/api/jobs/{job_id}/asr-review')
def asr_review(job_id:str):
    import hashlib
    require_job(job_id)
    directory=storage.folder(job_id)
    path=directory/'original-transcript.json'
    if not path.is_file():raise HTTPException(409,'Original ASR is unavailable.')
    original=Transcript.model_validate_json(path.read_text(encoding='utf-8'))
    result=jobs.read_result(job_id)
    current=Transcript.model_validate(result['transcript']) if result and result.get('transcript') else original
    from app.services.recovery import suspicious
    decisions_path=directory/'asr-review-decisions.json'
    decisions=json.loads(decisions_path.read_text(encoding='utf-8')) if decisions_path.is_file() else {}
    rows=[]
    for index,segment in enumerate(original.segments):
        reasons=suspicious(segment)
        if not reasons:continue
        alternatives=[]
        for prefix in ('initial','after-cleaning'):
            audit=directory/'audio-reanalysis'/f'{prefix}-audit.json'
            if audit.is_file():
                for item in json.loads(audit.read_text(encoding='utf-8')):
                    if item.get('source_id')==index:
                        alternatives.extend(h.get('text','') for h in item.get('hypotheses',[]) if h.get('text'))
        rows.append(dict(source_id=index,start=segment.start,end=segment.end,text=segment.text,
                         uncertain_words=[w.get('word','').strip() for w in segment.words
                                          if len(w.get('word','').strip())>=4 and float(w.get('probability',1))<.65],
                         reasons=reasons,alternatives=list(dict.fromkeys(alternatives)),decision=decisions.get(str(index)),
                         current_sha256=hashlib.sha256(current.segments[index].model_dump_json().encode()).hexdigest()))
    return dict(original_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),segments=rows)


@app.post('/api/jobs/{job_id}/asr-review/{index}')
def save_asr_review(job_id:str,index:int,review:AudioReviewDecision):
    import hashlib
    with storage.lock:
        job,result=editable(job_id)
        directory=storage.folder(job_id);path=directory/'original-transcript.json'
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=review.original_sha256:
            raise HTTPException(409,'Original ASR changed; reload the review.')
        original=Transcript.model_validate_json(path.read_text(encoding='utf-8'))
        if not 0<=index<len(original.segments):raise HTTPException(404)
        from app.services.recovery import suspicious
        if not suspicious(original.segments[index]):raise HTTPException(422,'Segment has no ASR review signal.')
        current=Transcript.model_validate(result['transcript'])
        if hashlib.sha256(current.segments[index].model_dump_json().encode()).hexdigest()!=review.current_sha256:
            raise HTTPException(409,'Edited transcript changed; reload the review.')
        if (current.segments[index].start,current.segments[index].end)!=(original.segments[index].start,original.segments[index].end):
            raise HTTPException(409,'Segment alignment changed.')
        text=review.text.strip() if review.decision=='correct' else original.segments[index].text
        if review.decision=='correct' and not text:raise HTTPException(422,'Correction text is required.')
        if review.decision=='unclear':text=current.segments[index].text
        decisions_path=directory/'asr-review-decisions.json'
        decisions=json.loads(decisions_path.read_text(encoding='utf-8')) if decisions_path.is_file() else {}
        decisions[str(index)]=dict(source_id=index,start=original.segments[index].start,
            end=original.segments[index].end,original=original.segments[index].text,
            original_sha256=review.original_sha256,decision=review.decision,
            proposed_text=text if review.decision=='correct' else None,reviewed_at=time.time(),
            provenance='explicit_user_audio_review')
        storage.write_json(decisions_path,decisions)
        if review.decision=='unclear':
            current.segments[index].needs_review=True
            current.segments[index].review_reason='User could not confirm the audio'
        else:
            current.segments[index].text=text
            current.segments[index].needs_review=False
            current.segments[index].review_reason=''
        result.update(transcript=current.model_dump(),edited=True,slides_stale=True,
                      notes_stale=True,cleaning_complete=True,facts=[])
        result['verification_pending']=list(dict.fromkeys([*result.get('verification_pending',[]),
            'transcript_source_binding','notes_coverage','slide_planning','scientific_critic']))
        result.pop('verified_content',None)
        storage.write_json(directory/'result.json',result)
        storage.write_json(directory/'manual-transcript.json',current.model_dump())
        export_transcript(current,directory)
        return {'saved':True,'decision':review.decision,'verification_pending':True,
                'slides_stale':result.get('slides_stale',False)}


@app.get('/api/jobs/{job_id}/draft/{kind}')
def download_draft(job_id:str,kind:str):
    """Unverified DRAFT presentation; never the verified export route."""
    from app.services import draft_presentation as draft
    names={'pptx':(draft.PPTX,'application/vnd.openxmlformats-officedocument.presentationml.presentation'),'pdf':(draft.PDF,'application/pdf')}
    if kind not in names:raise HTTPException(404)
    job=require_job(job_id)
    if job['status'] in storage.ACTIVE:raise HTTPException(409,'Processing is active. Please wait.')
    with storage.lock:
        value=jobs.read_result(job_id);directory=storage.folder(job_id)
        issue=draft.download_issue(value,directory,kind)
        if issue:raise HTTPException(409,issue)
    name,mime=names[kind]
    return FileResponse(directory/draft.DIRECTORY/name,media_type=mime,filename=f'LectureFlow-{job_id[:8]}-DRAFT-NOT-VERIFIED.{kind}',
        headers={'X-LectureFlow-Verification':'draft-not-verified'})


@app.get('/api/jobs/{job_id}/draft-preview/{index}.png')
def draft_preview(job_id:str,index:int,v:str=''):
    from app.services import draft_presentation as draft
    from app.services.export_integrity import preview_issue
    job=require_job(job_id)
    if not 0<=index<144:raise HTTPException(404)
    value=jobs.read_result(job_id);directory=storage.folder(job_id)
    if job['status'] in storage.ACTIVE or job_id in jobs.exporting or draft.download_issue(value,directory,'pdf'):
        raise HTTPException(404,'No current draft preview.')
    record=value['draft_presentation']
    report=record.get('render_report') or {}
    if v and report.get('renderer_version')==18 and v!=report.get('pdf_sha256'):
        raise HTTPException(404,'The preview belongs to a previous export.')
    path=directory/draft.DIRECTORY/f'slide-{index}.png'
    if index>=len(report.get('page_map') or record['deck']['slides']) or preview_issue(path,report,index):raise HTTPException(404)
    return FileResponse(path,media_type='image/png',headers={'Cache-Control':'no-store'})


def check_presentation_gate(job, value, *, publishing=False):
    job_id = job['id']
    if not publishing and job_id in jobs.exporting:raise HTTPException(409,'PowerPoint export is in progress. Please wait.')
    from app.presentation_status import current_assertion_issues,draft_mode
    if job.get('draft_mode') or job['status']=='draft' or draft_mode(value):
        raise HTTPException(409,'Draft mode: the verified export is blocked. Download the DRAFT · NOT VERIFIED files instead.')
    if current_assertion_issues(value):
        raise HTTPException(409,'Saved slide content requires review under the current scientific checks. Original files are preserved.')
    if job['status'] in storage.ACTIVE or not value or value.get('slides_stale'):
        raise HTTPException(409, 'Презентация әлі дайын емес немесе мәтін өзгертілді.')
    if value.get('notes_error') or value.get('notes',{}).get('notes_quality')=='needs_review':
        raise HTTPException(409,'The academic notes require review. Presentation export remains blocked.')
    if value.get('quality',{}).get('status')!='passed':
        raise HTTPException(409,'Бұл нәтиже жаңа сапа тексеруінен өтпеген. Презентацияны қайта жасаңыз.')
    quality=value['quality'];language_report=quality.get('language_report',{})
    if not quality.get('manual_edits') and quality.get('content_engine')!='atomic-v1':
        raise HTTPException(409,'Бұрынғы мазмұн тексеруі жеткіліксіз. Слайдтарды тұжырымдар реестрімен қайта жасаңыз; деректер сақталған.')
    if not quality.get('manual_edits') and (language_report.get('status')!='passed' or language_report.get('requested')!=value.get('deck',{}).get('language')):
        raise HTTPException(409,'Бұл презентация жаңа тіл тексеруінен өтпеген. Слайдтарды қайта жасаңыз; бастапқы деректер сақталған.')


def export_availability(job, value, *, publishing=False):
    from app.services.draft_presentation import download_issue
    from app.services.export_integrity import presentation_issues
    directory = storage.folder(job['id'])
    draft = bool((value or {}).get('draft_presentation'))
    if job['status'] in storage.ACTIVE or (not publishing and job['id'] in jobs.exporting):
        return dict(pptx=False, pdf=False, docx=False, pdf_issue=None, pptx_issue=None)
    artifact_check = draft
    if draft:
        issues = {kind: download_issue(value, directory, kind) for kind in ('pptx', 'pdf')}
    else:
        try:
            check_presentation_gate(job, value, publishing=publishing)
        except HTTPException as exc:
            issues = dict.fromkeys(('pptx', 'pdf'), exc.detail)
        else:
            artifact_check = True
            issues = presentation_issues(directory, value.get('render_report') or {})
    try:
        prepare_notes_export(job['id'])
    except (HTTPException, ValueError, KeyError, OSError):
        notes_ready = False
    else:
        notes_ready = True
    return dict(pptx=not issues['pptx'], pdf=not issues['pdf'], docx=notes_ready,
                pdf_issue=issues['pdf'] if artifact_check else None,
                pptx_issue=issues['pptx'] if artifact_check else None)


@app.get('/api/jobs/{job_id}/download/{kind}')
def download(job_id: str, kind: str):
    require_job(job_id)
    files = {'pptx': ('presentation.pptx', 'application/vnd.openxmlformats-officedocument.presentationml.presentation'), 'txt': ('transcript.txt', 'text/plain; charset=utf-8'), 'srt': ('transcript.srt', 'application/x-subrip; charset=utf-8'), 'raw':('original-transcript.json','application/json')}
    files['pdf']=('preview/presentation.pdf','application/pdf')
    if kind not in files:
        raise HTTPException(404)
    if kind in {'pptx','pdf'}:
        job = require_job(job_id)
        value = jobs.read_result(job_id)
        check_presentation_gate(job, value)
        from app.services.export_integrity import presentation_issues
        issue = presentation_issues(storage.folder(job_id), value.get('render_report') or {})[kind]
        if issue:
            raise HTTPException(409, issue)
    name, mime = files[kind]
    path = storage.folder(job_id) / name
    if not path.is_file():
        raise HTTPException(409, 'Файл әлі дайын емес.')
    return FileResponse(path, media_type=mime, filename=f'LectureFlow-{job_id[:8]}.{kind}')


app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')


from app.extension_api import router as extension_router
app.include_router(extension_router)

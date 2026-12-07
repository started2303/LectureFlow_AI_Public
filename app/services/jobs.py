import json
import logging
import time
import shutil
import httpx
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from app import storage
from app.config import settings
from app.models.schemas import Transcript, Deck
from app.services import video, transcription, llm
from app.services.export import export_transcript
from app.services.slides import create_pptx
from app.services.cleaning import clean_transcript,transcript_gate,merge_corrections
from app.services.content import structural_quality
from app.services.atomic_content import extract_content,generate_deck
from app.models.content import QualityError,StructureError,EducationalContent
from app.services.job_control import JobCancelled

log = logging.getLogger(__name__)
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='lectureflow')
export_lock=RLock()
exporting={}


def check_capacity():
    from fastapi import HTTPException
    if executor._shutdown:
        raise HTTPException(503, 'The worker is shutting down. Reopen LectureFlow AI.')
    if storage.active_count() >= settings.max_pending_jobs:
        raise HTTPException(503, 'Өңдеу кезегі толды. Кейінірек қайта көріңіз.')


def submit(job_id, *args):
    """Persist an actionable state even if the executor cannot accept work."""
    try:
        job=storage.get(job_id)
        from app.services import job_control
        if job and job.get('operation')=='slide_revision':
            return job_control.submit(executor,job_id,revise_slide,job['slide_index'])
        return job_control.submit(executor,job_id,process,*args)
    except RuntimeError as exc:
        storage.update(job_id, status='failed', stage='failed', error_code='worker_unavailable',
                       error='Фондық өңдеуші қолжетімсіз. Серверді қайта іске қосып, қайталаңыз.',
                       retryable=True, finished_at=time.time())
        log.exception('Worker submission failed job=%s', job_id)
        from fastapi import HTTPException
        raise HTTPException(503, 'Фондық өңдеуші қолжетімсіз. Серверді қайта іске қосыңыз.') from exc


def read_result(job_id):
    path = storage.folder(job_id) / 'result.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def unverified_places(content):
    """Every place a draft leaves unverified, for the UI list and reports."""
    places=[dict(kind='draft_gap',title=g.unit_title,reason=g.reason,source_ids=g.source_ids,
                 source_timestamps=g.source_timestamps,quote=' '.join(g.source_quotes)[:400])
            for g in getattr(content,'draft_gaps',[]) or []]
    places+=[dict(kind='needs_review',title=d.unit_title,reason='critic_or_lexical',source_ids=d.source_ids,
                  source_timestamps=d.source_timestamps,quote=' '.join(d.source_quotes)[:400])
             for d in getattr(content,'review_dispositions',[]) or []]
    return sorted(places,key=lambda p:min(p['source_timestamps'] or [0]))


def preserve_notes(previous,current):
    """A failed slide attempt must not roll back independently ready notes."""
    restored=json.loads(json.dumps(previous))
    if current.get('notes') and not current.get('notes_stale') and current.get('transcript')==previous.get('transcript'):
        for field in ['notes','notes_stale','notes_error','notes_source_content','notes_education']:
            if field in current:restored[field]=current[field]
            else:restored.pop(field,None)
    return restored


def resume_interrupted(job_ids):
    """Only jobs interrupted on this startup, with a validated text checkpoint.

    Quality failures and already failed jobs are never retried automatically.
    The persisted attempt budget also bounds repeated native/server crashes.
    """
    resumed=[]
    for job_id in job_ids:
        with storage.lock:
            job=storage.get(job_id)
            if (not job or job.get('error_code')!='server_restarted' or
                    job.get('automatic_resume_attempts',0)>=2 or
                    storage.active_count()>=settings.max_pending_jobs):continue
            # Only pre-inference interruptions can resume automatically. Any
            # later or unknown stage needs an explicit new budget authorization.
            if job.get('failed_stage') not in {'validation','audio','transcription'}:continue
            try:
                value=read_result(job_id)
                if not value or not value.get('transcript'):continue
                Transcript.model_validate(value['transcript'])
                if job.get('operation')=='slide_revision':
                    deck=Deck.model_validate(value['deck'])
                    if not 0<job.get('slide_index',0)<len(deck.slides):continue
            except (ValueError,KeyError,TypeError,OSError):
                log.warning('Invalid recovery checkpoint job=%s; retained for manual retry',job_id)
                continue
            storage.update(job_id,status='queued',stage='queued',error='',error_code='',
                automatic_resume_attempts=job.get('automatic_resume_attempts',0)+1,
                recovery='automatic_from_validated_transcript')
            try:submit(job_id,True,True)
            except Exception:
                log.exception('Automatic recovery could not be queued job=%s',job_id)
                continue
            resumed.append(job_id)
    return resumed


def render(job_id,deck):
    with export_lock:return _render(job_id,deck)


def _render(job_id, deck):
    job = storage.get(job_id)
    directory = storage.folder(job_id)
    from app.services import render_cache
    source_url=f'http://127.0.0.1:{settings.port}/workspace?job={job_id}'
    from app.services.source_attribution import read as read_attribution, credit_pptx
    signature=render_cache.key(deck,source_url) if settings.render_previews and not read_attribution(directory) else None
    images = {}
    for index, slide in enumerate(deck.slides) if settings.allow_video_frames and job.get('media_kind') != 'tab_audio' else []:
        if slide.origin=='lecture' and slide.image_timestamp is None and index>0 and len(images)<2 and len(slide.bullets)<=2 and sum(map(len,slide.bullets))<280 and (directory/job['video_file']).is_file():
            result=read_result(job_id)
            candidates=(result or {}).get('transcript',{}).get('segments',[])
            segment=next((s for s in candidates if any(abs(s['start']-t)<.1 for t in slide.source_timestamps)),None)
            if segment:slide.image_timestamp=(segment['start']+segment['end'])/2
        if slide.image_timestamp is not None and len(images) < 2:
            path = directory / f'frame-{index}.jpg'
            video.extract_frame(directory / job['video_file'], path, slide.image_timestamp)
            images[index] = path
    from uuid import uuid4
    started=time.monotonic();staging=directory/('.render-'+uuid4().hex);staging.mkdir()
    try:
        from app.services.export_integrity import check_render, digest, publish
        report=render_cache.restore(directory,signature,deck,target=staging) if signature and not images else None
        if not report:
            pages=create_pptx(deck,staging/'presentation.pptx',images,source_url)
            credit_pptx(staging/'presentation.pptx',directory)
            report=dict(status='not_run',reason='Rendered previews explicitly disabled',
                        pptx_sha256=digest(staging/'presentation.pptx'),page_map=pages,renderer_version=18)
            if settings.render_previews:
                from app.services.slide_rendering import render_and_check
                report=render_and_check(staging/'presentation.pptx',deck,staging/'preview',page_map=pages)
        if report['status']=='passed':
            check_render(staging,report)
        from app.services.job_control import checkpoint
        checkpoint('export_commit')
        files=[('presentation.pptx','presentation.pptx')]
        if report['status']=='passed':
            files.extend((f'preview/{path.name}',f'preview/{path.name}') for path in (staging/'preview').iterdir() if path.is_file())
        report['previous_export']=publish(staging,directory,files)
        if signature and not images and report.get('status')=='passed' and not report.get('cache_hit'):
            try:render_cache.save(directory,signature,deck)
            except OSError:log.warning('Export cache could not be saved; validated export retained',exc_info=True)
        return {**report,'seconds':round(time.monotonic()-started,3)}
    except Exception:
        failure=staging/'preview'/'render-failure.json'
        if failure.is_file():storage.write_json(directory/'last-render-failure.json',json.loads(failure.read_text(encoding='utf-8')))
        raise
    finally:
        if staging.resolve().parent!=directory.resolve():raise ValueError('Unsafe staging cleanup path')
        shutil.rmtree(staging,ignore_errors=True)


def load_saved_notes(directory,previous,content,transcript,education):
    """Reuse only the exact completed notes and coverage from this job."""
    from app.services import academic_notes
    saved=json.loads((directory/'academic-notes.json').read_text(encoding='utf-8'))
    coverage=json.loads((directory/'notes-coverage-report.json').read_text(encoding='utf-8'))
    if (saved!=previous or saved.get('coverage')!=coverage or
            saved.get('notes_quality')!=coverage.get('status') or coverage.get('technical_failures')):
        raise ValueError('Saved notes or coverage differ from the completed run')
    academic_notes.validate_saved(saved,content,transcript,education)
    return saved


def process(job_id, regenerate=False,reuse_generated=False,reuse_saved_notes=False):
    from app.services.resource_profile import monitor
    if reuse_saved_notes and (not regenerate or not settings.deep_academic_notes):
        raise ValueError('Saved notes can be reused only for a saved deep-notes job')
    with monitor(job_id),llm.model_session():
        _process(job_id,regenerate,reuse_generated,reuse_saved_notes)


def revise_slide(job_id,index):
    """Improve only the selected composition, preserving immutable assertions."""
    from app.services.layout_engine import improve_layout,compose
    from app.services.slide_critic import inspect_claims
    from app.services.slide_revision import render_revision
    started=time.monotonic();audit_token=llm.AUDIT_DIRECTORY.set(storage.folder(job_id))
    try:
        storage.update(job_id,status='running',stage='quality',stage_durations={},started_at=time.time(),finished_at=None,error='',cache_hits=['transcript','source_analysis','other_slides'])
        value=read_result(job_id);deck=Deck.model_validate(value['deck']);slide=deck.slides[index]
        if slide.layout=='references' or slide.recap:raise ValueError('Select an educational content slide')
        old=slide.model_dump()
        proof=[s['text'] for s in value['transcript']['segments'] if s['start'] in slide.source_timestamps]
        candidates=[dict(item_id=i,claim=text,evidence=proof) for i,text in enumerate(slide.bullets)] if slide.origin=='lecture' else []
        with llm.model_session():
            critic=inspect_claims(candidates,settings.verification_model)
        rejected=[f for f in critic['findings'] if f['verdict']!='clear']
        value['slide_critic_report']=dict(slide_index=index,**critic)
        if rejected:
            value['quality']['status']='needs_review'
            value['quality']['issues']=[f['reason'] for f in rejected]
            storage.write_json(storage.folder(job_id)/'result.json',value)
            storage.update(job_id,status='needs_review',stage='quality',error='Selected slide needs scientific review; sources and previous artifact preserved.',error_code='slide_critic',finished_at=time.time())
            return
        deck.slides[index]=improve_layout(slide)
        education=EducationalContent.model_validate(value.get('educational_content',{}))
        llm.validate_sources(deck,Transcript.model_validate(value['transcript']),education)
        storage.update(job_id,stage='pptx');report=render_revision(job_id,deck,index)
        storage.write_json(storage.folder(job_id)/('slide-revision-'+str(time.time_ns())+'.json'),dict(index=index,
            before=old,after=deck.slides[index].model_dump(),composition=compose(deck.slides[index]).report(),critic=critic,
            scope='selected_slide_only',facts_changed=False,seconds=round(time.monotonic()-started,3)))
        value.update(deck=deck.model_dump(),render_report=report)
        storage.write_json(storage.folder(job_id)/'result.json',value)
        storage.update(job_id,status='completed',stage='completed',error='',finished_at=time.time())
    except JobCancelled:
        raise
    except Exception as exc:
        log.exception('Selected-slide revision failed job=%s',job_id)
        storage.update(job_id,status='failed',stage='failed',error='Selected slide could not be improved; the previous presentation is preserved. '+str(exc)[:250],error_code='slide_revision',retryable=False,finished_at=time.time())
    finally:llm.AUDIT_DIRECTORY.reset(audit_token)


def finalize_draft(job_id, result, reviewed_content, transcript, language, *, recovery_limited=False,
                   fallback_reason=None):
    """Publish a DRAFT from the caller's scientifically eligible claim registry."""
    from app.services.draft_slide_planning import plan as plan_draft
    from app.services import draft_presentation

    job=storage.get(job_id)
    directory=storage.folder(job_id)
    approved_ids={c.id for c in reviewed_content.claims if c.duplicate_of is None}
    pending=approved_ids.intersection(result.get('content_review_pending_claim_ids',[]))
    try:
        deck,diagnostic=plan_draft(reviewed_content,transcript,language,pending_claim_ids=pending)
    except ValueError as exc:
        raise QualityError('Draft slide validation blocked publication: '+str(exc)) from exc
    if job.get('template','auto')!='auto':
        deck.theme=job['template']
    storage.write_json(directory/'draft-slide-plan.json',diagnostic)
    storage.write_json(directory/'lecture-coverage.json',diagnostic['coverage'])
    result['coverage_report']=diagnostic['coverage']
    places=unverified_places(reviewed_content)
    places.extend(dict(kind='excluded_claim',title=item['text'],reason=item['reason'],
                       source_ids=item['source_ids'],source_timestamps=item['source_timestamps'],quote=item['text'])
                  for item in diagnostic['omitted_claims'])
    places.extend(dict(kind='coverage_gap',title=item['title'],reason=item['status'],
                       source_ids=item['source_ids'],source_timestamps=item['source_timestamps'],quote='')
                  for item in diagnostic['coverage']['units'] if item['status']!='covered')
    gate='automatic_quality_fallback' if fallback_reason else 'draft_slide_planning'
    result['draft_mode']=dict(enabled=True,gate=gate,blocked_by_formal_error=False,
        draft_gaps=[g.model_dump() for g in reviewed_content.draft_gaps],
        unverified_places=places,shown_claim_ids=diagnostic['shown_claim_ids'])
    reason='Source coverage and Content Approval remain incomplete; see draft-slide-plan.json.'
    if fallback_reason:
        result['draft_mode']['pending_checks']=['full_verification']
        reason=fallback_reason
    elif job.get('verification_mode')=='quick_draft':
        result['draft_mode']['pending_checks']=result['verification_pending']
        reason='Quick Draft: full notes and presentation verification are pending.'
    elif recovery_limited:
        result['draft_mode']['pending_checks']=['academic_reconsideration_or_coverage_recovery']
        reason='The local inference budget stopped additional academic review or coverage recovery. The draft contains only reviewed slide claims; see draft-slide-plan.json.'
    storage.update(job_id,stage='pptx')
    with export_lock:
        from types import SimpleNamespace
        draft=draft_presentation.build(directory,deck,SimpleNamespace(checks=diagnostic['checks']),reason,result,
            f'http://127.0.0.1:{settings.port}/workspace?job={job_id}')
    result['draft_presentation']=draft
    if draft['status']!='draft_needs_review':
        raise QualityError('Draft PPTX rendering failed: '+draft.get('error','unknown error'))
    quality=dict(status='draft',draft_mode=True,issues=[reason],checks=diagnostic['checks'],
        rule='Only source-grounded displayed claims; omitted claims and coverage gaps remain needs_review.')
    result.update(deck=None,slides_stale=True,quality=quality)
    storage.write_json(directory/'quality-report.json',quality)
    storage.write_json(directory/'result.json',result)
    storage.update(job_id,status='draft',stage='pptx',error=reason,error_code='draft_only',
        retryable=False,failed_stage='quality' if fallback_reason else None,draft_mode=True,structure_failure_count=0,
        warning='DRAFT ? NOT VERIFIED: '+str(len(places))+' places require review.')


def _process(job_id, regenerate=False,reuse_generated=False,reuse_saved_notes=False):
    audit_token=None
    previous_result=None
    written=None
    draft_records=[]  # Only a draft built by THIS run survives a quality failure.
    reuse_token=llm.REUSE_GENERATED.set(reuse_generated)
    try:
        job = storage.update(job_id, status='running', stage='validation', error='',error_code='',retryable=False,
            started_at=time.time(),finished_at=None,failed_stage=None,chunks_processed=0,chunks_total=0,
            stage_durations={},llm_model=settings.ollama_model,verification_model=settings.verification_model,draft_mode=False)
        directory = storage.folder(job_id)
        # Draft mode is an explicit per-run choice stored on the job record.
        quick_draft=job.get('verification_mode')=='quick_draft'
        draft_flag=quick_draft or job.get('draft_on_gate_block') is True
        if regenerate and (directory/'result.json').is_file():
            archive=directory/'versions'/str(time.time_ns());archive.mkdir(parents=True)
            for name in ['result.json','presentation.pptx','quality-report.json','educational-content.json','clean-transcript.json','manual-transcript.json','first-clean-transcript.json','first-clean-audit.json','atomic-claims.json','presentation-plan.json','presentation-claims.json','inference-session.json','budget-report.json','llm-profile.json']:
                if (directory/name).is_file():shutil.copy2(directory/name,archive/name)
            for name in ['audio-reanalysis','preview','draft']:
                if (directory/name).is_dir():shutil.copytree(directory/name,archive/name)
        audit_token=llm.AUDIT_DIRECTORY.set(directory)
        if settings.ollama_autostart:
            from app.services.ollama_service import ensure
            storage.write_json(directory/'ollama-readiness.json',ensure())
        if not regenerate:
            source = directory / job['video_file']
            probe_options = {}
            if job.get('extension_request_key') and job.get('media_kind') in {'download', 'tab_audio'}:
                probe_options['min_duration_seconds'] = min(settings.min_duration_seconds, settings.extension_min_duration_seconds)
            if job.get('media_kind') == 'tab_audio':
                source = video.finalize_tab_audio(source)
                duration = video.probe(source, allow_audio_only=True, **probe_options)
            else:
                duration = video.probe(source, **probe_options)
            storage.update(job_id, duration=duration)
            storage.update(job_id, stage='audio')
            audio = directory / 'audio.wav'
            video.extract_audio(source, audio)
            storage.update(job_id, stage='transcription')
            transcript = transcription.transcribe(audio, job['speech_language'], lambda device: storage.update(job_id, device=device),job.get('domain_hint',''))
            storage.update(job_id,asr_model=transcript.model)
            storage.write_json(directory / 'original-transcript.json', transcript.model_dump())
            result = {'raw_transcript':transcript.model_dump(),'transcript': transcript.model_dump(), 'deck': None, 'facts': [], 'edited': False, 'slides_stale': True,'cleaning_complete':False}
            storage.write_json(directory / 'result.json', result)
            export_transcript(transcript, directory)
        else:
            result = read_result(job_id)
            saved_notes=result.get('notes') if reuse_saved_notes else None
            if result.get('deck') and not result.get('slides_stale'):
                previous_result=json.loads(json.dumps(result))
            transcript = Transcript.model_validate(result.get('raw_transcript',result['transcript']) if not result.get('cleaning_complete') and not result.get('edited') else result['transcript'])
        result['deck']=None;result['slides_stale']=True
        result.pop('quality',None);result.pop('draft_mode',None)
        storage.write_json(directory/'result.json',result)
        if not result.get('cleaning_complete') and not result.get('edited'):
            audio=directory/'audio.wav'
            if settings.asr_reanalysis and audio.is_file():
                from app.services.recovery import reanalyze
                storage.update(job_id,stage='reanalysis')
                transcript,acoustic_audit=reanalyze(audio,transcript,directory/'audio-reanalysis',
                    lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total),job.get('domain_hint',''))
                result['acoustic_transcript']=transcript.model_dump()
                result['audio_review_indices']=[item['source_id'] for item in acoustic_audit]
                storage.write_json(directory/'result.json',result)
            storage.update(job_id,stage='cleaning',warning=transcript.warning,device=transcript.device)
            try:
                target=transcript.language
                preparation=job.get('transcript_preparation',settings.transcript_preparation)
                from app.services.cleaning import prepare_evidence
                cleaner=prepare_evidence if preparation=='evidence_first' else clean_transcript
                transcript,audit=cleaner(transcript,lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total),target_language=target)
                storage.write_json(directory/'first-clean-transcript.json',transcript.model_dump())
                storage.write_json(directory/'first-clean-audit.json',audit)
                if preparation=='full_edit' and settings.asr_reanalysis and settings.asr_reanalysis_rounds>1 and audio.is_file():
                    flagged=[i for i,s in enumerate(transcript.segments) if s.needs_review]
                    if flagged and llm.release_for_asr():
                        from app.services.recovery import reanalyze
                        baseline=Transcript.model_validate(result.get('acoustic_transcript',result['raw_transcript']))
                        storage.update(job_id,stage='reanalysis')
                        recovered,second_audit=reanalyze(audio,baseline,directory/'audio-reanalysis',
                            lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total),
                            job.get('domain_hint',''),indices=flagged,round_name='after-cleaning')
                        accepted=[entry['source_id'] for entry in second_audit if entry['accepted']]
                        result['audio_review_indices']=sorted(set(result.get('audio_review_indices',[]))|set(flagged))
                        if accepted:
                            storage.update(job_id,stage='cleaning')
                            corrected,corrections=clean_transcript(recovered,
                                lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total),target_language=target,indices=accepted)
                            transcript=merge_corrections(transcript,corrected,accepted)
                            combined={entry['source_id']:entry for entry in audit}
                            combined.update({entry['source_id']:entry for entry in corrections})
                            audit=[combined[i] for i in sorted(combined)]
                            result['acoustic_transcript']=recovered.model_dump()
            except ValueError as exc:
                raise QualityError('Мәтінді сенімді түзету мүмкін болмады. Бастапқы ASR сақталды; бейнемен салыстырып тексеріңіз. '+str(exc)[:500]) from exc
            storage.write_json(directory/'cleaning-audit.json',audit)
            storage.write_json(directory/'clean-transcript.json',transcript.model_dump())
            result.update(transcript=transcript.model_dump(),cleaning_complete=True,transcript_preparation=preparation)
            storage.write_json(directory/'result.json',result)
            export_transcript(transcript,directory)
        transcript_gate(transcript)
        if settings.visual_analysis and job.get('media_kind') != 'tab_audio' and not (regenerate and result.get('visual_evidence')) and job.get('video_file') and (directory/job['video_file']).is_file():
            storage.update(job_id,stage='visual')
            from app.services.visual_evidence import analyze as analyze_visual
            result['visual_evidence']=analyze_visual(directory/job['video_file'],transcript,directory)
            storage.write_json(directory/'result.json',result)
        storage.update(job_id, stage='concepts', warning=transcript.warning, device=transcript.device)
        language = transcript.language if job['presentation_language'] == 'source' else job['presentation_language']
        if quick_draft:
            language=transcript.language
        from app.services import pipeline_cache
        signature=pipeline_cache.key(transcript)
        cached=pipeline_cache.read(directory,signature,transcript)
        storage.update(job_id,cache_hits=[])
        try:
            if cached:
                content=cached
                storage.update(job_id,cache_hits=['source_analysis'])
            else:
                options={'draft_on_gate_block':True} if draft_flag or job.get('verification_mode')=='automatic' else {}
                if quick_draft:options['quick_draft']=True
                from app.services.concept_audit import record_concept_audit
                with record_concept_audit(directory) as audit:
                    content=extract_content(transcript,lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total),
                        audit,**options)
                if not quick_draft:pipeline_cache.write(directory,signature,content)
        except StructureError:
            raise
        except ValueError as exc:
            raise QualityError('Ұғымдарды дәлелмен тексеру мүмкін болмады. Мәтінді тексеріңіз. '+str(exc)[:700]) from exc
        storage.write_json(directory/'verified-content.json',content.model_dump())
        result.update(facts=[c.model_dump() for c in content.concepts],verified_content=content.model_dump())
        draft_gaps=list(getattr(content,'draft_gaps',[]) or [])
        result.pop('draft_mode',None)
        if draft_gaps:
            # Recorded before any later stage, so every exit keeps it visible
            # and the verified export stays blocked (presentation_status).
            result['draft_mode']=dict(enabled=True,gate='concepts',blocked_by_formal_error=False,
                draft_gaps=[g.model_dump() for g in draft_gaps],unverified_places=unverified_places(content))
        from app.services.lecture_coverage import analyze as analyze_coverage
        if not quick_draft:
            result['coverage_report']=analyze_coverage(content,transcript)
            storage.write_json(directory/'lecture-coverage.json',result['coverage_report'])
        storage.write_json(directory/'result.json',result)
        education=EducationalContent(language=language)
        if not quick_draft and settings.educational_enrichment and job.get('mode','academic')=='academic':
            from app.services.education import enrich
            storage.update(job_id,stage='education')
            education=enrich(content,language,lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total))
        storage.write_json(directory/'educational-content.json',education.model_dump())
        result['educational_content']=education.model_dump()
        from app.services.study import from_verified
        result['notes']=from_verified(content,transcript,education,job.get('name','Lecture'))
        if quick_draft:
            from app.services.notes_structure import format_quick_draft_notes
            result['notes']=format_quick_draft_notes(result['notes'],content,transcript)
            result['coverage_report']=result['notes']['coverage']
            storage.write_json(directory/'lecture-coverage.json',result['coverage_report'])
            result['verification_pending']=['source_coverage_recovery','deep_notes_source_binding','deep_notes_scientific_critic',
                'full_notes_coverage','full_presentation_verification','applicable_content_approval']
        else:
            result.pop('verification_pending',None)
        result.update(notes_source_content=content.model_dump(),notes_education=education.model_dump())
        result['notes_stale']=False
        storage.write_json(directory/'verified-notes.json',result['notes'])
        storage.write_json(directory/'result.json',result)
        if settings.deep_academic_notes and not quick_draft:
            storage.update(job_id,stage='notes')
            from app.services import academic_notes
            notes_budget_error=None
            try:
                if reuse_saved_notes:
                    result['notes']=load_saved_notes(directory,saved_notes,content,transcript,education)
                else:
                    result['notes']=academic_notes.build(content,transcript,education,job.get('name','Lecture'),directory,
                        lambda done,total:storage.update(job_id,chunks_processed=done,chunks_total=total))
                    if result['notes'].get('origin')=='deep_academic_notes':
                        from app.services.notes_structure import export_docx
                        export_docx(result['notes'],directory/'notes.docx')
                    result.pop('notes_error',None)
            except (ValueError,httpx.HTTPError,llm.LocalInferenceError) as exc:
                if reuse_saved_notes:
                    raise QualityError('Saved notes failed provenance or coverage validation: '+str(exc)) from exc
                # Ready source-checked notes and a good presentation remain
                # usable independently; a failed deep rewrite is never hidden.
                result['notes_error']=str(exc)
                if getattr(exc,'code',None)=='inference_budget':notes_budget_error=exc
                storage.write_json(directory/'academic-notes-failure.json',dict(status='needs_review',error=str(exc)))
                log.warning('Detailed notes unavailable job=%s: %s',job_id,exc)
            storage.write_json(directory/'verified-notes.json',result['notes'])
            storage.write_json(directory/'result.json',result)
            failures=result.get('notes',{}).get('coverage',{}).get('technical_failures',[])
            budget_failure=next((f for f in failures if f.get('error_code')=='inference_budget'),None)
            if notes_budget_error is not None:raise notes_budget_error
            if budget_failure:
                raise llm.LocalInferenceError('inference_budget',budget_failure['reason'],False)
        # Notes under review do not skip slide verification: the deck still
        # passes every slide gate below, and is then saved only as a DRAFT.
        notes_review=bool(result.get('notes_error') or result.get('notes',{}).get('notes_quality')=='needs_review')
        # Documented lecturer errors and shown-but-unspoken values are never
        # verified: the deck may be produced only as a DRAFT.
        unverified_limits=[f'{l.kind} {l.source_ids}' for l in getattr(content,'source_limitations',[])
                           if l.kind in {'source_inaccuracy','requires_visual_context'}]
        unverified_limits+=[f'needs_review {d.source_ids}' for d in getattr(content,'review_dispositions',[]) or []]
        unverified_limits+=[f'draft_gap {g.source_ids}' for g in draft_gaps]
        storage.update(job_id,stage='quality')
        from app.services.academic_writing import AcademicRecoveryBudgetExhausted,write_claims,editorial_gate
        from app.services import academic_cache
        writing_signature=None
        written=None
        recovery_limited=False
        if not quick_draft or (directory/'academic-cache.json').is_file():
            writing_signature=academic_cache.key(signature)
            written=academic_cache.read(directory,writing_signature,transcript)
        if written:
            storage.update(job_id,cache_hits=storage.get(job_id).get('cache_hits',[])+['academic_writing'])
        elif quick_draft:
            # The source-checked registry is sufficient for deterministic draft planning.
            # Do not write it as an academic rewrite checkpoint.
            written=content
        else:
            try:
                written=write_claims(content,transcript,directory,source_signature=signature)
            except AcademicRecoveryBudgetExhausted as exc:
                if not draft_flag:
                    raise
                from app.services.performance import record_budget_refusal
                budget=record_budget_refusal(directory,storage.get(job_id),llm.MODEL_SESSION.get() or {})
                storage.update(job_id,budget=budget)
                recovery_limited=True
                written=exc.reviewed_content
            else:
                academic_cache.write(directory,writing_signature,written,transcript)
        writing_report=directory/'academic-writing.json'
        if not quick_draft and writing_report.is_file():
            report=json.loads(writing_report.read_text(encoding='utf-8'))
            if report.get('source_signature')==signature and report.get('scientific_hold_ids'):
                result['notes_scientific_hold_ids']=report['scientific_hold_ids']
                notes_review=True
                storage.write_json(directory/'result.json',result)
        if draft_flag:
            try:
                finalize_draft(job_id, result, written, transcript, language, recovery_limited=recovery_limited)
            except QualityError:
                if result.get('draft_presentation'):
                    draft_records.append(result['draft_presentation'])
                raise
            return
        from app.services import presentation_checkpoint
        plan_signature=presentation_checkpoint.key(writing_signature,written,language,education)
        planned=presentation_checkpoint.read(directory,plan_signature,written,transcript,education,language)
        if planned:
            deck,report=planned
            storage.update(job_id,cache_hits=storage.get(job_id).get('cache_hits',[])+['verified_presentation'])
        else:
            deck,report=generate_deck(written,transcript,language)
            if job.get('template','auto')!='auto':deck.theme=job['template']
            if education.additions:
                from app.services.education import append_to_deck
                deck=append_to_deck(deck,education)
                structural_quality(deck,transcript,education)
                from app.services.languages import verify_deck_language,LanguageQualityError
                try:
                    report.language_report=verify_deck_language(deck)
                except LanguageQualityError:
                    raise
                except ValueError as exc:
                    raise QualityError('Final slide language verification failed: '+str(exc)) from exc
            from app.services.endmatter import append_endmatter
            deck=append_endmatter(deck,education)
            # A mechanical copy of the first and last assertions is not a summary.
            deck.slides=[s for s in deck.slides if not s.recap]
        from app.services.presentation_design import inspect_design,select_theme
        editorial=editorial_gate(deck)
        storage.write_json(directory/'editorial-report.json',editorial)
        if editorial['status']!='passed':
            raise QualityError('Academic editorial quality gate blocked slides: '+json.dumps(editorial['issues'],ensure_ascii=False)[:900])
        if 'academic_editorial_quality' not in report.checks:report.checks.append('academic_editorial_quality')
        result['coverage_report']=analyze_coverage(content,transcript,deck)
        storage.write_json(directory/'lecture-coverage.json',result['coverage_report'])
        if result['coverage_report']['missing_units']:
            raise QualityError('Presentation omits verified source learning units: '+
                str(result['coverage_report']['missing_source_ids']))
        structural_quality(deck,transcript,education)
        deck.theme=select_theme(deck,job.get('template','auto'))
        from app.services.storyboard import compiled_storyboard
        storage.write_json(directory/'storyboard.json',compiled_storyboard(deck))
        report.design_report=inspect_design(deck)
        storage.write_json(directory/'design-report.json',report.design_report)
        storage.write_json(directory/'quality-report.json',report.model_dump())
        storage.write_json(directory/'draft-deck.json',deck.model_dump())
        if not draft_gaps:presentation_checkpoint.write(directory,plan_signature,deck,report)
        if result.get('content_review_pending_claim_ids'):
            raise QualityError('Content Approval is pending for this job; VERIFIED export is blocked.')
        if notes_review or unverified_limits:
            from app.services import draft_presentation
            storage.update(job_id,stage='pptx')
            reasons=([result.get('notes_error') or 'Academic notes have unresolved coverage findings; see notes-coverage-report.json.'] if notes_review else [])
            if unverified_limits:reasons.append('Unverified source limitations: '+', '.join(unverified_limits))
            reason=' '.join(reasons)
            with export_lock:
                draft=draft_presentation.build(directory,deck,report,reason,result,
                    f'http://127.0.0.1:{settings.port}/workspace?job={job_id}')
            result['draft_presentation']=draft;draft_records.append(draft)
            storage.write_json(directory/'result.json',result)
            if draft_gaps and draft['status']=='draft_needs_review':
                # Draft mode ends here as a DRAFT: never rendered, never verified.
                quality=dict(status='draft',draft_mode=True,issues=[reason],checks=list(report.checks),
                    rule='Draft mode: unverified places are quoted for review; the verified export is blocked.')
                storage.write_json(directory/'quality-report.json',quality)
                result.update(deck=None,slides_stale=True,quality=quality)
                storage.write_json(directory/'result.json',result)
                storage.update(job_id,status='draft',stage='quality',error=reason[:1500],error_code='draft_only',retryable=False,
                    failed_stage='concepts',draft_mode=True,structure_failure_count=0,
                    warning='DRAFT · NOT VERIFIED: '+str(len(result['draft_mode']['unverified_places']))+' places require review.')
                return
            storage.update(job_id,stage='notes')
            raise QualityError(reason+' Verified presentation export remains blocked; '
                + ('an unverified DRAFT presentation was generated separately.' if draft['status']=='draft_needs_review'
                   else 'the unverified draft could not be rendered: '+draft.get('error','')))
        storage.update(job_id, stage='pptx')
        render_report=render(job_id, deck)
        if render_report and render_report.get('status')=='passed':report.checks.append('actual_pptx_render')
        storage.write_json(directory/'quality-report.json',report.model_dump())
        result.update(deck=deck.model_dump(),quality=report.model_dump(),slides_stale=False,render_report=render_report,educational_content=education.model_dump())
        result.pop('draft_presentation',None)  # The verified export supersedes any draft.
        storage.write_json(directory / 'result.json', result)
        storage.update(job_id,stage='study')
        from app.services.study import bundle
        bundle(directory,result)
        notes_warning=(result.get('notes_error') or ('Detailed notes have incomplete passage coverage; see the notes quality report.'
                       if result.get('notes',{}).get('notes_quality')=='needs_review' else ''))
        storage.update(job_id, status='completed', stage='completed', error='', structure_failure_count=0,
                       warning=' '.join(w for w in [transcript.warning, deck.warning,notes_warning] if w))
    except JobCancelled:
        raise
    except QualityError as exc:
        from app.services.languages import LanguageQualityError
        log.warning('Quality gate blocked job=%s stage=%s',job_id,storage.get(job_id).get('stage'))
        if (storage.get(job_id).get('verification_mode')=='automatic' and draft_records
                and draft_records[-1].get('status')=='draft_needs_review'):
            saved=read_result(job_id)
            if saved:
                reason='Full verification blocked: '+str(exc)
                saved['draft_presentation']=draft_records[-1]
                saved['draft_mode']={**saved.get('draft_mode',{}),'enabled':True,
                                     'gate':'automatic_quality_fallback','pending_checks':['full_verification']}
                saved.update(deck=None,slides_stale=True,
                    quality=dict(status='draft',draft_mode=True,issues=[reason]))
                storage.write_json(directory/'quality-report.json',saved['quality'])
                storage.write_json(directory/'result.json',saved)
                storage.update(job_id,status='draft',stage='pptx',error=reason[:1500],
                    error_code='draft_only',retryable=False,failed_stage='quality',draft_mode=True)
                return
        fallback_issue=None
        if (storage.get(job_id).get('verification_mode')=='automatic'
                and written is not None and not draft_flag and not (directory/'draft').exists()):
            saved=read_result(job_id)
            if saved:
                try:
                    finalize_draft(job_id,saved,written,transcript,language,
                                   fallback_reason='Full verification blocked: '+str(exc))
                    return
                except (QualityError,ValueError,TypeError,OSError) as fallback_error:
                    fallback_issue=str(fallback_error).removeprefix('Draft PPTX rendering failed: ')
        report={'status':'needs_review','issues':[str(exc)]}
        if fallback_issue:
            log.warning('Automatic Draft fallback unavailable job=%s: %s',job_id,fallback_issue)
            report['issues'].append('Automatic Draft fallback: '+fallback_issue[:600])
        if isinstance(exc,LanguageQualityError):report['language_report']=exc.report
        storage.write_json(storage.folder(job_id)/'quality-report.json',report)
        result=read_result(job_id)
        if result:
            if previous_result:
                result=preserve_notes(previous_result,result)
                result['last_attempt_quality']=report
            else:result.update(deck=None,slides_stale=True,quality=report)
            # A draft from an earlier run must not outlive a newer failed attempt.
            if draft_records:result['draft_presentation']=draft_records[-1]
            else:result.pop('draft_presentation',None)
            storage.write_json(storage.folder(job_id)/'result.json',result)
        failed_stage=storage.get(job_id).get('stage')
        # During concepts, StructureError describes source coverage.
        structure=isinstance(exc,StructureError) and failed_stage!='concepts'
        failures=0
        if structure:
            import hashlib
            # Reset the counter when the input, diagnosis or planner changes.
            from app.config import ROOT
            planner=ROOT/'app/services/atomic_content.py'
            planner_hash=hashlib.sha256(planner.read_bytes()).hexdigest()
            fingerprint=hashlib.sha256((str(locals().get('signature'))+'\n'+str(exc)+'\n'+planner_hash).encode()).hexdigest()
            previous=storage.get(job_id)
            failures=(previous.get('structure_failure_count',0)+1 if previous.get('structure_failure_fingerprint')==fingerprint else 1)
            storage.update(job_id,structure_failure_fingerprint=fingerprint,structure_failure_count=failures,structure_failure_planner_hash=planner_hash)
        quality_code=('transcription_quality' if failed_stage in {'transcription','cleaning','reanalysis'} else
                      'notes_quality' if failed_stage in {'education','notes','study'} else 'content_quality')
        storage.update(job_id,status='needs_review',stage='quality',error='\n'.join(report['issues']),error_code='language_quality' if isinstance(exc,LanguageQualityError) else 'slide_structure' if structure else quality_code,retryable=structure and failures<2,structure_failure_count=failures,
            failed_stage=failed_stage,warning='Слайдтарды қайта жасаңыз; мәтінді қайта жазу қажет емес.' if structure else 'Сенімсіз тұстарды тексеріңіз. Сапасыз PPTX жасалған жоқ.')
    except llm.LocalInferenceError as exc:
        log.exception('Local inference failed for job %s',job_id)
        if exc.code=='inference_budget':
            from app.services.performance import record_budget_refusal
            budget=record_budget_refusal(directory,storage.get(job_id),llm.MODEL_SESSION.get() or {})
            storage.update(job_id,budget=budget)
        storage.update(job_id,status='failed',stage='failed',error=str(exc),error_code=exc.code,retryable=exc.retryable,failed_stage=storage.get(job_id).get('stage'))
    except Exception as exc:
        stage = storage.get(job_id).get('stage')
        log.exception('Job %s failed stage=%s', job_id, stage)
        messages = {'validation': 'Бейне оқылмады. Файл зақымдалмағанын және дыбыс жолын тексеріңіз.',
                    'audio': 'FFmpeg дыбысты бөле алмады. Бейненің дыбыс жолын тексеріңіз.',
                    'transcription': 'Whisper сөйлеуді тани алмады. Жергілікті модель мен дыбысты тексеріңіз.',
                    'pptx': 'PPTX файлын жасау мүмкін болмады. Бос орынды және файлға жазу рұқсатын тексеріп, қайта көріңіз.'}
        message = str(exc) if isinstance(exc, ValueError) else messages.get(stage, 'Өңдеу орындалмады. data/app.log журналын тексеріңіз.')
        storage.update(job_id, status='failed', stage='failed', error=message[:1500],error_code=stage or 'processing',retryable=True,failed_stage=stage)
    finally:
        # A draft never brings back an earlier verified deck next to it.
        if previous_result and storage.get(job_id).get('status') not in {'completed','draft'}:
            current=read_result(job_id) or {}
            if current.get('deck') is None:
                restored=preserve_notes(previous_result,current)
                restored['last_attempt_quality']=current.get('quality')
                storage.write_json(storage.folder(job_id)/'result.json',restored)
        storage.update(job_id,finished_at=time.time())
        final = storage.get(job_id)
        try:
            from app.services.performance import inference_profile,budget_status
            session=llm.MODEL_SESSION.get()
            if session:storage.write_json(storage.folder(job_id)/'inference-session.json',
                {k:session[k] for k in ['started_at','requests','generated_cache_hits','review_cache_hits'] if k in session})
            storage.write_json(storage.folder(job_id)/'llm-profile.json',inference_profile(storage.folder(job_id),final['started_at']))
            storage.write_json(storage.folder(job_id)/'pipeline-performance.json',budget_status(final))
        except (OSError,ValueError,TypeError):log.exception('Could not save inference profiling for %s',job_id)
        log.info('Job end job=%s status=%s seconds=%.3f asr=%s device=%s llm=%s', job_id,
                 final['status'], time.time()-final['started_at'], final.get('asr_model'), final.get('device'), settings.ollama_model)
        if audit_token is not None:llm.AUDIT_DIRECTORY.reset(audit_token)
        llm.REUSE_GENERATED.reset(reuse_token)
        try:
            storage.cleanup()
        except Exception:
            log.exception('Temporary file cleanup failed')

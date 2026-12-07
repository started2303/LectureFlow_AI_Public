"""Summarize actual current-run inference metadata without running a model."""
import json
import os
import time
from pathlib import Path


def append_attempt(directory, event):
    payload=(json.dumps(dict(at=time.time(), **event), ensure_ascii=False)+'\n').encode('utf-8')
    with (directory/'inference-attempts.jsonl').open('a+b') as stream:
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1)!=b'\n':payload=b'\n'+payload
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def record_interruption(job, reason):
    """Diagnose an abandoned job without replaying or accepting any response."""
    from app import storage

    directory=storage.folder(job['id'])
    directory.mkdir(exist_ok=True, parents=True)
    started={}
    ended=set()
    unreadable=0
    journal=directory/'inference-attempts.jsonl'
    if journal.is_file():
        for line in journal.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                event=json.loads(line)
                if event['job_started_at']!=job.get('started_at'):
                    continue
                key=(event['session_started_at'],event['request'])
                if event['status']=='started':started[key]=event
                else:ended.add(key)
            except (ValueError,KeyError,TypeError):
                unreadable+=1
    storage.write_json(directory/'worker-interruption.json',dict(reason=reason,stage=job.get('stage'),
        active_operation=job.get('active_operation'),heartbeat_at=job.get('heartbeat_at'),
        transcript_checkpoint=(directory/'original-transcript.json').is_file(),
        started_requests_observed=len(started),terminal_requests_observed=len(started.keys() & ended),
        missing_terminal_events=[event for key,event in started.items() if key not in ended],
        journal_present=journal.is_file(),unreadable_journal_lines=unreadable))


def record_budget_refusal(directory,job,session):
    """Called before changing stage to failed; never starts inference."""
    from app import storage
    from app.config import settings
    used=session.get('requests',0)
    report=dict(max_requests=settings.max_llm_requests,used=used,
        remaining=max(0,settings.max_llm_requests-used),
        first_refusal=dict(stage=job.get('stage'),progress=[job.get('chunks_processed',0),job.get('chunks_total',0)]),
        generated_cache_hits=session.get('generated_cache_hits',0),review_cache_hits=session.get('review_cache_hits',0),
        checkpoints={name:(Path(directory)/name).exists() for name in
            ['content-cache.json','academic-cache.json','academic-notes.json','notes.docx','notes-checkpoints']},
        pending_steps=['quality','pptx_or_draft','study'] if job.get('stage')=='notes' else [],
        scope='First propagated refusal in this run; partial notes remain needs_review.')
    storage.write_json(Path(directory)/'budget-report.json',report)
    return report


def inference_profile(directory,started_at=0):
    totals=dict(calls=0,input_tokens=0,output_tokens=0,model_seconds=0.,generation_seconds=0.,
                prefill_seconds=0.,load_seconds=0.)
    groups={};errors=[]
    for path in (Path(directory)/'llm-audit').glob('*.json'):
        if path.stat().st_mtime<started_at:continue
        try:
            item=json.loads(path.read_text(encoding='utf-8'));response=item.get('response',{})
            if 'total_duration' not in response:continue
            values=dict(calls=1,input_tokens=response.get('prompt_eval_count',0),output_tokens=response.get('eval_count',0),
                model_seconds=response.get('total_duration',0)/1e9,generation_seconds=response.get('eval_duration',0)/1e9,
                prefill_seconds=response.get('prompt_eval_duration',0)/1e9,load_seconds=response.get('load_duration',0)/1e9)
            group=groups.setdefault(item['schema'],{key:0 for key in totals})
            for key,value in values.items():totals[key]+=value;group[key]+=value
        except (ValueError,KeyError,TypeError):errors.append(path.name)
    for group in [totals,*groups.values()]:
        for key in group:
            if key.endswith('_seconds'):group[key]=round(group[key],3)
    transport=None
    try:
        record=json.loads((Path(directory)/'inference-session.json').read_text(encoding='utf8'))
        if record.get('started_at',0)>=started_at-1:transport=record
    except (OSError,ValueError,TypeError):pass
    return dict(totals=totals,by_schema=groups,transport=transport,unreadable_audits=errors,
        scope='Actual Ollama timings for audit files written during this run; no ASR accuracy claim')


def budget_status(job,now=None):
    import time
    from app.config import settings
    now=time.time() if now is None else now
    started=job.get('started_at')
    elapsed=max(0,(job.get('finished_at') or now)-started) if started else 0
    durations=dict(job.get('stage_durations',{}))
    stage=job.get('stage')
    if job.get('status') in {'running','cancelling'} and job.get('stage_started_at'):
        durations[stage]=durations.get(stage,0)+max(0,now-job['stage_started_at'])
    slowest=max(durations,key=durations.get) if durations else None
    return dict(target_seconds=settings.pipeline_target_seconds,elapsed_seconds=round(elapsed,3),
        over_target=elapsed>settings.pipeline_target_seconds,current_stage=stage,slowest_stage=slowest,
        stage_seconds={k:round(v,3) for k,v in durations.items()},
        policy='Advisory target, not a timeout or an accuracy guarantee; checkpoints are retained')

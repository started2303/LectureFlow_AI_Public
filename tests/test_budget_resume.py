"""Resume is explicit and revalidates saved responses; no model runs here."""
from uuid import uuid4

from app import storage
from app.models.schemas import Segment,Transcript
from app.services import jobs
from test_api import client


def _saved_job(status,error_code):
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    transcript=Transcript(language='ru',model='fixture',device='fixture',segments=[
        Segment(start=0,end=2,text='Матрица является таблицей элементов.')]).model_dump()
    storage.write_json(folder/'result.json',dict(raw_transcript=transcript,transcript=transcript,
        cleaning_complete=True,notes={'notes_quality':'needs_review'},notes_stale=False))
    storage.save(dict(id=job_id,status=status,stage='failed',error_code=error_code,
        video_file='input.mp4',automatic_resume_attempts=0))
    return job_id,folder


def test_manual_budget_retry_reuses_validated_generated_answers(client,monkeypatch):
    job_id,folder=_saved_job('failed','inference_budget');calls=[]
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    response=client.post(f'/api/jobs/{job_id}/retry?draft_on_gate_block=true')
    assert response.status_code==202 and response.json()['resumed_transcript'] is True
    assert calls==[(job_id,True,True)]
    assert storage.get(job_id)['draft_on_gate_block'] is True
    assert (folder/'result.json').is_file() and not (folder/'input.mp4').exists()
    storage.update(job_id,status='failed',stage='failed')


def test_server_interruption_resumes_with_saved_transcript_and_reuse(monkeypatch):
    job_id,folder=_saved_job('interrupted','server_restarted');calls=[]
    storage.update(job_id,failed_stage='transcription')
    monkeypatch.setattr(storage,'active_count',lambda:0)
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    assert jobs.resume_interrupted([job_id])==[job_id]
    assert calls==[(job_id,True,True)]
    assert storage.get(job_id)['automatic_resume_attempts']==1
    assert (folder/'result.json').is_file()


def test_interrupted_model_or_export_stage_requires_explicit_retry(client,monkeypatch):
    calls=[]
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    for stage in ('cleaning','concepts','education','notes','quality','pptx',None):
        job_id,folder=_saved_job('interrupted','server_restarted')
        storage.update(job_id,failed_stage=stage)
        before=(folder/'result.json').read_bytes()
        prior_calls=len(calls)
        assert jobs.resume_interrupted([job_id])==[]
        assert storage.get(job_id)['status']=='interrupted'
        assert len(calls)==prior_calls
        response=client.post(f'/api/jobs/{job_id}/retry?draft_on_gate_block=true')
        assert response.status_code==202
        assert calls[-1]==(job_id,True,True)
        assert (folder/'result.json').read_bytes()==before
        storage.update(job_id,status='failed',stage='failed')


def test_job_budget_is_per_model_session(monkeypatch):
    from app.config import settings
    from app.services import llm
    seen=[]
    monkeypatch.setattr(settings,'max_llm_requests',120)
    monkeypatch.setattr(jobs,'_process',lambda *args:seen.append(dict(llm.MODEL_SESSION.get())))
    jobs.process(str(uuid4()))
    assert seen[0]['requests']==0
    jobs.process(str(uuid4()))
    assert len(seen)==2 and seen[1]['requests']==0


def test_concepts_restart_reports_unfinished_attempt_and_preserves_saved_asr(client, monkeypatch):
    from app.services.performance import append_attempt
    import json

    job_id, folder = _saved_job('running', '')
    storage.update(job_id, stage='concepts', started_at=10)
    before = (folder/'result.json').read_bytes()
    for request, status in [(1, 'started'), (1, 'http_response'), (2, 'started')]:
        append_attempt(folder, dict(session_started_at=9.9, job_started_at=10, request=request, status=status))
    with (folder/'inference-attempts.jsonl').open('ab') as stream:
        stream.write(b'{"partial":')
    append_attempt(folder, dict(session_started_at=8, job_started_at=8, request=1, status='started'))
    calls = []
    monkeypatch.setattr(jobs, 'submit', lambda *args: calls.append(args))
    with storage.lock:
        interrupted = storage.initialize()
    assert job_id in interrupted and jobs.resume_interrupted([job_id]) == [] and calls == []
    assert storage.get(job_id)['failed_stage'] == 'concepts'
    report = json.loads((folder/'worker-interruption.json').read_bytes())
    assert report['started_requests_observed'] == 2 and report['terminal_requests_observed'] == 1
    assert report['missing_terminal_events'][0]['request'] == 2 and report['unreadable_journal_lines'] == 1
    response = client.post(f'/api/jobs/{job_id}/retry?verification_mode=quick_draft')
    assert response.status_code == 202 and response.json()['resumed_transcript'] is True
    assert calls == [(job_id, True, True)] and (folder/'result.json').read_bytes() == before
    storage.update(job_id, status='failed', stage='failed')


def test_request_budget_journals_failed_validation_and_never_dispatches_fifth_attempt(monkeypatch):
    import httpx
    import json
    import pytest
    from app.config import settings
    from app.services import job_control, llm

    job_id, folder = _saved_job('running', '')
    storage.update(job_id, stage='concepts', started_at=10)
    calls = []

    async def transport(*args):
        calls.append(1)
        journal = [json.loads(line) for line in (folder/'inference-attempts.jsonl').read_text().splitlines()]
        assert journal[-1]['status'] == 'started' and journal[-1]['request'] == len(calls)
        return httpx.Response(200, json={'message': {'content': '{}'}})

    monkeypatch.setattr(job_control, '_cancellable_post', transport)
    monkeypatch.setattr(llm, 'release_model', lambda *_: True)
    monkeypatch.setattr(settings, 'max_llm_requests', 4)
    controller = job_control.CURRENT.set(job_control.Controller(job_id))
    audit = llm.AUDIT_DIRECTORY.set(folder)
    try:
        with llm.model_session():
            with pytest.raises(ValueError):
                llm.request_json(llm.Facts, 'fixture', max_attempts=3)
            with pytest.raises(llm.LocalInferenceError) as failure:
                llm.request_json(llm.Facts, 'fixture', max_attempts=2)
        assert failure.value.code == 'inference_budget'
        journal = [json.loads(line) for line in (folder/'inference-attempts.jsonl').read_text().splitlines()]
        assert len(calls) == 4 and [e['status'] for e in journal] == ['started', 'http_response'] * 4
        assert len(list((folder/'llm-audit').glob('*.json'))) == 4
    finally:
        llm.AUDIT_DIRECTORY.reset(audit)
        job_control.CURRENT.reset(controller)
        storage.update(job_id, status='failed', stage='failed')


def test_generated_resume_uses_first_valid_exact_response_in_run_order(tmp_path):
    import json
    import os
    from app.services import llm

    directory = tmp_path/'llm-audit'
    directory.mkdir()
    messages = [{'role': 'user', 'content': 'Same source window'}]
    generation = {'format': {}, 'options': {'num_ctx': 8192}}
    for name, timestamp, result in [('broken.json', 10, None), ('z-first.json', 11, 'first'), ('a-later.json', 12, 'later')]:
        path = directory/name
        if result is None:
            path.write_text('{', encoding='utf-8')
        else:
            value = dict(facts=[dict(text=result, quote='evidence', timestamp=0)])
            path.write_text(json.dumps(dict(schema='Facts', model='fixture', messages=messages, generation=generation,
                response={'message': {'content': json.dumps(value)}})), encoding='utf-8')
        os.utime(path, (timestamp, timestamp))
    source = llm.AUDIT_DIRECTORY.set(tmp_path)
    reuse = llm.REUSE_GENERATED.set(True)
    try:
        value = llm.generated_response(llm.Facts, 'fixture', messages, lambda value: None, generation)
        assert value.facts[0].text == 'first'
        assert llm.generated_response(llm.Facts, 'fixture', messages, lambda value: None, {}) is None
    finally:
        llm.REUSE_GENERATED.reset(reuse)
        llm.AUDIT_DIRECTORY.reset(source)


def test_explicit_retry_archives_previous_budget_accounting(monkeypatch):
    from app.config import settings
    job_id,folder=_saved_job('failed','inference_budget')
    old_session=b'{"requests": 105, "started_at": 10}'
    old_report=b'{"used": 105, "first_refusal": {"stage": "notes"}}'
    (folder/'inference-session.json').write_bytes(old_session)
    (folder/'budget-report.json').write_bytes(old_report)
    monkeypatch.setattr(settings,'ollama_autostart',False)
    monkeypatch.setattr(jobs,'transcript_gate',lambda *_:(_ for _ in ()).throw(ValueError('offline stop')))
    jobs.process(job_id,regenerate=True,reuse_generated=True)
    archived=list((folder/'versions').iterdir())
    assert len(archived)==1
    assert (archived[0]/'inference-session.json').read_bytes()==old_session
    assert (archived[0]/'budget-report.json').read_bytes()==old_report
    assert storage.get(job_id)['status']=='failed'
    assert not (folder/'input.mp4').exists()


def test_coverage_resume_reuses_completed_passage_after_budget_stop(monkeypatch,tmp_path):
    from app.services import llm,notes_coverage
    sources={0:'An alphabet contains distinct symbols.',1:'A message contains alphabet symbols.'}
    calls=[]
    def request(schema,prompt,validate,**kwargs):
        source_id=len(calls)
        calls.append(source_id)
        if source_id==1:
            raise llm.LocalInferenceError('inference_budget','Budget exhausted',False)
        key=f'{0 if source_id==0 else 1}:0'
        value=schema(decisions={key:dict(kinds=['definition'],verdict='covered',note_span_ids=[0],comparison='')},invalid=[])
        validate(value)
        return value
    monkeypatch.setattr(llm,'request_json',request)
    def compare(source_id):
        text=sources[source_id]
        return notes_coverage.compare_passage({source_id:text},
            [dict(note_id=source_id,text=text,source_ids=[source_id])],tmp_path,{'model':'fixture'})
    assert compare(0).covered
    import pytest
    with pytest.raises(llm.LocalInferenceError,match='Budget exhausted'):
        compare(1)
    assert compare(0).covered and calls==[0,1]
    assert compare(1).covered and calls==[0,1,2]

"""Background scheduling/fault injection; these are not real ASR evidence."""
import threading
import time
import os
import subprocess
import sys
from uuid import uuid4
import pytest
from app import storage
from app.config import settings
from app.services import jobs, llm
from app.models.schemas import Transcript, Segment
from test_api import client


def test_source_coverage_failure_is_not_reported_as_slide_structure(client,monkeypatch):
    from app.models.content import StructureError
    from app.services import pipeline_cache
    job_id=str(uuid4());directory=storage.folder(job_id);directory.mkdir()
    transcript=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=0,end=3,text='An alphabet is a finite collection of distinct symbols.')])
    raw=transcript.model_dump()
    storage.save(dict(id=job_id,status='queued',stage='queued',presentation_language='en'))
    storage.write_json(directory/'original-transcript.json',raw)
    storage.write_json(directory/'result.json',dict(transcript=raw,raw_transcript=raw,cleaning_complete=True))
    before=(directory/'original-transcript.json').read_bytes()
    monkeypatch.setattr(settings,'ollama_autostart',False)
    monkeypatch.setattr(jobs,'transcript_gate',lambda t:None)
    monkeypatch.setattr(pipeline_cache,'key',lambda *a:None)
    def extract(*a):raise StructureError('Source analysis still misses a substantive lecture section')
    monkeypatch.setattr(jobs,'extract_content',extract)
    jobs.process(job_id,regenerate=True)
    job=client.get(f'/api/jobs/{job_id}').json()
    assert job['status']=='needs_review' and job['failed_stage']=='concepts'
    assert job['error_code']=='content_quality' and job['structure_failure_count']==0
    assert job['retryable'] is False
    assert (directory/'original-transcript.json').read_bytes()==before
    assert client.get(f'/api/jobs/{job_id}/download/raw').json()==raw
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409


def test_direct_app_import_disables_inherited_tls_keylog_in_child(tmp_path):
    target=tmp_path/'unwanted-keylog.txt'
    env=dict(os.environ,SSLKEYLOGFILE=str(target))
    result=subprocess.run([sys.executable,'-c',
        'import app, os, httpx; assert "SSLKEYLOGFILE" not in os.environ; httpx.Client(trust_env=False).close()'],
        env=env,capture_output=True,timeout=15)
    assert result.returncode==0,result.stderr.decode(errors='replace')
    assert not target.exists()


def test_upload_returns_while_validation_is_blocked_and_status_stays_available(client, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def slow_probe(path):
        entered.set()
        assert release.wait(10)
        raise ValueError('deliberately invalid test media')
    monkeypatch.setattr('app.services.video.probe', slow_probe)
    try:
        started=time.monotonic()
        response=client.post('/api/jobs',files={'file':('slow.mp4',b'fixture')})
        assert response.status_code==202 and time.monotonic()-started<3
        assert entered.wait(3)
        job_id=response.json()['job_id']
        assert client.get(f'/api/jobs/{job_id}').json()['stage']=='validation'
        assert client.post(f'/api/jobs/{job_id}/retry').status_code==409
    finally:
        release.set()


def test_queue_has_capacity_limit(client,monkeypatch):
    monkeypatch.setattr(settings,'max_pending_jobs',1)
    storage.save(dict(id=str(uuid4()),status='queued'))
    monkeypatch.setattr(jobs.executor,'submit',lambda *a:pytest.fail('Must not submit'))
    response=client.post('/api/jobs',files={'file':('input.mp4',b'fixture')})
    assert response.status_code==503 and storage.active_count()==1


def test_stage_duration_closes_at_review_and_excludes_idle_time(client,monkeypatch):
    job_id=str(uuid4())
    storage.save(dict(id=job_id,status='running',stage='quality',stage_started_at=100))
    monkeypatch.setattr(storage.time,'time',lambda:110)
    job=storage.update(job_id,status='needs_review',stage='quality')
    assert job['stage_durations']['quality']==10 and job['stage_started_at'] is None
    monkeypatch.setattr(storage.time,'time',lambda:1000)
    job=storage.update(job_id,status='queued',stage='queued')
    assert job['stage_durations']['quality']==10


@pytest.mark.parametrize('failure,code',[(ConnectionError('offline'),'model_unavailable'),
                                       (TimeoutError('slow'),'model_timeout')])
def test_ollama_transport_errors_are_recoverable(monkeypatch,failure,code):
    import httpx
    def post(*a,**kw):
        error=httpx.ConnectError if isinstance(failure,ConnectionError) else httpx.ReadTimeout
        raise error('fault injection')
    monkeypatch.setattr(httpx.Client,'post',post)
    from app.models.content import Review
    with pytest.raises(llm.LocalInferenceError) as caught:
        llm.request_json(Review,'fixture')
    assert caught.value.code==code and caught.value.retryable


def test_ollama_connect_timeout_is_connection_failure_not_generation_timeout(monkeypatch):
    import httpx
    def post(*a,**kw):raise httpx.ConnectTimeout('Connection was never established')
    monkeypatch.setattr(httpx.Client,'post',post)
    from app.models.content import Review
    with pytest.raises(llm.LocalInferenceError) as caught:
        llm.request_json(Review,'fixture')
    assert caught.value.code=='model_unavailable'


def test_pptx_failure_preserves_realistic_checkpoint_and_exposes_stage(client,monkeypatch):
    job_id=str(uuid4());directory=storage.folder(job_id);directory.mkdir()
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=3,text='Fixture only')])
    storage.save(dict(id=job_id,status='queued',stage='queued',presentation_language='kk'))
    raw=transcript.model_dump()
    storage.write_json(directory/'original-transcript.json',raw)
    storage.write_json(directory/'result.json',dict(transcript=raw,raw_transcript=raw,cleaning_complete=True))
    monkeypatch.setattr(jobs,'transcript_gate',lambda t:None)
    class Value:
        learning_units=[]
        concepts=[]
        claims=[]
        language='kk'
        slides=[]
        def model_dump(self):return {'status':'passed'}
    monkeypatch.setattr(jobs,'extract_content',lambda *a:Value())
    from app.models.schemas import Deck,Slide
    from app.models.content import QualityReport
    deck=Deck(lecture_title='Fixture presentation',language='kk',keywords=['fixture'],slides=[
        Slide(title='Fixture presentation',layout='title',source_timestamps=[0]),
        Slide(title='Fixture detail',bullets=['Fixture only'],claim_ids=[0],source_timestamps=[0])])
    report=QualityReport(status='passed',issues=[],checks=[],generator_model='fixture',verifier_model='fixture')
    monkeypatch.setattr(jobs,'generate_deck',lambda *a:(deck,report))
    from app.services import academic_writing
    from app.services import academic_cache
    monkeypatch.setattr(academic_cache,'key',lambda *args:None)
    monkeypatch.setattr(academic_cache,'write',lambda *args:None)
    monkeypatch.setattr(academic_writing,'write_claims',lambda content,*args,**kwargs:content)
    monkeypatch.setattr(academic_writing,'editorial_gate',lambda deck:dict(status='passed',issues=[]))
    monkeypatch.setattr(jobs,'render',lambda *a:(_ for _ in ()).throw(OSError('disk failure')))
    jobs.process(job_id,True)
    job=client.get(f'/api/jobs/{job_id}').json()
    assert job['status']=='failed' and job['error_code']==job['failed_stage']=='pptx'
    assert 'PPTX' in job['error'] and job['retryable']
    assert client.get(f'/api/jobs/{job_id}/download/raw').json()==raw
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409

"""Resource lifetime and recovery controls; fixtures are not ASR evidence."""
from uuid import uuid4
import httpx
import pytest
from app import storage
from app.config import settings
from app.models.content import Review
from app.models.schemas import Transcript,Segment
from app.services import llm,jobs
from test_api import client


def test_model_stays_loaded_between_calls_and_releases_after_failure(monkeypatch):
    calls=[]
    def post(self,path,**kwargs):
        calls.append((path,kwargs['json']))
        return httpx.Response(200,json={'message':{'content':'{"issues":[]}'}},request=httpx.Request('POST','http://127.0.0.1:11434'+path))
    monkeypatch.setattr(httpx.Client,'post',post)
    with pytest.raises(RuntimeError,match='downstream'):
        with llm.model_session():
            llm.request_json(Review,'first',model='local-fixture')
            llm.request_json(Review,'second',model='local-fixture')
            raise RuntimeError('downstream')
    assert [path for path,_ in calls]==['/api/chat','/api/chat','/api/generate']
    assert [body['keep_alive'] for _,body in calls]==['5m','5m',0]
    assert calls[0][1]['options'].get('use_mmap')==settings.ollama_use_mmap
    assert llm.MODEL_SESSION.get() is None


def test_switching_model_releases_previous_before_loading_next(monkeypatch):
    calls=[]
    def post(self,path,**kwargs):
        calls.append((path,kwargs['json']['model']))
        return httpx.Response(200,json={'message':{'content':'{"issues":[]}'}},request=httpx.Request('POST','http://127.0.0.1:11434'+path))
    monkeypatch.setattr(httpx.Client,'post',post)
    with llm.model_session():
        llm.request_json(Review,'one',model='first')
        llm.request_json(Review,'two',model='second')
    assert calls==[('/api/chat','first'),('/api/generate','first'),('/api/chat','second'),('/api/generate','second')]


def test_retry_resumes_preserved_text_and_rejects_duplicate(client,monkeypatch):
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    raw=Transcript(language='kk',model='test-fixture',device='test-fixture',segments=[Segment(start=0,end=2,text='Сақталған мәтін')])
    storage.save(dict(id=job_id,status='failed',stage='failed',video_file='input.mp4'))
    storage.write_json(folder/'original-transcript.json',raw.model_dump())
    storage.write_json(folder/'result.json',dict(raw_transcript=raw.model_dump(),transcript=raw.model_dump(),cleaning_complete=False))
    before=(folder/'original-transcript.json').read_bytes();calls=[]
    monkeypatch.setattr(jobs.executor,'submit',lambda *a,**k:calls.append(a))
    response=client.post(f'/api/jobs/{job_id}/retry')
    assert response.status_code==202 and response.json()['resumed_transcript']
    from app.services.job_control import _run
    assert calls==[(_run,job_id,jobs.process,(True,True))]
    assert (folder/'original-transcript.json').read_bytes()==before
    assert client.post(f'/api/jobs/{job_id}/retry').status_code==409 and len(calls)==1


def test_inference_failure_keeps_text_and_exposes_recovery_code(client,monkeypatch):
    monkeypatch.setattr(settings,'transcript_preparation','full_edit')
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    raw=Transcript(language='kk',model='test-fixture',device='test-fixture',segments=[Segment(start=0,end=2,text='Сақталған мәтін')])
    storage.save(dict(id=job_id,status='queued',presentation_language='kk'))
    storage.write_json(folder/'result.json',dict(raw_transcript=raw.model_dump(),transcript=raw.model_dump(),cleaning_complete=False,edited=False))
    monkeypatch.setattr(jobs,'clean_transcript',lambda *a,**k:(_ for _ in ()).throw(llm.LocalInferenceError('model_device','Qwen бейнежад қатесі')))
    jobs.process(job_id,True)
    job=client.get(f'/api/jobs/{job_id}').json()
    assert job['status']=='failed' and job['error_code']=='model_device' and job['retryable']
    assert job['finished_at']>=job['started_at'] and job['failed_stage']=='cleaning'
    assert client.get(f'/api/jobs/{job_id}/result').json()['raw_transcript']==raw.model_dump()

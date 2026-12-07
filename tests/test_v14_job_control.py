"""Queue/control integration; these tests do not claim real ASR or LLM accuracy."""
import time
import sys
import threading
import subprocess
from uuid import uuid4
import pytest
from app import storage
from app.services import jobs,job_control,worker_watchdog
from test_api import client


def saved(status='queued',**extra):
    job=str(uuid4());folder=storage.folder(job);folder.mkdir()
    storage.save(dict(id=job,status=status,stage='queued',created=time.time(),**extra))
    return job,folder


def test_queued_cancel_is_idempotent_and_does_not_cancel_active_owner(client):
    entered=threading.Event();release=threading.Event();called=[]
    first,_=saved();second,_=saved()
    def work(job_id):
        storage.update(job_id,status='running',stage='quality');entered.set()
        assert release.wait(4)
        storage.update(job_id,status='completed',stage='completed')
    future=job_control.submit(jobs.executor,first,work)
    assert entered.wait(2)
    pending=job_control.submit(jobs.executor,second,lambda job:called.append(job))
    try:
        worker_watchdog.inspect_once()
        queued=client.get(f'/api/jobs/{second}').json()
        assert queued['blocking_job_id']==first and queued['queue_position']==1
        assert client.post(f'/api/jobs/{second}/cancel').json()['status']=='cancelled'
        assert client.post(f'/api/jobs/{second}/cancel').json()['status']=='cancelled'
        assert pending.cancelled() and not called
        assert storage.get(first)['status']=='running'
    finally:release.set();future.result(timeout=3)


def test_real_owned_subprocess_cancel_preserves_checkpoint_and_other_process(client):
    import psutil
    job,folder=saved();checkpoint=folder/'completed-checkpoint.txt';checkpoint.write_text('Saved before cancellation',encoding='utf-8')
    started=threading.Event();owned=[]
    def work(job_id):
        storage.update(job_id,status='running',stage='transcription');started.set()
        job_control.run([sys.executable,'-c','import time;time.sleep(30)'],capture_output=True,timeout=35)
    sentinel=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],creationflags=subprocess.CREATE_NO_WINDOW)
    future=job_control.submit(jobs.executor,job,work)
    try:
        assert started.wait(2)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            controller=job_control.CONTROLLERS.get(job)
            if controller and controller.process:
                owned.append(controller.process.pid);break
            time.sleep(.02)
        assert owned
        response=client.post(f'/api/jobs/{job}/cancel')
        assert response.status_code==202 and response.json()['status']=='cancelling'
        future.result(timeout=12)
        assert storage.get(job)['status']=='cancelled'
        assert not psutil.pid_exists(owned[0])
        assert sentinel.poll() is None
        assert checkpoint.read_text(encoding='utf-8')=='Saved before cancellation'
        assert client.get('/api/desktop/ready').status_code==200
        # The same single worker accepts another task after cancellation.
        next_job,_=saved();done=[]
        job_control.submit(jobs.executor,next_job,lambda key:done.append(key)).result(timeout=2)
        assert done==[next_job]
    finally:sentinel.terminate();sentinel.wait(timeout=5)


def test_watchdog_does_not_restart_a_long_live_operation(client,monkeypatch):
    job,_=saved();entered=threading.Event();release=threading.Event();calls=[]
    def work(key):
        storage.update(key,status='running',stage='quality');entered.set();release.wait(3)
    future=job_control.submit(jobs.executor,job,work)
    assert entered.wait(2)
    controller=job_control.CONTROLLERS[job]
    controller.operation_started=time.monotonic()-10000;controller.operation_timeout=60
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    try:
        worker_watchdog.inspect_once()
        assert storage.get(job)['status']=='running'
        assert storage.get(job)['worker_state']=='slow_operation' and not calls
    finally:release.set();future.result(timeout=2)


def test_cancelling_pending_http_request_closes_transport_before_next_job(client,monkeypatch):
    import asyncio
    import httpx
    entered=threading.Event();closed=threading.Event()
    class PendingClient:
        def __init__(self,**kwargs):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):closed.set()
        async def post(self,*args,**kwargs):
            entered.set();await asyncio.sleep(30)
    monkeypatch.setattr(httpx,'AsyncClient',PendingClient)
    job,_=saved()
    def work(key):
        storage.update(key,status='running',stage='quality')
        job_control.post(None,'http://127.0.0.1:11434/api/chat',{},httpx.Timeout(60))
    future=job_control.submit(jobs.executor,job,work)
    assert entered.wait(2)
    assert client.post(f'/api/jobs/{job}/cancel').json()['status']=='cancelling'
    future.result(timeout=3)
    assert closed.is_set() and storage.get(job)['status']=='cancelled'


def test_watchdog_recovers_missing_queued_future_once_and_diagnoses_shutdown(client,monkeypatch):
    lost,_=saved(updated_at=time.time()-30);calls=[]
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    worker_watchdog.inspect_once();worker_watchdog.inspect_once()
    assert calls==[(lost,False)] and storage.get(lost)['watchdog_recoveries']==1
    unavailable,_=saved(updated_at=time.time()-30)
    monkeypatch.setattr(jobs.executor,'_shutdown',True)
    worker_watchdog.inspect_once()
    assert storage.get(unavailable)['error_code']=='worker_unavailable'
    assert storage.get(unavailable)['status']=='failed'


def test_restart_does_not_resume_intentionally_cancelled_work(client):
    stopped,_=saved(status='cancelling');running,_=saved(status='running')
    interrupted=storage.initialize()
    assert stopped not in interrupted and running in interrupted
    assert storage.get(stopped)['status']=='cancelled'
    assert storage.get(running)['status']=='interrupted'


def test_diagnostic_endpoint_has_event_loop_heartbeat_without_source_text(client):
    response=client.get('/api/diagnostics/worker')
    assert response.status_code==200
    assert response.json()['event_loop_heartbeat_age_seconds']<3
    assert 'transcript' not in response.text


def test_edit_updates_dependent_recap_and_only_changed_native_slide_parts(client):
    from copy import deepcopy
    from pptx import Presentation
    from app.models.content import EducationalContent
    from app.services.endmatter import append_endmatter
    from app.services.slides import create_pptx
    from test_v9_workflow import sample
    job,folder=saved(status='completed');deck,transcript=sample()
    append_endmatter(deck,EducationalContent(language='en'))
    from app.services.export_integrity import digest
    pages=create_pptx(deck,folder/'presentation.pptx')
    storage.write_json(folder/'result.json',dict(deck=deck.model_dump(),transcript=transcript.model_dump(),
        slides_stale=False,educational_content=EducationalContent(language='en').model_dump(),
        render_report=dict(status='not_run',renderer_version=18,page_map=pages,
                           pptx_sha256=digest(folder/'presentation.pptx')),
        quality=dict(status='passed',content_engine='atomic-v1',language_report=dict(status='passed',requested='en'))))
    before=Presentation(folder/'presentation.pptx');changed=deck.model_dump()
    changed['slides'][1]['bullets']=['Entries in a matrix are arranged in rows and columns.']
    response=client.put(f'/api/jobs/{job}/slides',json=changed)
    assert response.status_code==200,response.text
    value=response.json();assert value['render_report']['scope']=='changed_slides_and_dependencies'
    assert value['render_report']['changed_indices']==[1,3]
    assert value['deck']['slides'][3]['bullets'][0]==changed['slides'][1]['bullets'][0]
    after=Presentation(folder/'presentation.pptx')
    for index in (0,2,4):assert before.slides[index]._element.xml==after.slides[index]._element.xml

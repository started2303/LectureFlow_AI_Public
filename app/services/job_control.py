"""Cooperative cancellation and ownership of one queued AI operation.

Only explicitly registered subprocess trees may be terminated. A live worker
is never restarted because a long inference has not produced a result yet.
"""
import asyncio
import logging
import subprocess
import threading
import time
from contextvars import ContextVar
from contextlib import contextmanager

log=logging.getLogger(__name__)
CURRENT=ContextVar('job_controller',default=None)
LOCK=threading.RLock()
CONTROLLERS={}
FUTURES={}
SUBMITTED={}
PENDING_PROCESSES={}
EVENT_LOOP_AT=0.


class JobCancelled(RuntimeError):
    pass


class Controller:
    def __init__(self,job_id):
        self.job_id=job_id;self.cancel=threading.Event();self.thread=threading.current_thread()
        self.heartbeat=time.time();self.operation='starting';self.operation_started=time.monotonic()
        self.operation_timeout=None;self.process=None

    def pulse(self,operation=None,timeout=None):
        self.heartbeat=time.time()
        if operation and operation!=self.operation:
            self.operation=operation;self.operation_started=time.monotonic();self.operation_timeout=timeout

    def check(self):
        self.pulse()
        if self.cancel.is_set():raise JobCancelled('Cancelled by the user; completed checkpoints are preserved')

    def snapshot(self):
        return dict(job_id=self.job_id,thread_alive=self.thread.is_alive(),heartbeat_at=self.heartbeat,
            heartbeat_age_seconds=round(time.time()-self.heartbeat,2),operation=self.operation,
            operation_seconds=round(time.monotonic()-self.operation_started,2),
            operation_timeout_seconds=self.operation_timeout,cancellation_requested=self.cancel.is_set(),
            owned_subprocess_pid=self.process.pid if self.process and self.process.poll() is None else None)


def checkpoint(operation=None,timeout=None):
    controller=CURRENT.get()
    if controller:
        controller.check();controller.pulse(operation,timeout)


def _run(job_id,function,args):
    from app import storage
    controller=Controller(job_id)
    with LOCK:CONTROLLERS[job_id]=controller
    token=CURRENT.set(controller)
    try:
        job=storage.get(job_id)
        if not job or job.get('status')=='cancelled':return
        if job.get('status')=='cancelling':controller.cancel.set()
        controller.check()
        if PENDING_PROCESSES:raise RuntimeError('A previous owned subprocess has not stopped; new inference is blocked')
        function(job_id,*args)
    except JobCancelled:
        controller.cancel.set()
    except BaseException as exc:
        log.exception('Controlled worker ended unexpectedly job=%s',job_id)
        storage.update(job_id,status='failed',stage='failed',error_code='worker_exception',
            error='The worker stopped unexpectedly; checkpoints were preserved.',retryable=True,finished_at=time.time())
        if not isinstance(exc,Exception):raise
    finally:
        CURRENT.reset(token)
        if controller.cancel.is_set():
            from app.services.llm import PENDING_RELEASE_MODELS
            # The called function has already unwound its model session and
            # stopped its owned subprocess before this terminal transition.
            if PENDING_RELEASE_MODELS or PENDING_PROCESSES:
                storage.update(job_id,status='cancelling',error_code='model_release_pending',
                    warning='Cancellation requested; waiting for local inference resources to be released.')
            else:
                storage.update(job_id,status='cancelled',stage='cancelled',error='',error_code='user_cancelled',
                    cancelled_at=time.time(),finished_at=time.time(),retryable=True)
        with LOCK:CONTROLLERS.pop(job_id,None)


def submit(executor,job_id,function,*args):
    with LOCK:
        existing=FUTURES.get(job_id)
        if existing is not None and not existing.done():return existing
        future=executor.submit(_run,job_id,function,args)
        FUTURES[job_id]=future;SUBMITTED[job_id]=time.time()
        return future


def request_cancel(job_id):
    from app import storage
    with storage.lock:
        job=storage.get(job_id)
        if not job:raise ValueError('Job not found')
        if job['status']=='cancelled':return dict(job_id=job_id,status='cancelled')
        if job['status'] not in {'queued','running','cancelling'}:
            raise ValueError('This job is already finished')
        with LOCK:
            controller=CONTROLLERS.get(job_id);future=FUTURES.get(job_id)
            if controller:controller.cancel.set()
            stopped_queued=bool(future and future.cancel())
        if stopped_queued or job['status']=='queued' and controller is None and future is None:
            storage.update(job_id,status='cancelled',stage='cancelled',error='',error_code='user_cancelled',
                cancel_requested_at=time.time(),cancelled_at=time.time(),finished_at=time.time(),retryable=True)
            return dict(job_id=job_id,status='cancelled')
        storage.update(job_id,status='cancelling',cancel_requested_at=time.time(),
            warning='Stopping at a safe boundary; completed checkpoints are preserved.')
        return dict(job_id=job_id,status='cancelling')


async def _cancellable_post(url,body,timeout):
    import httpx
    controller=CURRENT.get()
    async with httpx.AsyncClient(timeout=timeout,trust_env=False,follow_redirects=False) as client:
        task=asyncio.create_task(client.post(url,json=body))
        try:
            while True:
                controller.check()
                done,_=await asyncio.wait({task},timeout=.2)
                if done:return await task
        finally:
            if not task.done():
                task.cancel()
                try:await task
                except asyncio.CancelledError:pass


def post(client,url,body,timeout):
    controller=CURRENT.get()
    if not controller:return client.post('/api/chat',json=body)
    checkpoint('ollama_request',timeout=timeout.read)
    controller.operation_started=time.monotonic()
    from app.services.llm import AUDIT_DIRECTORY, MODEL_SESSION
    from app.services.performance import append_attempt
    from app.config import settings
    from app import storage
    directory=AUDIT_DIRECTORY.get()
    session=MODEL_SESSION.get()
    if not directory or not session:
        return asyncio.run(_cancellable_post(url,body,timeout))

    job=storage.get(controller.job_id)
    event=dict(session_started_at=session['started_at'],job_started_at=job.get('started_at'),request=session['requests'],
               max_requests=settings.max_llm_requests,model=body['model'],schema=body.get('format',{}).get('title'),
               prompt_chars=sum(len(message['content']) for message in body['messages']))
    append_attempt(directory,dict(event,status='started'))
    try:
        response=asyncio.run(_cancellable_post(url,body,timeout))
    except BaseException as exc:
        append_attempt(directory,dict(event,status='transport_exception',error_type=type(exc).__name__))
        raise
    append_attempt(directory,dict(event,status='http_response',http_status=response.status_code))
    return response


def terminate_owned(process):
    """Stop only descendants observed from the Popen handle created by this job."""
    import psutil
    try:
        parent=psutil.Process(process.pid)
        children=parent.children(recursive=True)
        owned=list(reversed(children))+[parent]
        for child in owned:
            try:child.terminate()
            except psutil.NoSuchProcess:pass
        _,alive=psutil.wait_procs(owned,timeout=4)
        for child in alive:
            try:child.kill()
            except psutil.NoSuchProcess:pass
        _,alive=psutil.wait_procs(alive,timeout=4)
        if alive:raise RuntimeError('Owned subprocess did not stop; next inference must remain blocked')
    except psutil.NoSuchProcess:pass
    process.communicate(timeout=5)


def run(command,*,timeout,**kwargs):
    controller=CURRENT.get()
    if controller is None:return subprocess.run(command,timeout=timeout,**kwargs)
    checkpoint('subprocess:'+str(command[0]).replace('\\','/').rsplit('/',1)[-1],timeout=timeout)
    controller.operation_started=time.monotonic()
    capture=kwargs.pop('capture_output',False);check=kwargs.pop('check',False)
    if capture:kwargs.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    process=subprocess.Popen(command,**kwargs);controller.process=process
    started=time.monotonic()
    try:
        while True:
            controller.check()
            remaining=timeout-(time.monotonic()-started)
            if remaining<=0:
                terminate_owned(process)
                raise subprocess.TimeoutExpired(command,timeout)
            try:stdout,stderr=process.communicate(timeout=min(.2,remaining));break
            except subprocess.TimeoutExpired:continue
        controller.check()
        completed=subprocess.CompletedProcess(command,process.returncode,stdout,stderr)
        if check:completed.check_returncode()
        return completed
    except JobCancelled:
        terminate_owned(process)
        raise
    except BaseException:
        if process.poll() is None:terminate_owned(process)
        raise
    finally:
        if process.poll() is None:PENDING_PROCESSES[process.pid]=process
        controller.process=None


def snapshot():
    with LOCK:
        active=[c.snapshot() for c in CONTROLLERS.values()]
        queued=[dict(job_id=key,submitted_at=SUBMITTED.get(key)) for key,f in FUTURES.items()
            if f is not None and not f.done() and not f.running()]
    return dict(active=active,queued=queued,event_loop_heartbeat_at=EVENT_LOOP_AT,
        event_loop_heartbeat_age_seconds=round(time.time()-EVENT_LOOP_AT,2) if EVENT_LOOP_AT else None)

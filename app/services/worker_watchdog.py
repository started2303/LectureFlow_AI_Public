"""Queue diagnostics and bounded recovery, without restarting live inference."""
import asyncio
import logging
import threading
import time
from app import storage
from app.config import settings
from app.services import job_control

log=logging.getLogger(__name__)


async def event_loop_heartbeat():
    while True:
        job_control.EVENT_LOOP_AT=time.time()
        await asyncio.sleep(1)


def active_jobs():
    import json
    with storage.lock,storage.connect() as db:
        return [value for row in db.execute('SELECT payload FROM jobs')
            for value in [json.loads(row[0])] if value['status'] in storage.ACTIVE]


def inspect_once():
    from app.services import jobs,llm
    now=time.time();states=active_jobs();health=job_control.snapshot()
    controllers={row['job_id']:row for row in health['active']}
    pending=sorted(health['queued'],key=lambda row:row['submitted_at'] or 0)
    positions={row['job_id']:index+1 for index,row in enumerate(pending)}
    active_id=next(iter(controllers),None)
    for job in states:
        job_id=job['id'];controller=controllers.get(job_id)
        with job_control.LOCK:future=job_control.FUTURES.get(job_id)
        if controller:
            timeout=controller['operation_timeout_seconds']
            slow=bool(timeout and controller['operation_seconds']>timeout+5)
            storage.update(job_id,heartbeat_at=controller['heartbeat_at'],
                worker_state='stopping' if job['status']=='cancelling' else 'slow_operation' if slow else 'working',
                active_operation=controller['operation'],queue_position=0,blocking_job_id=None)
            # A live thread/subprocess is evidence of ownership, even during a
            # long model call. Its own timeout/cancellation handles termination.
            continue
        if job['status']=='cancelling':
            if future is not None and not future.done():continue
            if controllers and (llm.PENDING_RELEASE_MODELS or job_control.PENDING_PROCESSES):continue
            for pid,process in list(job_control.PENDING_PROCESSES.items()):
                job_control.terminate_owned(process)
                job_control.PENDING_PROCESSES.pop(pid,None)
            if llm.PENDING_RELEASE_MODELS:
                for model in list(llm.PENDING_RELEASE_MODELS):llm.release_model(model)
                if llm.PENDING_RELEASE_MODELS:continue
            storage.update(job_id,status='cancelled',stage='cancelled',worker_state='idle',
                error='',error_code='user_cancelled',finished_at=now,retryable=True)
            continue
        if future is not None and not future.done():
            storage.update(job_id,worker_state='queued_behind_active_job' if active_id else 'starting',
                queue_position=positions.get(job_id,0),blocking_job_id=active_id,
                queue_wait_seconds=round(now-job_control.SUBMITTED.get(job_id,now),1))
            continue
        # A short grace period covers the interval between persisting queued
        # state and receiving its actual Future from ThreadPoolExecutor.
        if now-job.get('updated_at',job.get('created',now))<5:continue
        if jobs.executor._shutdown or getattr(jobs.executor,'_broken',False):
            storage.update(job_id,status='failed',stage='failed',worker_state='unavailable',
                error_code='worker_unavailable',error='The background worker is unavailable. Reopen the application.',retryable=True,finished_at=now)
            continue
        if job['status']=='queued' and job.get('watchdog_recoveries',0)<2:
            value=jobs.read_result(job_id)
            storage.update(job_id,watchdog_recoveries=job.get('watchdog_recoveries',0)+1,
                worker_state='recovering_missing_future')
            try:jobs.submit(job_id,bool(value and value.get('transcript')))
            except Exception:log.exception('Queue recovery failed job=%s',job_id)
            continue
        try:
            from app.services.performance import record_interruption
            record_interruption(job,'worker_lost')
        except OSError:
            log.exception('Could not save interruption diagnostic job=%s',job_id)
        storage.update(job_id,status='interrupted',stage='interrupted',failed_stage=job.get('stage'),worker_state='lost_owner',
            error_code='worker_lost',error='The previous worker no longer owns this task. Saved checkpoints are available for retry.',
            retryable=True,finished_at=now)
    return dict(**health,worker_accepting=not jobs.executor._shutdown,
        active_jobs=[dict(job_id=j['id'],status=j['status'],stage=j.get('stage')) for j in active_jobs()])


class Watchdog:
    def __init__(self,interval=2):
        self.interval=interval;self.stop=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True,name='queue-watchdog')

    def run(self):
        while not self.stop.wait(self.interval):
            try:inspect_once()
            except Exception:log.exception('Worker diagnostics failed; no live task was restarted')

    def start(self):self.thread.start()

    def close(self):
        self.stop.set();self.thread.join(timeout=5)

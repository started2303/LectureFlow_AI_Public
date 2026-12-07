import json
import shutil
import sqlite3
import threading
import time
import logging
from contextlib import contextmanager
from uuid import UUID, uuid4
from app.config import settings

lock = threading.RLock()
ACTIVE = {'queued', 'running','cancelling'}
log = logging.getLogger(__name__)


@contextmanager
def single_instance():
    """A second server must not mark the first server's active jobs interrupted."""
    settings.data_dir.mkdir(parents=True,exist_ok=True)
    handle=(settings.data_dir/'.instance.lock').open('a+b')
    acquired=False
    try:
        handle.seek(0,2)
        if handle.tell()==0:
            handle.write(b'\0');handle.flush()
        handle.seek(0)
        try:
            if __import__('os').name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            acquired=True
        except OSError as exc:
            raise RuntimeError('LectureFlow is already running with this data directory. Open the existing server.') from exc
        yield
    finally:
        if acquired:
            handle.seek(0)
            if __import__('os').name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
        handle.close()


def connect():
    return sqlite3.connect(settings.data_dir / 'jobs.sqlite3', timeout=30)


def initialize():
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / 'jobs').mkdir(exist_ok=True)
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, updated REAL NOT NULL, payload TEXT NOT NULL)')
        rows = db.execute('SELECT id, payload FROM jobs').fetchall()
    interrupted=[]
    for job_id, payload in rows:
        job = json.loads(payload)
        if job['status'] in ACTIVE:
            cancelling=job['status']=='cancelling'
            if job['status']=='running':
                try:
                    from app.services.performance import record_interruption
                    record_interruption(job,'server_restarted')
                except OSError:
                    log.exception('Could not save interruption diagnostic job=%s',job_id)
            job.update(status='cancelled' if cancelling else 'interrupted', stage='cancelled' if cancelling else 'interrupted', failed_stage=job.get('stage'),
                       error='Сервер қайта іске қосылды. Өңдеуді қайталаңыз.',
                       error_code='user_cancelled' if cancelling else 'server_restarted', retryable=True, finished_at=time.time())
            save(job)
            if not cancelling:interrupted.append(job_id)
    cleanup()
    return interrupted


def folder(job_id):
    if str(UUID(job_id)) != job_id:
        raise ValueError('Invalid job ID')
    return settings.data_dir / 'jobs' / job_id


def save(job):
    with lock, connect() as db:
        db.execute('INSERT INTO jobs VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated, payload=excluded.payload', (job['id'], time.time(), json.dumps(job, ensure_ascii=False)))


def get(job_id):
    try:
        folder(job_id)
    except (ValueError, AttributeError):
        return None
    with lock, connect() as db:
        row = db.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
    return json.loads(row[0]) if row else None


def update(job_id, **changes):
    from app.services import job_control
    controller=job_control.CURRENT.get()
    if controller and controller.job_id==job_id and set(changes)!={'finished_at'} and changes.get('status') not in {'cancelling','cancelled'}:
        job_control.checkpoint(changes.get('stage'))
    with lock:
        job = get(job_id)
        now = time.time()
        next_status=changes.get('status',job['status'])
        if 'stage' in changes and (changes['stage'] != job.get('stage') or changes.get('status') == 'running'
                                    or job['status'] in ACTIVE and next_status not in ACTIVE):
            previous = job.get('stage')
            started = job.get('stage_started_at') or job.get('created', now)
            durations = dict(changes.get('stage_durations',job.get('stage_durations', {})))
            if previous and job['status'] in ACTIVE:
                elapsed = max(0, now - started)
                durations[previous] = durations.get(previous, 0) + elapsed
                log.info('Stage end job=%s stage=%s seconds=%.3f', job_id, previous, elapsed)
            changes.update(stage_started_at=now if next_status in ACTIVE else None,
                           stage_durations=durations, chunks_processed=0, chunks_total=0)
            if next_status in ACTIVE:
                log.info('Stage start job=%s stage=%s status=%s', job_id, changes['stage'], next_status)
        job.update(changes)
        job['updated_at'] = now
        save(job)
        return job


def active_count():
    with lock, connect() as db:
        return sum(json.loads(row[0])['status'] in ACTIVE for row in db.execute('SELECT payload FROM jobs'))


def list_jobs(limit=30,offset=0,search='',status=''):
    with lock,connect() as db:
        rows=db.execute('SELECT payload FROM jobs ORDER BY updated DESC').fetchall()
    items=[json.loads(row[0]) for row in rows]
    from app.presentation_status import presentation_ready
    for job in items:
        job['processing_status']=job['status']
        job['presentation_ready']=False
        if job['status']=='completed':
            try:
                path=folder(job['id'])/'result.json'
                value=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None
                job['presentation_ready']=presentation_ready(value)
            except (OSError,ValueError,TypeError):pass
            if not job['presentation_ready']:job['status']='needs_review'
    counts={state:sum(j['status']==state for j in items) for state in ['queued','running','cancelling','cancelled','interrupted','completed','needs_review','draft','failed']}
    if status:items=[j for j in items if j['status']==status]
    if search:
        needle=search.casefold()
        items=[j for j in items if needle in (j.get('name','')+' '+j['id']).casefold()]
    fields=('id','name','status','processing_status','presentation_ready','stage','created','updated_at','duration','speech_language','presentation_language','template','mode','stage_durations','cache_hits','error_code','draft_mode','draft_on_gate_block','verification_mode')
    return dict(items=[{k:j.get(k) for k in fields} for j in items[offset:offset+limit]],total=len(items),counts=counts)


def atomic_replace(source,target):
    for attempt in range(9):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt==8:raise
            time.sleep(min(.01*2**attempt,.2))


def write_json(path, value):
    temporary = path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        atomic_replace(temporary,path)
    finally:
        try:temporary.unlink(missing_ok=True)
        except OSError:log.warning('Could not remove JSON temporary file')


def cleanup():
    if not settings.automatic_cleanup:
        return
    with lock, connect() as db:
        rows = db.execute('SELECT id, payload FROM jobs WHERE updated < ?', (time.time() - settings.job_ttl_hours * 3600,)).fetchall()
        for job_id, payload in rows:
            if json.loads(payload)['status'] not in ACTIVE:
                target = folder(job_id).resolve()
                root = (settings.data_dir / 'jobs').resolve()
                if target.parent != root:
                    raise ValueError('Unsafe cleanup path')
                shutil.rmtree(target, ignore_errors=False) if target.exists() else None
                db.execute('DELETE FROM jobs WHERE id=?', (job_id,))

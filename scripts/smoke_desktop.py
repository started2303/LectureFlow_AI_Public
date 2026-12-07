"""Real desktop-backend lifecycle, in an isolated data directory; no model calls."""
import os
import sys
import time
import json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
os.environ.pop('SSLKEYLOGFILE',None)
os.environ['PORT']='8001'
os.environ['DATA_DIR']=str(root/'data/quality/v10/desktop-smoke-data')
sys.path.insert(0,str(root))
from uuid import uuid4
from app.desktop import Backend, desktop_instance, webview_runtime
from app import storage
import httpx


def main():
    output=root/'data/quality/v10/desktop-lifecycle.json'
    rows=[]
    with desktop_instance() as first:
        assert first
        with desktop_instance() as repeated:assert not repeated
    rows.append(dict(check='native_single_instance',passed=True))
    backend=Backend()
    assert backend.ready() is None,'Port 8001 must be unused for the isolated smoke'
    started=time.perf_counter()
    try:
        ready=backend.start()
        rows.append(dict(check='automatic_backend_start',passed=not ready['reused'],pid=ready['pid'],seconds=round(time.perf_counter()-started,3)))
        second=Backend()
        try:
            repeat=second.start()
            assert repeat['reused'] and repeat['pid']==ready['pid']
            assert second.process is None
            rows.append(dict(check='reuse_same_backend',passed=True,pid=repeat['pid']))
        finally:assert second.close()=='reused_backend_retained'
        with httpx.Client(base_url=backend.url,trust_env=False) as client:
            assert client.post('/api/desktop/shutdown',headers={'X-LectureFlow-Desktop':'wrong'}).status_code==403
            assert client.get('/workspace').status_code==200
        job_id=str(uuid4());storage.save(dict(id=job_id,status='running',stage='cleaning',name='Lifecycle persistence control'))
        assert backend.close()=='active_work_retained'
        assert backend.ready()['active_jobs']==1
        rows.append(dict(check='closing_during_work_retains_backend',passed=True))
        storage.update(job_id,status='completed',stage='completed')
        assert backend.close()=='owned_backend_stopped'
        assert backend.ready() is None
        rows.append(dict(check='idle_owned_backend_shutdown',passed=True))
        reopened=Backend()
        try:
            reopened.start()
            assert storage.get(job_id)['status']=='completed'
            rows.append(dict(check='reopen_preserves_project',passed=True))
        finally:assert reopened.close()=='owned_backend_stopped'
        report=dict(passed=all(r['passed'] for r in rows),checks=rows,webview_runtime=webview_runtime(),
            limitation='Real backend lifecycle and Windows mutex. UI appearance is checked separately; no ASR performed.')
        storage.write_json(output,report)
        print(json.dumps(report,ensure_ascii=True))
    finally:backend.close()


if __name__=='__main__':main()

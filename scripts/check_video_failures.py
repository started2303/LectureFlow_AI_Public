"""Real FFmpeg + HTTP failure checks; no ASR/LLM fixtures or fake results."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import httpx

os.environ.pop('SSLKEYLOGFILE', None)


def main():
    directory=Path('data/quality/video-failure-inputs')
    directory.mkdir(parents=True,exist_ok=True)
    common=['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','color=s=320x240:r=10']
    subprocess.run(common+['-t','1','-c:v','libx264',str(directory/'no-audio.mp4')],check=True,timeout=30)
    subprocess.run(common+['-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','1','-c:v','libx264','-c:a','aac',str(directory/'silence.mp4')],check=True,timeout=30)
    (directory/'corrupt.mp4').write_bytes(b'deliberately corrupt media file')
    report={}
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=15,trust_env=False) as client:
        for path in directory.glob('*.mp4'):
            started=time.monotonic()
            with path.open('rb') as stream:
                response=client.post('/api/jobs',files={'file':(path.name,stream,'video/mp4')})
            response.raise_for_status()
            report[path.stem]=dict(job_id=response.json()['job_id'],upload_seconds=round(time.monotonic()-started,3))
        deadline=time.monotonic()+7200
        pending=set(report)
        while pending and time.monotonic()<deadline:
            for name in list(pending):
                entry=report[name]
                response=client.get('/api/jobs/'+entry['job_id']);response.raise_for_status()
                job=response.json()
                if job['status'] in {'queued','running'}:continue
                entry.update(status=job['status'],failed_stage=job.get('failed_stage'),error=job.get('error'),error_code=job.get('error_code'))
                entry['pptx_status']=client.get('/api/jobs/'+entry['job_id']+'/download/pptx').status_code
                assert job['status']=='failed' and entry['pptx_status']==409,entry
                pending.remove(name)
                print(name,json.dumps(entry,ensure_ascii=False),flush=True)
            if pending:time.sleep(2)
        assert not pending,'Failure-check deadline exceeded'
    Path('data/quality/video-failures.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()

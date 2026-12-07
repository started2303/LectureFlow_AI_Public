"""Finite serial before/after HTTP benchmark, preserving negative results and resumable job IDs."""
import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
import httpx
import psutil

ROOT=Path(__file__).resolve().parents[1]


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(temporary,path)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',required=True,choices=['before','after'])
    parser.add_argument('--code-root',type=Path,default=ROOT)
    parser.add_argument('--minutes',nargs='+',type=int,default=[5,10,20])
    parser.add_argument('--output',type=Path,default=ROOT/'data/quality/v151')
    args=parser.parse_args();code=args.code_root.resolve();args.output.mkdir(parents=True,exist_ok=True)
    path=args.output/(args.phase+'-matrix.json')
    records=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
    log=(args.output/(args.phase+'-server.log')).open('a',encoding='utf-8')
    with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False,timeout=180) as client:
        try:ready=client.get('/api/desktop/ready',timeout=5).raise_for_status().json()
        except httpx.ConnectError:ready=None
        if ready:
            if ready['active_jobs']:raise RuntimeError('Existing work is active; resume this finite benchmark after it finishes')
            process=psutil.Process(ready['pid'])
            if not any(Path(a).resolve() in {ROOT/'scripts/serve.py',code/'scripts/serve.py'} for a in process.cmdline()[1:]):
                raise RuntimeError('Only a verified LectureFlow server may be replaced')
            token=process.environ().get('LECTUREFLOW_DESKTOP_TOKEN')
            if not token:raise RuntimeError('Existing server has no graceful owner shutdown channel')
            client.post('/api/desktop/shutdown',headers={'X-LectureFlow-Desktop':token}).raise_for_status()
            process.wait(25)
        environment=dict(os.environ,DATA_DIR=str(ROOT/'data'),MODEL_DIR=str(ROOT/'models'),
                         PORT='8000',LECTUREFLOW_DESKTOP_TOKEN=secrets.token_urlsafe(32))
        backend=subprocess.Popen([str(ROOT/'.venv/Scripts/python.exe'),str(code/'scripts/serve.py')],
            cwd=code,env=environment,stdout=log,stderr=log,stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            if backend.poll() is not None:raise RuntimeError('Benchmark backend exited; inspect its log')
            try:
                if client.get('/api/desktop/ready',timeout=3).status_code==200:break
            except httpx.TransportError:pass
            time.sleep(.5)
        else:raise TimeoutError('Benchmark backend startup deadline')
        for minutes in args.minutes:
            previous=next((r for r in records if r['minutes']==minutes),None)
            if previous and previous.get('terminal'):continue
            video=ROOT/f'test_videos/v151/lecture-{minutes}m.mp4'
            if not previous:
                started=time.perf_counter()
                with video.open('rb') as handle:
                    response=client.post('/api/jobs',files={'file':(video.name,handle,'video/mp4')},
                        data={'speech_language':'auto','presentation_language':'kk','template':'scientific','mode':'academic'})
                job_id=response.raise_for_status().json()['job_id']
                row=dict(minutes=minutes,job_id=job_id,input_sha256=hashlib.sha256(video.read_bytes()).hexdigest(),
                         phase=args.phase,code_root=str(code),terminal=False,uploaded_at=time.time())
                records.append(row);write(path,records)
            else:row=previous;job_id=row['job_id'];started=None
            print(args.phase,minutes,'job',job_id,flush=True)
            deadline=time.monotonic()+5400;last=None
            while time.monotonic()<deadline:
                job=client.get('/api/jobs/'+job_id).raise_for_status().json()
                state=(job['status'],job['stage'],job.get('chunks_processed'))
                if state!=last:print(state,flush=True);last=state
                if job['status'] not in {'queued','running','cancelling'}:break
                time.sleep(2)
            else:raise TimeoutError('Benchmark timed out; job IDs saved for resume; worker is still running')
            directory=ROOT/'data/jobs'/job_id
            sampler=directory/'resource-profile.json'
            row.update(terminal=True,status=job['status'],error=job.get('error'),
                       stage_durations=job.get('stage_durations',{}),
                       measured_upload_to_terminal_seconds=round(time.perf_counter()-started,3) if started is not None else None,
                       resources=json.loads(sampler.read_text(encoding='utf-8')) if sampler.is_file() else None)
            audit=directory/'llm-profile.json'
            row['llm']=json.loads(audit.read_text(encoding='utf-8')) if audit.is_file() else None
            raw=directory/'original-transcript.json'
            row['raw_sha256']=hashlib.sha256(raw.read_bytes()).hexdigest() if raw.is_file() else None
            verification=args.output/f'{args.phase}-{minutes}m-smoke.json'
            check=subprocess.run([str(ROOT/'.venv/Scripts/python.exe'),str(code/'scripts/smoke_video.py'),
                '--job-id',job_id,'--require-render','--report',str(verification)],cwd=code,capture_output=True,timeout=180)
            row['smoke_exit_code']=check.returncode
            row['verification']=json.loads(verification.read_text(encoding='utf-8')) if verification.is_file() else None
            result_path=directory/'result.json'
            result=json.loads(result_path.read_text(encoding='utf-8')) if result_path.is_file() else {}
            row['notes_words']=sum(len(t.split()) for s in result.get('notes',{}).get('sections',[]) for t in s['text'])
            row['slides']=len((result.get('deck') or {}).get('slides',[]))
            row['claims']=len(result.get('verified_content',{}).get('claims',[]))
            row['coverage']=result.get('coverage_report')
            write(path,records)
            print('terminal',minutes,row['status'],row['measured_upload_to_terminal_seconds'],flush=True)
    print('Finite benchmark finished; backend retained for the application.',flush=True)


if __name__=='__main__':main()

"""Actual same-video cold, cached regeneration and theme-only export measurements."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID

os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import httpx
from pptx import Presentation
from app import storage


def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def info(job):
    return dict(job_id=job['id'],status=job['status'],seconds=round(job['finished_at']-job['started_at'],3),
        stages=job.get('stage_durations',{}),cache_hits=job.get('cache_hits',[]),asr_model=job.get('asr_model'),llm_model=job.get('llm_model'))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('video',type=Path);parser.add_argument('--output',type=Path,default=Path('data/quality/v5-benchmark'))
    parser.add_argument('--baseline-job');args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,'scripts/smoke_video.py',str(args.video),'--language','ru','--presentation-language','ru','--require-render','--report',str(args.output/'cold-smoke.json')]
    if subprocess.run(command).returncode:raise SystemExit('Cold run failed; no speed claim can be made')
    cold_report=json.loads((args.output/'cold-smoke.json').read_text(encoding='utf-8'));job_id=cold_report['job_id']
    with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False,timeout=180) as client:
        cold=client.get(f'/api/jobs/{job_id}').json();initial=client.get(f'/api/jobs/{job_id}/result').json()
        report=dict(input=str(args.video),input_sha256=hashlib.sha256(args.video.read_bytes()).hexdigest(),cold=info(cold))
        if args.baseline_job:
            baseline=client.get(f'/api/jobs/{UUID(args.baseline_job)}');baseline.raise_for_status();report['baseline']=info(baseline.json())
        raw=storage.folder(job_id)/'original-transcript.json';raw_hash=hashlib.sha256(raw.read_bytes()).hexdigest()
        response=client.post(f'/api/jobs/{job_id}/regenerate');response.raise_for_status();last=None;deadline=time.monotonic()+1800
        while time.monotonic()<deadline:
            current=client.get(f'/api/jobs/{job_id}').json();state=(current['status'],current['stage'])
            if state!=last:print('Regeneration:',state,flush=True);last=state
            if current['status'] not in {'queued','running'}:break
            time.sleep(2)
        if current['status']!='completed':
            report['cached_regeneration']=current;report['passed']=False;write(args.output/'report.json',report);raise SystemExit('Regeneration did not pass')
        report['cached_regeneration']=info(current)
        regenerated=client.get(f'/api/jobs/{job_id}/result').json()
        assert initial['quality']['claim_report']['texts']==regenerated['quality']['claim_report']['texts'],'Regeneration rewrote cached facts'
        assert 'source_analysis' in current.get('cache_hits',[]),'Source analysis was not reused'
        assert 'transcription' not in current.get('stage_durations',{}),'Regeneration reran ASR'
        deck=regenerated['deck'];deck['theme']='dark';log=Path('data/app.log');before=len(log.read_text(encoding='utf-8').splitlines())
        started=time.monotonic();response=client.put(f'/api/jobs/{job_id}/slides',json=deck);response.raise_for_status();seconds=time.monotonic()-started
        assert response.json()['theme_only'],'Theme-only export changed factual content'
        exported=client.get(f'/api/jobs/{job_id}/download/pptx');exported.raise_for_status();prs=Presentation(io.BytesIO(exported.content))
        assert all(str(slide.background.fill.fore_color.rgb)=='101C2A' for slide in prs.slides),'Theme is not reflected in the actual PPTX'
        inference_calls=[line for line in log.read_text(encoding='utf-8').splitlines()[before:] if 'Ollama start' in line]
        assert not inference_calls,'Theme export invoked the model'
        assert hashlib.sha256(raw.read_bytes()).hexdigest()==raw_hash,'Original transcript changed'
        report['theme_only']=dict(seconds=round(seconds,3),render=response.json()['render_report'],model_calls=len(inference_calls),theme='dark',pptx_pages=len(prs.slides))
        report.update(passed=True,raw_sha256_before=raw_hash,raw_sha256_after=hashlib.sha256(raw.read_bytes()).hexdigest(),scope='Actual single-machine observations; no general speed or ASR accuracy guarantee')
        write(args.output/'report.json',report);print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()

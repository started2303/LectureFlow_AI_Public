"""Actual selected-heading revision: assert every factual bullet and other slide stays unchanged."""
import argparse
import copy
import json
import os
from pathlib import Path
import time
import sys
from uuid import UUID
os.environ.pop('SSLKEYLOGFILE',None)
sys.stdout.reconfigure(encoding='utf-8')
import httpx


def main():
    parser=argparse.ArgumentParser();parser.add_argument('job_id');parser.add_argument('--index',type=int,default=1);args=parser.parse_args()
    job_id=str(UUID(args.job_id))
    with httpx.Client(base_url='http://127.0.0.1:8000',trust_env=False,timeout=30) as client:
        before=client.get(f'/api/jobs/{job_id}/result').json()['deck']
        response=client.post(f'/api/jobs/{job_id}/slides/{args.index}/regenerate');response.raise_for_status()
        deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            job=client.get(f'/api/jobs/{job_id}').json()
            if job['status'] not in {'running','queued'}:break
            time.sleep(2)
        report=dict(job_id=job_id,status=job['status'],error=job.get('error',''),scope='Selected heading only, actual local inference')
        if job['status']=='completed':
            after=client.get(f'/api/jobs/{job_id}/result').json()['deck']
            assert before['slides'][args.index]['title']!=after['slides'][args.index]['title']
            expected=copy.deepcopy(before);expected['slides'][args.index]['title']=after['slides'][args.index]['title']
            assert after==expected,'Facts or other slides changed during the selected-heading revision'
            assert 'transcription' not in job.get('stage_durations',{})
            download=client.get(f'/api/jobs/{job_id}/download/pptx');download.raise_for_status()
            report.update(passed=True,old_title=before['slides'][args.index]['title'],new_title=after['slides'][args.index]['title'],seconds=job['finished_at']-job['started_at'],unchanged='all factual bullets and all other slides',downloads='PPTX OK')
        else:report['passed']=False
        Path('data/quality/v5-slide-revision.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False),flush=True)
        if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()

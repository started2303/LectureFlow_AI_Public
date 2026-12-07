"""Read-only current-run profile of a real job; no inference, no downloads."""
import argparse
import hashlib
import json
import sys
from pathlib import Path
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.services.performance import inference_profile

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('job_id',type=UUID)
    parser.add_argument('--report',type=Path);args=parser.parse_args()
    job_id=str(args.job_id);job=storage.get(job_id)
    if not job:raise SystemExit('Job not found')
    directory=storage.folder(job_id);stages=job.get('stage_durations',{})
    resources=directory/'resource-profile.json';raw=directory/'original-transcript.json'
    resource_value=json.loads(resources.read_text(encoding='utf-8')) if resources.is_file() else None
    # During retry the last completed sampler report can still be on disk.
    # Never label its timings as the currently running attempt.
    if resource_value and resource_value.get('started_at',0)<job.get('started_at',0)-1:
        resource_value=None
    value=dict(job_id=job_id,status=job['status'],stages=stages,
        slowest_stages=sorted(stages.items(),key=lambda pair:pair[1],reverse=True)[:3],
        asr_model=job.get('asr_model'),device=job.get('device'),generator_model=job.get('llm_model'),
        verification_model=job.get('verification_model'),
        uploaded_to_terminal_seconds=round(job['finished_at']-job['created'],3) if job.get('finished_at') else None,
        raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest() if raw.is_file() else None,
        attempt_wall_seconds=round(job['finished_at']-job['started_at'],3) if job.get('finished_at') and job.get('started_at') else None,
        timing_scope='Current attempt stages/resources; uploaded_to_terminal_seconds includes all retries and idle intervals',
        resources=resource_value,
        inference=inference_profile(directory,job.get('started_at',0)))
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(value,ensure_ascii=True,indent=2))

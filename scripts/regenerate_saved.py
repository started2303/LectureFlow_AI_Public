"""Saved-project regression without ASR; never downloads models.

An explicit --reuse-verified accepts a previous source-analysis checkpoint after
current provenance/number checks. Academic writing and final gates still run.
"""
import argparse
import hashlib
import json
import logging
import sys
import time
from pathlib import Path
from uuid import UUID

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.schemas import Transcript
from app.services import jobs,pipeline_cache
from app.services.performance import inference_profile


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--reuse-verified',action='store_true')
    parser.add_argument('--reuse-generated',action='store_true')
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--draft-on-gate-block',action='store_true',
                        help='Carry a source-coverage gate stop on to a DRAFT (never verified). Off by default.')
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    job_id=str(args.job_id);directory=storage.folder(job_id)
    def hashes():
        return {name:hashlib.sha256((directory/name).read_bytes()).hexdigest()
                for name in ['original-transcript.json','manual-transcript.json','asr-output.json'] if (directory/name).is_file()}
    with storage.single_instance():
        result=jobs.read_result(job_id)
        if not result or not (result.get('cleaning_complete') or result.get('edited')):
            raise SystemExit('A completed or manually edited transcript is required; no ASR/reanalysis was started')
        if storage.get(job_id)['status'] in storage.ACTIVE:raise SystemExit('Project is already active')
        before=hashes();migration=None
        if args.reuse_verified:
            transcript=Transcript.model_validate(result['transcript'])
            old=json.loads((directory/'content-cache.json').read_text(encoding='utf8'))
            content=pipeline_cache.read(directory,old['key'],transcript)
            if content is None:raise SystemExit('Saved claims failed current provenance/number validation')
            signature=pipeline_cache.key(transcript)
            if not signature:raise SystemExit('Local model digests unavailable; checkpoint was not changed')
            migration=dict(previous_key=old['key'],current_key=signature,
                policy='Explicit reuse of user-approved saved verified claims; current deterministic checks passed. Final academic/source/scientific gates remain enabled.')
            pipeline_cache.write(directory,signature,content)
        # The draft flag is set for this run only, never inherited.
        storage.update(job_id,draft_on_gate_block=args.draft_on_gate_block,draft_mode=False)
        started=time.perf_counter()
        jobs.process(job_id,regenerate=True,reuse_generated=args.reuse_generated)
        job=storage.get(job_id);result=jobs.read_result(job_id)
        after=hashes()
        value=dict(job_id=job_id,category='saved_project_regression_without_asr',status=job['status'],
            seconds=round(time.perf_counter()-started,3),stage_durations=job.get('stage_durations'),
            cache_hits=job.get('cache_hits'),error=job.get('error'),checkpoint_reuse=migration,
            draft_on_gate_block=bool(job.get('draft_on_gate_block')),draft_mode=bool(job.get('draft_mode')),
            unverified_places=len((result.get('draft_mode') or {}).get('unverified_places',[])),
            slides=len((result.get('deck') or {}).get('slides',[])),immutable_hashes_before=before,
            immutable_hashes_after=after,immutable_inputs_unchanged=before==after,
            inference=inference_profile(directory,job['started_at']))
        args.report.parent.mkdir(parents=True,exist_ok=True);storage.write_json(args.report,value)
        print(json.dumps(value,ensure_ascii=True,indent=2))
        return 0 if job['status']=='completed' and before==after else 1


if __name__=='__main__':raise SystemExit(main())

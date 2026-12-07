"""Offline envelope for saved notes/coverage; never infers cache hits for future prose."""
import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from app.models.content import VerifiedLecture
from app.models.schemas import Transcript
from app.services.academic_notes import source_sections
from app.services.notes_coverage import _source_units


def estimate(directory: Path, cap=120, reserve=15):
    saved=json.loads((directory/'result.json').read_text(encoding='utf-8'))
    transcript=Transcript.model_validate(saved['transcript'])
    content=VerifiedLecture.model_validate(saved['verified_content'])
    batches=source_sections(content,transcript)
    units=[len(_source_units({item['source_id']:item['text'] for item in batch})) for batch in batches]
    # SourceComparisons: two JSON attempts, then one defective-unit retry with
    # two attempts. GapComparisons: one call per 16 proposed omissions.
    comparison_per_audit=sum(4+math.ceil(n/16) for n in units)
    rounds=2  # notes_coverage.complete default; includes three audits.
    audit_envelope=(rounds+1)*comparison_per_audit
    events=[]
    log=directory/'notes-coverage-requests.jsonl'
    if log.is_file():events=[json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    outcomes=Counter((row['schema'],row['outcome']) for row in events)
    files=list((directory/'notes-coverage-checkpoints').glob('*.json'))
    intact=0
    for path in files:
        try:
            row=json.loads(path.read_text(encoding='utf-8'))
            from app.services.academic_notes import digest
            intact+=row.get('sha256')==digest(row.get('payload'))
        except (OSError,ValueError,TypeError):pass
    return dict(cap=cap,reserve=reserve,available_for_new_calls=cap-reserve,
        passage_count=len(batches),source_unit_counts=units,coverage_rounds=rounds,
        coverage_comparison_envelope=audit_envelope,
        envelope_excludes='Notes writer, source binding, scientific review, repair generation, span preservation and retries outside coverage comparisons.',
        saved_coverage_checkpoint_files=len(files),intact_coverage_checkpoint_files=intact,
        observed_coverage_request_events=len(events),observed_outcomes={f'{k[0]}:{k[1]}':v for k,v in outcomes.items()},
        future_cache_hits='Unknown until the exact request key and validated payload match future notes.',
        go=False,
        reason='Comparison envelope alone exceeds available new calls' if audit_envelope>cap-reserve else 'Additional stages have no demonstrated bound within remaining calls')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_dir',type=Path);parser.add_argument('--report',type=Path)
    args=parser.parse_args();result=estimate(args.job_dir)
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))

"""Real sequential editor/verifier calls on a saved genuine ASR fragment."""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE',None)
from app.models.schemas import Transcript
from app.services.cleaning import clean_transcript
from app.services.llm import model_session,AUDIT_DIRECTORY


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('transcript',type=Path)
    parser.add_argument('--segment',type=int,default=1)
    parser.add_argument('--output-dir',type=Path,default=Path('data/quality/model-session-check'))
    args=parser.parse_args()
    original=args.transcript.read_bytes()
    raw=Transcript.model_validate_json(original)
    if not 0<=args.segment<len(raw.segments):parser.error('Invalid segment index')
    raw=raw.model_copy(update={'segments':[raw.segments[args.segment]]})
    args.output_dir.mkdir(parents=True,exist_ok=True)
    token=AUDIT_DIRECTORY.set(args.output_dir)
    report=dict(source=str(args.transcript),source_sha256=hashlib.sha256(original).hexdigest(),source_segment_ids=[args.segment])
    started=time.monotonic()
    try:
        with model_session():
            clean,audit=clean_transcript(raw)
        report.update(transport_passed=True,clean=clean.model_dump(),audit=audit)
    except Exception as exc:
        report.update(transport_passed=False,error=str(exc))
    finally:AUDIT_DIRECTORY.reset(token)
    report['seconds']=time.monotonic()-started
    (args.output_dir/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    raise SystemExit(0 if report['transport_passed'] else 1)

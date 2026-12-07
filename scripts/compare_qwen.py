"""Same recognized fragment, two local editors; results are not reference metrics."""
import json
import os
import sys
import time
import argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE',None)
from app.models.schemas import Transcript,Segment
from app.config import settings
from app.services.cleaning import clean_transcript
from app.services.llm import AUDIT_DIRECTORY

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser();parser.add_argument('--models',nargs='+',default=['qwen2.5:3b','qwen3:4b-instruct-2507-q4_K_M'])
    parser.add_argument('--input',type=Path,default=Path('data/quality/large-hints.json'))
    parser.add_argument('--output-dir',type=Path,default=Path('data/quality'))
    parser.add_argument('--verification-model',help='Local verifier for this experiment only; runtime settings are unchanged')
    parser.add_argument('--thinking',action='store_true',help='Enable reasoning for capable local Qwen models')
    parser.add_argument('--start',type=int,default=0,help='First source segment, inclusive')
    parser.add_argument('--stop',type=int,help='Last source segment, exclusive')
    args=parser.parse_args()
    if args.verification_model:settings.verification_model=args.verification_model
    settings.ollama_think=args.thinking
    data=json.loads(args.input.read_text(encoding='utf-8'))
    raw=Transcript(language='kk',model=data.get('model','large-v3'),device='cuda',segments=[Segment(**s) for s in data['segments']])
    source_ids=list(range(len(raw.segments)))[args.start:args.stop]
    if not source_ids:parser.error('Selected segment range is empty')
    raw=raw.model_copy(update={'segments':raw.segments[args.start:args.stop]})
    had_errors=False
    for name in args.models:
        audit_dir=args.output_dir/name.replace(':','-').replace('/','-');audit_dir.mkdir(parents=True,exist_ok=True)
        token=AUDIT_DIRECTORY.set(audit_dir)
        started=time.monotonic()
        try:
            clean,audit=clean_transcript(raw,model=name)
            result=dict(model=name,seconds=time.monotonic()-started,clean=clean.model_dump(),audit=audit,
                verbatim_segments=sum(a.text==b.text for a,b in zip(raw.segments,clean.segments)),
                needs_review_segments=sum(s.needs_review for s in clean.segments))
        except Exception as exc:
            had_errors=True
            result=dict(model=name,error=str(exc),seconds=time.monotonic()-started)
        finally:AUDIT_DIRECTORY.reset(token)
        result.update(source_input=str(args.input),source_segment_ids=source_ids,verification_model=settings.verification_model,thinking=args.thinking)
        args.output_dir.mkdir(parents=True,exist_ok=True)
        path=args.output_dir/('compare-'+name.replace(':','-').replace('/','-')+'.json')
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(name,result.get('error') or ' '.join(s.text for s in clean.segments),flush=True)
    raise SystemExit(1 if had_errors else 0)

"""Real local model calibration on labelled positive/negative controls, not ASR."""
import argparse
import json
import os
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE',None)
from app.config import settings
from app.services.llm import review_claims,AUDIT_DIRECTORY


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--models',nargs='+',required=True)
    parser.add_argument('--thinking',action='store_true',help='Enable local reasoning for capable Qwen models')
    parser.add_argument('--output-dir',type=Path,default=Path('data/quality/verifier'))
    args=parser.parse_args()
    settings.ollama_think=args.thinking
    cases=json.loads(args.input.read_text(encoding='utf-8'))
    candidates=[{k:v for k,v in c.items() if k!='expected'} for c in cases]
    expected={c['item_id'] for c in cases if c['expected']!='supported'}
    all_passed=True
    for model in args.models:
        directory=args.output_dir/model.replace(':','-').replace('/','-')
        if args.thinking:directory=directory.with_name(directory.name+'-thinking')
        directory.mkdir(parents=True,exist_ok=True)
        token=AUDIT_DIRECTORY.set(directory);settings.verification_model=model
        started=time.monotonic()
        try:
            review=review_claims(candidates,'Check mathematical meaning, the exact cited evidence, and operations. A true textbook fact with the wrong citation is unsupported. Multiplication and addition are different operations.')
            rejected={issue.item_id for issue in review.issues}
            result=dict(model=model,review=review.model_dump(),expected_rejected=sorted(expected),rejected=sorted(rejected),controls_passed=rejected==expected)
        except Exception as exc:
            result=dict(model=model,error=str(exc),controls_passed=False)
        finally:AUDIT_DIRECTORY.reset(token)
        result['seconds']=round(time.monotonic()-started,2)
        result['thinking']=args.thinking
        all_passed=all_passed and result['controls_passed']
        (directory/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False),flush=True)
    raise SystemExit(0 if all_passed else 1)

"""Finite local model comparison on hand-labelled scientific counterexamples.

Not an ASR benchmark. Run only with the LectureFlow server stopped.
No model installation, persistent setting change or download is performed.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app import storage
from app.config import settings
from app.services import llm


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--models',nargs='+',default=['qwen3:8b','qwen3:14b'])
    parser.add_argument('--output',type=Path,default=Path('data/quality/v9/scientific-model-controls'))
    args=parser.parse_args()
    try:
        with httpx.Client(trust_env=False,timeout=3) as client:client.get(f'http://127.0.0.1:{settings.port}/api/health')
    except httpx.ConnectError:pass
    else:raise RuntimeError('Stop the LectureFlow server before standalone model comparison')
    controls=[
        ('definition','Матрица сандардан тұратын тік төртбұрышты кесте.',True),
        ('row_vector','Бір жолдан тұратын матрица жолдық вектор деп аталады.',True),
        ('scalar','Матрицаны санға көбейту үшін әр элементін осы санға көбейтеміз.',True),
        ('particular','Берілген матрицада үш жол және үш баған бар.',True),
        ('diagonal_counts','Қатар мен баған саны бірдей элементтер бас диагональ болып табылады.',False),
        ('unfinished_vector','Вектор баған қатарда берілген.',False),
        ('subscription','Сабақты ұнатсаңыз, каналға тапсырыңыз.',False),
        ('digit_narration','Содан кейін 1, минус 3, минус 2, нөліп, сондай-ақ үлкендер.',False)]
    candidates=[dict(item_id=i,claim=text,evidence=[text]) for i,(_,text,_) in enumerate(controls)]
    rows=[]
    with llm.model_session():
        for model in args.models:
            settings.verification_model=model
            directory=args.output/model.replace(':','-');directory.mkdir(parents=True,exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(directory);started=time.perf_counter()
            try:
                review=llm._review_claims(candidates,
                    'The claim must be a complete, intelligible academic assertion with a stated subject and conditions. '
                    'Reject narration, unfinished digit lists, tautologies and mathematically wrong or ambiguous definitions even when repeated in the source.',scientific=True)
                rejected={item.item_id:item.reason for item in review.issues}
                cases=[dict(name=name,text=text,expected_supported=expected,supported=i not in rejected,
                            correct=(i not in rejected)==expected,reason=rejected.get(i,'')) for i,(name,text,expected) in enumerate(controls)]
                row=dict(model=model,seconds=round(time.perf_counter()-started,3),correct=sum(c['correct'] for c in cases),total=len(cases),cases=cases)
            except (ValueError,llm.LocalInferenceError) as exc:
                row=dict(model=model,seconds=round(time.perf_counter()-started,3),error=str(exc),correct=0,total=len(controls))
            finally:llm.AUDIT_DIRECTORY.reset(token)
            rows.append(row);storage.write_json(args.output/'report.json',dict(models=rows,scope='Hand-labelled text controls only; not ASR or full scientific acceptance'))
            print(json.dumps(row,ensure_ascii=True),flush=True)


if __name__=='__main__':main()

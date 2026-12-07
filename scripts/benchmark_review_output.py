"""Before/after on identical local entailment controls. No ASR or downloads."""
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import settings,ROOT
from app import storage
from app.services import llm
from app.services.performance import inference_profile


def main():
    cases=[
        ('definition','A matrix contains rows and columns.','A matrix contains rows and columns.',True),
        ('translation','Матрица состоит из строк и столбцов.','Матрица жолдар мен бағандардан тұрады.',True),
        ('ordinal','Первый столбец содержит число 7.','Бірінші бағанда 7 саны бар.',True),
        ('scalar','Multiply every matrix entry by two.','Each entry of the matrix is multiplied by two.',True),
        ('particular','The given matrix has three rows and two columns.','This matrix has three rows and two columns.',True),
        ('invented_number','The entry equals 3.','The entry equals 999.',False),
        ('swapped_shape','The given matrix has one row and two columns.','The given matrix has two rows and one column.',False),
        ('application','A matrix is an array of numbers.','Matrices are used in medical diagnosis.',False),
        ('changed_factor','The result is 2A.','The result is 3A.',False)]
    candidates=[dict(item_id=i,claim=claim,evidence=[source]) for i,(_,source,claim,_) in enumerate(cases)]
    output=ROOT/'data/quality/v10/review-output';output.mkdir(parents=True,exist_ok=True)
    rows=[]
    with llm.model_session():
        for concise in (False,True):
            directory=output/('concise' if concise else 'baseline');directory.mkdir(exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(directory);started=time.perf_counter();wall=time.time()
            try:
                review=llm._review_claims(candidates,'Faithful translation and paraphrase are allowed. Preserve ordinal roles, quantities and operations.',concise_support=concise)
                rejected={f.item_id:f for f in review.issues}
                checks=[dict(name=name,source=source,claim=claim,expected_supported=expected,
                    supported=i not in rejected,correct=(i not in rejected)==expected) for i,(name,source,claim,expected) in enumerate(cases)]
                row=dict(mode='concise' if concise else 'baseline',seconds=round(time.perf_counter()-started,3),
                    correct=sum(c['correct'] for c in checks),total=len(checks),cases=checks,
                    profile=inference_profile(directory,wall))
            finally:llm.AUDIT_DIRECTORY.reset(token)
            rows.append(row);storage.write_json(output/'report.json',dict(model=settings.verification_model,runs=rows,
                limitation='Identical hand-labelled text controls only. Fixed run order and OS/model caches affect wall time; compare generation duration and tokens separately. Not full-video speed or ASR accuracy.'))
            print(json.dumps({k:v for k,v in row.items() if k not in {'cases','profile'}}),flush=True)


if __name__=='__main__':
    with storage.single_instance():main()

"""Local Kazakh mathematics probe, scored by exact SymPy results, not a model."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.models.schemas import StrictModel
from app.services import llm,knowledge
from app import storage
from pydantic import Field
import sympy as sp
import argparse
import json
import re
import time


class Answer(StrictModel):
    rows:int
    columns:int
    can_add:bool
    transpose:list[list[int]]
    doubled:list[list[int]]
    explanation:str=Field(min_length=20,max_length=500)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('models',nargs='+');args=parser.parse_args()
    directory=Path('data/quality/refactor-math-comparison');directory.mkdir(parents=True,exist_ok=True)
    a=sp.Matrix([[1,2,3],[4,5,6]]);b=sp.eye(2);rows=[]
    citation=knowledge.load_evidence('matrices')
    prompt='Қазақ тілінде есепті шығар. A=[[1,2,3],[4,5,6]], B=[[1,0],[0,1]]. '+\
        'A матрицасының жолдары мен бағандарының санын, A+B қосындысының анықталуын, A транспонирленген матрицасын және 2A нәтижесін бер. '+\
        'explanation: матрицаның анықтамасын және қосу шарты туралы қысқа түсінікті түсіндірме жаз. '+\
        'Дереккөз анықтамасы:\n'+citation.excerpt
    for model in args.models:
        work=directory/re.sub(r'[^\w.-]','_',model);work.mkdir(exist_ok=True)
        token=llm.AUDIT_DIRECTORY.set(work);start=time.perf_counter()
        try:
            with llm.model_session():answer=llm.request_json(Answer,prompt,model=model)
            checks=dict(dimensions=(answer.rows,answer.columns)==a.shape,
                addition=answer.can_add==(a.shape==b.shape),transpose=answer.transpose==a.T.tolist(),
                scalar=answer.doubled==(2*a).tolist())
            row=dict(model=model,checks=checks,score=sum(checks.values()),maximum=4,seconds=round(time.perf_counter()-start,3))
            storage.write_json(work/'answer.json',answer.model_dump())
        except Exception as exc:row=dict(model=model,error_type=type(exc).__name__)
        finally:llm.AUDIT_DIRECTORY.reset(token)
        rows.append(row);storage.write_json(directory/'report.json',rows);print(json.dumps(row),flush=True)

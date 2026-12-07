"""Actual installed-model controls on saved real ASR claims; no video acceptance."""
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.config import settings
from app.models.content import VerifiedLecture
from app.services import llm
from app.services.claim_translation import translate_claims
from app.services.slide_critic import review_scientific

def main():
    directory=Path('data/quality/v14/current-model-controls');directory.mkdir(parents=True,exist_ok=True)
    content=VerifiedLecture.model_validate(json.loads(Path('data/jobs/ceaeefba-fc1a-484d-9719-3846875b6ec4/verified-content.json').read_text(encoding='utf-8')))
    claims={c.id:c for c in content.claims if c.id in [0,1,6,7,9]}
    controls=[
        ('Третья строка исходной матрицы записывается как второй столбец.',False),
        ('При транспонировании третья строка становится третьим столбцом.',True),
        ('Матрицы умножаются, если столбцы первой равны строкам второй.',False),
        ('Число столбцов первой матрицы должно равняться числу строк второй матрицы.',True)]
    rows=[]
    # Exactly two existing models, sequentially. No configuration change or download.
    with llm.model_session():
        for model in dict.fromkeys([settings.ollama_model,'qwen3:8b']):
            settings.ollama_model=model;settings.verification_model=model
            audit=directory/model.replace(':','_');audit.mkdir(exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(audit);started=time.perf_counter()
            try:
                verdicts=review_scientific([dict(item_id=i,text=t) for i,(t,_) in enumerate(controls)],model)
                texts,report=translate_claims(claims,'kk')
                row=dict(model=model,seconds=round(time.perf_counter()-started,3),
                    scientific_controls=[dict(text=controls[v['item_id']][0],expected_clear=controls[v['item_id']][1],**v) for v in verdicts],
                    translated=texts,requested=len(claims),translation_report=report,
                    scope='Saved real ASR claims and hand-labelled text controls; not an end-to-end video result')
                rows.append(row);storage.write_json(directory/'report.json',rows)
                print(model,'accepted translations',len(texts),'/',len(claims),flush=True)
            finally:llm.AUDIT_DIRECTORY.reset(token)

if __name__=='__main__':
    with storage.single_instance():main()

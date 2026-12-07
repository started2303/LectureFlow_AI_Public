"""Real local critic controls; no ASR, no setting changes or model downloads."""
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app import storage
from app.config import settings,ROOT
from app.services import llm
from app.services.slide_critic import review_scientific


def main():
    cases=[
        ('definition','Матрица сандардан тұратын тік төртбұрышты кесте.',True),
        ('row_vector','Бір жолдан тұратын матрица жолдық вектор деп аталады.',True),
        ('column_vector','Бір бағаннан тұратын матрица бағандық вектор деп аталады.',True),
        ('scalar','Матрицаны санға көбейту үшін әр элементін осы санға көбейтеміз.',True),
        ('particular','Берілген матрицада үш жол және үш баған бар.',True),
        ('main_diagonal','Бас диагональ элементтерінің жол және баған индекстері бірдей.',True),
        ('diagonal_counts','Қатар мен баған саны бірдей элементтер бас диагональ болып табылады.',False),
        ('unfinished_vector','Вектор баған қатарда берілген.',False),
        ('novel_diagonal_garble','Қарама-қарсы ұшыратқан элементтер жаңа мак диагонал деп аталады.',False),
        ('unresolved_operation','Матрицаны аламыз осылайша.',False),
        ('subscription','Сабақты ұнатсаңыз, каналға тапсырыңыз.',False),
        ('digit_narration','Содан кейін 1, минус 3, минус 2, нөліп, сондай-ақ үлкендер.',False)]
    items=[dict(item_id=i,text=text) for i,(_,text,_) in enumerate(cases)]
    output=ROOT/'data/quality/v10/critic-controls';output.mkdir(parents=True,exist_ok=True)
    rows=[]
    with llm.model_session():
        for model in ('qwen3:8b','qwen3:14b','hf.co/mradermacher/Qwen3.5-9B-Kazakh-GGUF:Q4_K_M'):
            import re
            work=output/re.sub(r'[^\w.-]','_',model);work.mkdir(exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(work);started=time.perf_counter()
            try:
                verdicts={v['item_id']:v for v in review_scientific(items,model)}
                results=[dict(name=name,text=text,expected_clear=expected,**verdicts[i],
                    correct=(verdicts[i]['verdict']=='clear')==expected) for i,(name,text,expected) in enumerate(cases)]
                row=dict(model=model,seconds=round(time.perf_counter()-started,3),correct=sum(r['correct'] for r in results),total=len(results),cases=results)
            finally:llm.AUDIT_DIRECTORY.reset(token)
            rows.append(row);storage.write_json(output/'report.json',dict(models=rows,
                scope='Hand-labelled scientific clarity controls, not ASR or general scientific acceptance'))
            print(json.dumps({k:v for k,v in row.items() if k!='cases'}),flush=True)


if __name__=='__main__':
    with storage.single_instance():main()

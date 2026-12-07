"""Render installed themes locally. Layout fixture, never ASR/science acceptance."""
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.models.schemas import Deck,Slide
from app.services.slides import create_pptx
from app.services.slide_rendering import render_and_check
from app.services.presentation_themes import THEMES

def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('data/quality/v15/themes'))
    args=parser.parse_args()
    root=args.output;root.mkdir(parents=True,exist_ok=True)
    reports=[]
    for theme in THEMES:
        directory=root/theme;directory.mkdir(exist_ok=True)
        deck=Deck(lecture_title='Матрицалар және амалдар',language='kk',keywords=['матрица'],theme=theme,slides=[
            Slide(title='Матрицалар және амалдар',layout='title',summary='Құрылым, өлшем және есептеу',source_timestamps=[0]),
            Slide(title='Матрицаның өлшемі',layout='definition',bullets=['Матрица сандардың тікбұрышты кестесі түрінде жазылады.','Матрицаның өлшемі жолдар мен бағандар санымен анықталады.'],source_timestamps=[7]),
            Slide(title='Скалярға көбейту',layout='formula',bullets=['Матрицаны скалярға көбейткенде оның әрбір элементі осы санға көбейтіледі.'],formula='B = 2A',matrix=[[1,2,3],[4,5,6]],result_matrix=[[2,4,6],[8,10,12]],source_timestamps=[26]),
            Slide(title='Есептеу реті',layout='process',bullets=['Матрицаның жолдары мен бағандарын санаңыз.','Әрбір элементті берілген скалярға көбейтіңіз.','Нәтиженің өлшемін бастапқы матрицамен салыстырыңыз.'],source_timestamps=[40])])
        started=time.perf_counter();path=directory/'layout-fixture.pptx';create_pptx(deck,path)
        report=render_and_check(path,deck,directory/'preview')
        reports.append(dict(theme=theme,seconds=round(time.perf_counter()-started,3),render=report,scientific_acceptance=False,scope='Handwritten layout fixture; no ASR or LLM'))
        (root/'report.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf-8')
        print(theme,report['status'],flush=True)
if __name__=='__main__':main()

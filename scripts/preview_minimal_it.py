"""Render a saved lecture deck in Minimal IT; no ASR or model inference."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.models.schemas import Deck
from app.services.slide_layouts import create_academic_pptx
from app.services.slide_rendering import render_and_check


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('job_id')
    parser.add_argument('--output',type=Path,default=Path('data/quality/minimal-it'))
    args=parser.parse_args()
    from uuid import UUID
    job_id=str(UUID(args.job_id))
    result=json.loads((settings.data_dir/'jobs'/job_id/'result.json').read_text(encoding='utf-8'))
    deck=Deck.model_validate(result['deck']).model_copy(deep=True,update={'theme':'premium'})
    # Remove old generic subtitles from the preview, retaining actual content.
    generic={'Подтверждённые утверждения лекции','Дәрістің тексерілген тұжырымдары','Verified lecture assertions'}
    for slide in deck.slides:
        if slide.summary in generic:slide.summary=''
    args.output.mkdir(parents=True,exist_ok=True)
    output=args.output/'presentation.pptx'
    create_academic_pptx(deck,output,source_url=f'http://127.0.0.1:{settings.port}/workspace?job={job_id}')
    report=render_and_check(output,deck,args.output)
    report.update(source_job=job_id,scope='Saved lecture re-rendered; no new inference or scientific acceptance')
    (args.output/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(report['status'],len(report['pages']),output,flush=True)


if __name__=='__main__':main()

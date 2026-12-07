"""Render four themes from an existing real deck; no inference or job mutation."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from app.config import settings
from app.models.schemas import Deck
from app.services.slide_layouts import create_academic_pptx
from app.services.slide_rendering import render_and_check
from app.services.presentation_themes import THEMES


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('job_id')
    parser.add_argument('--output',type=Path,default=Path('data/quality/themes'))
    args=parser.parse_args()
    from uuid import UUID
    job_id=str(UUID(args.job_id))
    result=json.loads((settings.data_dir/'jobs'/job_id/'result.json').read_text(encoding='utf-8'))
    deck=Deck.model_validate(result['deck'])
    reports={}
    for key in THEMES:
        directory=args.output/key;directory.mkdir(parents=True,exist_ok=True)
        themed=deck.model_copy(update={'theme':key})
        pptx=directory/'presentation.pptx'
        create_academic_pptx(themed,pptx,source_url=f'http://127.0.0.1:{settings.port}/workspace?job={job_id}')
        reports[key]=render_and_check(pptx,themed,directory)
        print(key,reports[key]['status'],len(reports[key]['pages']),flush=True)
    (args.output/'verification.json').write_text(json.dumps(dict(source_job=job_id,
        scope='Rendering existing deck only; no new ASR or scientific validation',themes=reports),indent=2),encoding='utf-8')


if __name__=='__main__':main()

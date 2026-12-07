"""Re-export saved real content for visual comparison, without new ASR/LLM.

This is layout QA on previously generated text, not fresh scientific acceptance.
"""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.schemas import Deck,Transcript
from app.models.content import VerifiedLecture
from app.services import education,llm
from app.services.slides import create_pptx
from app.services.slide_rendering import render_and_check
from app.services.presentation_design import inspect_design
from app.services.academic_guard import validate_assertion


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--job-id',default='adaa0fc7-c7a3-4272-8ef6-45cdedd53a12')
    parser.add_argument('--output',type=Path,default=Path('data/quality/v8/design'))
    parser.add_argument('--theme',choices=['academic','scientific','premium','dark','mathematical','technology'],default='scientific')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    value=json.loads((storage.folder(args.job_id)/'result.json').read_text(encoding='utf-8'))
    deck=Deck.model_validate(value['deck']);deck.theme=args.theme
    deck.slides=[s for s in deck.slides if s.origin=='lecture']
    content=VerifiedLecture.model_validate(value['verified_content'])
    findings=[]
    for claim in content.claims:
        try:validate_assertion(claim.text,' '.join(claim.source_quotes))
        except ValueError as exc:findings.append(dict(claim_id=claim.id,text=claim.text,reason=str(exc)))
    additions=education.enrich(content,deck.language)
    education.append_to_deck(deck,additions)
    llm.validate_sources(deck,Transcript.model_validate(value['transcript']),additions)
    path=args.output/'lectureflow-v8.pptx';create_pptx(deck,path)
    report=render_and_check(path,deck,args.output/'preview')
    storage.write_json(args.output/'deck.json',deck.model_dump())
    storage.write_json(args.output/'educational-content.json',additions.model_dump())
    storage.write_json(args.output/'report.json',dict(source_job=args.job_id,render=report,
        design=inspect_design(deck),current_guard_findings=findings,scientific_acceptance=False,
        scope='Layout QA of saved historical content, no new ASR or semantic acceptance'))
    print(json.dumps(dict(pptx=str(path),pages=len(deck.slides),render=report['status'],
        scientific_acceptance=False,current_guard_findings=len(findings))))


if __name__=='__main__':main()

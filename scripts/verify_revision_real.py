"""Actual selective PPTX export on archived full-video output.

This checks export mechanics only. The historical deck has known content issues
and is explicitly NOT a new accepted scientific demonstration.
"""
import json
import sys
import time
import shutil
import hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pptx import Presentation
from app import storage
from app.config import ROOT
from app.models.schemas import Deck
from app.presentation_status import current_assertion_issues
from app.services.slide_revision import replace_slide
from app.services.slide_rendering import render_and_check
from app.services.layout_engine import improve_layout


def main():
    source=ROOT/'data/jobs/8e42c46b-95ff-4068-9dd8-93fd7c3d94dc/versions'
    choices=[]
    for path in source.glob('*/result.json'):
        value=json.loads(path.read_text(encoding='utf-8'))
        if value.get('deck') and (path.parent/'presentation.pptx').is_file():choices.append((path,value))
    path,value=max(choices,key=lambda pair:pair[0].parent.name)
    deck=Deck.model_validate(value['deck']);index=1
    output=ROOT/'data/quality/v10/real-slide-revision';output.mkdir(parents=True,exist_ok=True)
    original=path.parent/'presentation.pptx'
    before=hashlib.sha256(original.read_bytes()).hexdigest()
    # Render the real historical artifact separately, without modifying it.
    baseline=render_and_check(original,deck,output/'before')
    original_slide=Presentation(original).slides[index]._element.xml
    deck.slides[index]=improve_layout(deck.slides[index])
    started=time.perf_counter()
    mechanism=replace_slide(original,output/'revised.pptx',deck,index,
        'http://127.0.0.1:8000/workspace?job=8e42c46b-95ff-4068-9dd8-93fd7c3d94dc')
    rendered=render_and_check(output/'revised.pptx',deck,output/'after')
    report=dict(source=str(path),selected_index=index,mechanism=mechanism,render_report=rendered,
        revision_seconds=round(time.perf_counter()-started,3),selected_xml_changed=original_slide!=Presentation(output/'revised.pptx').slides[index]._element.xml,
        source_sha256_before=before,source_sha256_after=hashlib.sha256(original.read_bytes()).hexdigest(),
        model_calls=0,asr_calls=0,scientific_acceptance=False,current_content_issues=current_assertion_issues(value),
        limitation='Real archived video-generated PPTX, export mechanics only. Known historical content defects remain; this is not the requested new accepted demonstration.')
    assert report['source_sha256_before']==report['source_sha256_after']
    storage.write_json(output/'report.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in {'render_report','current_content_issues'}},ensure_ascii=True))


if __name__=='__main__':main()

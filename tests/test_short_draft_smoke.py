import hashlib
import io
import json

import fitz
import httpx
import pytest
from pptx import Presentation

from app.config import Settings
from app.services import video
from app.services.draft_presentation import MARKER_NAME
from scripts.smoke_video import inspect_draft


def test_short_duration_uses_existing_process_environment(monkeypatch,tmp_path):
    monkeypatch.delenv('MIN_DURATION_SECONDS',raising=False)
    assert Settings(_env_file=None).min_duration_seconds==300
    monkeypatch.setenv('MIN_DURATION_SECONDS','60')
    monkeypatch.setattr(video,'settings',Settings(_env_file=None))
    path=tmp_path/'lecture.mp4';path.write_bytes(b'fixture')
    probe={'format':{'duration':'120.04'},'streams':[{'codec_type':'video'},{'codec_type':'audio'}]}
    monkeypatch.setattr(video.shutil,'which',lambda _:r'C:\ffprobe.exe')
    monkeypatch.setattr(video,'run',lambda *a:json.dumps(probe))
    assert video.probe(path)==120.04
    probe['streams'].pop()
    with pytest.raises(ValueError):video.probe(path)


def test_draft_smoke_requires_real_matching_pptx_pdf_and_blocks_verified():
    presentation=Presentation()
    for _ in range(3):
        slide=presentation.slides.add_slide(presentation.slide_layouts[6])
        box=slide.shapes.add_textbox(0,0,1000000,1000000);box.name=MARKER_NAME;box.text='DRAFT'
    stream=io.BytesIO();presentation.save(stream)
    pdf=fitz.open()
    for _ in range(3):pdf.new_page().insert_text((40,40),'DRAFT')
    files={'pptx':stream.getvalue(),'pdf':pdf.tobytes()};pdf.close()
    record={'status':'draft_needs_review','verified':False,'deck':{'slides':[{}]*3},
        'render_report':{'status':'passed'},'files':{k:{'sha256':hashlib.sha256(v).hexdigest()} for k,v in files.items()}}
    result={'draft_presentation':record,'raw_transcript':{'segments':[{}]},
        'transcript':{'language':'ru','segments':[{}]},'notes':{'sections':[{}],'notes_quality':'needs_review'}}
    def respond(request):
        if '/download/' in request.url.path:return httpx.Response(409)
        return httpx.Response(200,content=files[request.url.path.rsplit('/',1)[-1]],headers={'x-lectureflow-verification':'draft-not-verified'})
    with httpx.Client(base_url='http://testserver',transport=httpx.MockTransport(respond)) as client:
        assert inspect_draft(client,'job',result)['verified'] is False
        files['pdf']=b'broken'
        with pytest.raises(AssertionError):inspect_draft(client,'job',result)

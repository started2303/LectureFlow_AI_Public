"""Unverified DRAFT presentation contracts (fixtures; not evidence of real inference)."""
import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from pptx import Presentation
import pytest

from app import storage
from app.models.schemas import Deck
from app.services import draft_presentation as draft
from test_api import client  # noqa: F401  (shared fixture)


def deck():
    return Deck(lecture_title='Матрицы',language='ru',keywords=['матрица'],slides=[dict(title=f'Тема {i}',
        summary='Определение матрицы',bullets=[f'Матрица — это таблица чисел {i}.'],source_timestamps=[i*10]) for i in range(3)])


def test_every_slide_is_visibly_marked_and_metadata_says_draft(tmp_path,monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings,'render_previews',False)
    result={'transcript':{'segments':[{'start':0,'end':1,'text':'x'}]},'notes':{'notes_quality':'needs_review'}}
    record=draft.build(tmp_path,deck(),SimpleNamespace(checks=['academic_editorial_quality']),'Notes need review',result,'http://127.0.0.1:8000/')
    assert record['status']=='draft_needs_review' and record['verified'] is False
    path=tmp_path/'draft'/draft.PPTX
    presentation=Presentation(path)
    for slide in presentation.slides:
        markers=[s for s in slide.shapes if s.name==draft.MARKER_NAME]
        badges=[s for s in slide.shapes if s.name==draft.BADGE_NAME]
        assert len(markers)==1 and markers[0].text_frame.text==draft.MARKER
        assert len(badges)==1 and badges[0].text_frame.text=='DRAFT'
        assert badges[0].left+badges[0].width<=presentation.slide_width
        assert badges[0].top+badges[0].height<=presentation.slide_height
        assert markers[0].left+markers[0].width<=presentation.slide_width
        assert markers[0].top+markers[0].height<=presentation.slide_height
    assert presentation.core_properties.title.startswith('DRAFT (not verified)')
    assert record['files']['pptx']['sha256']==hashlib.sha256(path.read_bytes()).hexdigest()
    # The verified export locations are never written by a draft.
    assert not (tmp_path/'presentation.pptx').exists() and not (tmp_path/'preview').exists()


def test_draft_render_failure_is_recorded_not_hidden(tmp_path,monkeypatch):
    def broken(*args):raise ValueError('renderer unavailable')
    monkeypatch.setattr(draft,'render',broken)
    record=draft.build(tmp_path,deck(),SimpleNamespace(checks=[]),'Notes need review',{'transcript':{}},'')
    assert record['status']=='draft_render_failed' and 'renderer unavailable' in record['error']


def test_libreoffice_renders_one_readable_draft_badge_per_page(tmp_path, monkeypatch):
    import fitz
    from PIL import Image
    from app.config import settings
    from app.services.slide_rendering import executable

    if not executable():
        pytest.skip('Local LibreOffice renderer unavailable')
    monkeypatch.setattr(settings, 'render_previews', True)
    presentation = deck()
    presentation.slides[0].layout = 'title'
    presentation.slides[0].bullets = []
    draft.render(tmp_path, presentation, '', 'Review pending')
    output = tmp_path / draft.DIRECTORY
    with fitz.open(output / draft.PDF) as pdf:
        assert len(pdf) == len(presentation.slides)
        for index, page in enumerate(pdf):
            width, height = page.rect.width, page.rect.height
            top = fitz.Rect(.85 * width, .035 * height, .97 * width, .11 * height)
            footer = fitz.Rect(0, .95 * height, width, height)
            assert page.get_text(clip=top).split() == ['DRAFT']
            assert 'DRAFT · NOT VERIFIED' in page.get_text(clip=footer)
            with Image.open(output / f'slide-{index}.png') as preview:
                w, h = preview.size
                crop = preview.crop((int(.855*w), int(.04*h), int(.965*w), int(.105*h))).convert('RGB')
                assert crop.getpixel((0, 0)) == (198, 40, 40)
                assert any(min(color) > 240 for _, color in crop.getcolors(crop.width * crop.height))


def test_draft_download_is_separate_from_blocked_verified_export(client,monkeypatch):  # noqa: F811
    from app.config import settings
    monkeypatch.setattr(settings,'render_previews',False)
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir(parents=True,exist_ok=True)
    storage.save(dict(id=job_id,status='needs_review',stage='quality'))
    value={'transcript':{'segments':[{'start':0,'end':1,'text':'Матрица — это таблица чисел.'}]},
           'notes':{'notes_quality':'needs_review'},'deck':None,'slides_stale':True,'quality':{'status':'needs_review'}}
    value['draft_presentation']=draft.build(folder,deck(),SimpleNamespace(checks=[]),'Notes need review',value,'')
    storage.write_json(folder/'result.json',value)
    response=client.get(f'/api/jobs/{job_id}/draft/pptx')
    assert response.status_code==200 and response.headers['x-lectureflow-verification']=='draft-not-verified'
    assert 'DRAFT-NOT-VERIFIED' in response.headers['content-disposition']
    # Rendering is disabled in this fixture, so no draft PDF exists.
    assert client.get(f'/api/jobs/{job_id}/draft/pdf').status_code==409
    for kind in ['pptx','pdf']:
        assert client.get(f'/api/jobs/{job_id}/download/{kind}').status_code==409
    # A modified file or transcript invalidates the draft.
    (folder/'draft'/draft.PPTX).write_bytes(b'tampered')
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==409
    value['draft_presentation']=draft.build(folder,deck(),SimpleNamespace(checks=[]),'Notes need review',value,'')
    value['transcript']['segments'][0]['text']='Изменённый текст.'
    storage.write_json(folder/'result.json',value)
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==409
    storage.save(dict(id=job_id,status='running',stage='notes'))
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==409


def test_saved_draft_opens_and_downloads_through_get_only(client, monkeypatch):
    from app.services import jobs
    source=Path(__file__).resolve().parents[1]/'data/quality/v163-pass11-resume-section6-20261117/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    if not (source/'draft/presentation-draft.pdf').is_file():
        pytest.skip('Saved full-lecture draft is unavailable')
    job_id=str(uuid4());folder=storage.folder(job_id);(folder/'draft').mkdir(parents=True)
    storage.save(dict(id=job_id,status='draft',stage='quality'))
    value=json.loads((source/'result.json').read_bytes())
    storage.write_json(folder/'result.json',value)
    for name in (draft.PPTX,draft.PDF,'slide-0.png'):
        shutil.copy2(source/'draft'/name,folder/'draft'/name)
    monkeypatch.setattr(jobs,'submit',lambda *_args,**_kwargs: (_ for _ in ()).throw(AssertionError('GET submitted inference')))
    assert client.get(f'/workspace?job={job_id}').status_code==200
    assert client.get(f'/api/jobs/{job_id}').json()['status']=='draft'
    assert client.get(f'/api/jobs/{job_id}/draft-preview/0.png').status_code==200
    for kind in ('pptx','pdf'):
        response=client.get(f'/api/jobs/{job_id}/draft/{kind}')
        assert response.status_code==200 and response.headers['x-lectureflow-verification']=='draft-not-verified'
        assert client.get(f'/api/jobs/{job_id}/download/{kind}').status_code==409
    (folder/'draft'/draft.PDF).write_bytes(b'%PDF-changed')
    exports=client.get(f'/api/jobs/{job_id}/result').json()['exports']
    assert exports['pptx'] and not exports['pdf']
    assert exports['pdf_issue']=='Draft PDF checksum differs from the saved export.'
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==200
    assert client.get(f'/api/jobs/{job_id}/draft-preview/0.png').status_code==404


def test_notes_writer_model_is_language_scoped(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings,'academic_writer_model','kazakh-writer')
    monkeypatch.setattr(settings,'ollama_model','general-model')
    monkeypatch.setattr(settings,'academic_writer_languages','kk')
    assert settings.notes_writer_model('kk')=='kazakh-writer' and settings.notes_writer_model('ru')=='general-model'
    monkeypatch.setattr(settings,'academic_writer_languages','kk,ru')
    assert settings.notes_writer_model('ru')=='kazakh-writer'
    monkeypatch.setattr(settings,'academic_writer_model','')
    assert settings.notes_writer_model('kk')=='general-model'

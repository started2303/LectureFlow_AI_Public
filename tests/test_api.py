import json
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app import storage
from app.config import settings
from app.main import app
from app.services import jobs


@pytest.fixture
def client(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(jobs, 'executor', ThreadPoolExecutor(max_workers=1))
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'render_previews', False)
    storage.initialize()
    monkeypatch.setattr('app.services.llm.health', lambda: {'available': True, 'model_ready': True})
    # Avoid shutting down the shared executor for every test lifespan.
    with TestClient(app) as client:
        yield client


def test_pages(client):
    for route in ['/', '/static/app.js', '/static/styles.css', '/api/health']:
        assert client.get(route).status_code == 200
    assert client.get('/api/health').json()['asr']['kazakh_supported']


def test_missing(client):
    assert client.get('/api/jobs/not-an-id').status_code == 404
    assert client.get(f'/api/jobs/{uuid4()}/download/pptx').status_code == 404


def test_pdf_download_requires_current_presentation_render_and_quality(client):
    import hashlib
    job_id=str(uuid4());folder=storage.folder(job_id);(folder/'preview').mkdir(parents=True)
    storage.save(dict(id=job_id,status='completed',stage='completed'))
    pptx=folder/'presentation.pptx';pdf=folder/'preview/presentation.pdf'
    pptx.write_bytes(b'fixture pptx');pdf.write_bytes(b'%PDF-fixture')
    value=dict(slides_stale=False,quality=dict(status='passed',manual_edits=True),
        render_report=dict(status='passed',pptx_sha256=hashlib.sha256(pptx.read_bytes()).hexdigest(),
            pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest()))
    storage.write_json(folder/'result.json',value)
    response=client.get(f'/api/jobs/{job_id}/download/pdf')
    assert response.status_code==200 and response.headers['content-type']=='application/pdf'
    original_pdf=pdf.read_bytes()
    pdf.write_bytes(b'%PDF-different')
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==200
    failure=client.get(f'/api/jobs/{job_id}/download/pdf')
    assert failure.status_code==409 and 'checksum differs' in failure.json()['detail']
    pdf.unlink()
    assert client.get(f'/api/jobs/{job_id}/download/pdf').json()['detail']=='PDF is missing.'
    pdf.write_bytes(original_pdf)
    legacy={**value, 'render_report':{'status':'passed'}}
    storage.write_json(folder/'result.json',legacy)
    availability=client.get(f'/api/jobs/{job_id}/result').json()['exports']
    assert availability['pdf_issue']=='PDF has no saved checksum.'
    assert not availability['pptx'] and not availability['pdf']
    storage.write_json(folder/'result.json',value)
    pptx.write_bytes(b'revised pptx')
    assert 'linked to the current presentation' in client.get(f'/api/jobs/{job_id}/download/pdf').json()['detail']
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409
    pptx.write_bytes(b'fixture pptx');value['quality']['status']='needs_review'
    storage.write_json(folder/'result.json',value)
    assert client.get(f'/api/jobs/{job_id}/download/pdf').status_code==409
    value['quality']['status']='passed';value['notes']={'notes_quality':'needs_review'}
    storage.write_json(folder/'result.json',value)
    for kind in ['pptx','pdf']:
        assert client.get(f'/api/jobs/{job_id}/download/{kind}').status_code==409


def test_processing_uses_existing_job_and_shared_live_workspace(client):
    job_id=str(uuid4());storage.save(dict(id=job_id,status='completed',stage='completed'))
    response=client.get('/processing',params={'job':job_id})
    assert response.status_code==200 and 'id="progress-panel"' in response.text
    assert 'id="transcript"' in response.text
    assert client.get('/processing').status_code==200
    assert client.get('/processing',params={'job':str(uuid4())}).status_code==404


def test_health_keeps_configured_model_separate_from_previous_inference(client):
    storage.write_json(settings.data_dir/'asr-diagnostics.json',dict(
        model='previous-specialized-model',last_device='cuda',cuda_inference_verified=True,
        model_ready=True,device_requested='cpu'))
    asr=client.get('/api/health').json()['asr']
    assert asr['model']==settings.asr_model
    assert asr['last_model']=='previous-specialized-model'
    assert asr['device_requested']==settings.asr_device
    assert asr['cuda_verification_scope']=='last_inference'
    assert asr['cuda_inference_verified'] is True


def test_health_without_diagnostics_does_not_claim_cuda_inference(client):
    asr=client.get('/api/health').json()['asr']
    assert asr['cuda_inference_verified'] is False
    assert asr['last_model'] is None


def test_invalid_upload(client):
    assert client.post('/api/jobs', files={'file': ('bad.exe', b'no', 'video/mp4')}).status_code == 422
    assert client.post('/api/jobs', files={'file': ('bad.mp4', b'', 'video/mp4')}).status_code == 400


def test_origin(client):
    response=client.post('/api/jobs', headers={'Origin':'https://example.com'}, files={'file':('bad.mp4',b'no')})
    assert response.status_code == 403


def test_upload_limit(client):
    assert client.post('/api/jobs',content=b'x',headers={'content-length':str(9999999999)}).status_code==413


def test_bad_speech_option(client):
    assert client.post('/api/jobs', files={'file':('bad.mp4',b'no')}, data={'speech_language':'invalid'}).status_code==422


def test_worker_exception(client, monkeypatch):
    job_id = str(uuid4())
    storage.folder(job_id).mkdir()
    storage.save({'id':job_id, 'status':'queued', 'stage':'queued', 'video_file':'input.mp4'})
    monkeypatch.setattr('app.services.video.probe', lambda path: (_ for _ in ()).throw(ValueError('test failure')))
    jobs.process(job_id)
    assert storage.get(job_id)['status'] == 'failed'
    assert client.get(f'/api/jobs/{job_id}').json()['error'] == 'test failure'


def test_restart_recovery(client):
    job_id=str(uuid4())
    storage.save({'id':job_id,'status':'running','stage':'transcription'})
    storage.initialize()
    assert storage.get(job_id)['status'] == 'interrupted'


def test_transcript_edit_preserves_original(client):
    from app.models.schemas import Transcript, Segment
    job_id=str(uuid4()); folder=storage.folder(job_id); folder.mkdir()
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Бастапқы мәтін')])
    storage.save({'id':job_id,'status':'failed','stage':'failed'})
    storage.write_json(folder/'original-transcript.json',transcript.model_dump())
    storage.write_json(folder/'result.json',{'transcript':transcript.model_dump(),'deck':None,'facts':[],'slides_stale':True})
    response=client.put(f'/api/jobs/{job_id}/transcript',json={'segments':[{'start':0,'end':2,'text':'Түзетілген мәтін'}]})
    assert response.status_code == 200
    assert json.loads((folder/'original-transcript.json').read_text(encoding='utf-8'))['segments'][0]['text']=='Бастапқы мәтін'
    assert 'Түзетілген' in client.get(f'/api/jobs/{job_id}/download/txt').text
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code == 409
    assert (folder/'manual-transcript.json').is_file()
    assert client.post(f'/api/jobs/{job_id}/regenerate?reclean=true').status_code==409


def test_reclean_uses_raw_source_and_invalidates_cached_analysis(client,monkeypatch):
    from app.models.schemas import Transcript,Segment
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Бастапқы мәтін')])
    clean=raw.model_copy(update={'segments':[Segment(start=0,end=2,text='Ескі түзету')]})
    storage.save(dict(id=job_id,status='needs_review'))
    storage.write_json(folder/'original-transcript.json',raw.model_dump())
    storage.write_json(folder/'result.json',dict(raw_transcript=raw.model_dump(),transcript=clean.model_dump(),edited=False,cleaning_complete=True,slides_stale=False))
    monkeypatch.setattr(jobs.executor,'submit',lambda *a,**k:None)
    assert client.post(f'/api/jobs/{job_id}/regenerate?reclean=true').status_code==202
    value=client.get(f'/api/jobs/{job_id}/result').json()
    assert not value['cleaning_complete'] and value['slides_stale']
    assert value['transcript']==value['raw_transcript']==raw.model_dump()


def test_slide_edit_and_download(client):
    import io
    from pptx import Presentation
    from app.models.schemas import Transcript, Segment, Deck
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=i*10,end=i*10+5,text=f'Тақырып {i}: ә ғ қ ң ө ұ ү і') for i in range(6)])
    deck=Deck(lecture_title='Талдау',language='kk',keywords=['деректер'],slides=[dict(title=f'Тақырып {i}',summary='Негізгі ой',bullets=[f'ә ғ қ ң ө ұ ү і {i}'],source_timestamps=[i*10]) for i in range(6)])
    storage.save({'id':job_id,'status':'completed','stage':'completed','video_file':'input.mp4'})
    storage.write_json(folder/'result.json',{'transcript':transcript.model_dump(),'deck':deck.model_dump(),'facts':[],'slides_stale':False})
    deck.slides[0].title='Қолмен түзетілген тақырып'
    response=client.put(f'/api/jobs/{job_id}/slides',json=deck.model_dump())
    assert response.status_code==200
    assert response.json()['render_report']['status']=='not_run'
    value=json.loads((folder/'result.json').read_text(encoding='utf-8'));value['quality']={'status':'passed','content_engine':'atomic-v1','language_report':{'status':'passed','requested':'kk'}};storage.write_json(folder/'result.json',value)
    download=client.get(f'/api/jobs/{job_id}/download/pptx')
    assert download.status_code==200
    assert download.headers['content-type']=='application/vnd.openxmlformats-officedocument.presentationml.presentation'
    exported=Presentation(io.BytesIO(download.content))
    assert len(exported.slides)==6
    assert 'Қолмен түзетілген тақырып' in '\n'.join(s.text for s in exported.slides[0].shapes if s.has_text_frame)


def test_in_progress_edit_rejected(client):
    job_id=str(uuid4())
    storage.save({'id':job_id,'status':'running','stage':'analysis'})
    response=client.put(f'/api/jobs/{job_id}/transcript',json={'segments':[{'start':0,'end':1,'text':'Түзету'}]})
    assert response.status_code==409


def test_second_instance_rejected(client):
    with pytest.raises(RuntimeError,match='already running'):
        with storage.single_instance():
            pytest.fail('A second server acquired the running data directory')

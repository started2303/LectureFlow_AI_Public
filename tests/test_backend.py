import json
from pathlib import Path
import pytest
from pptx import Presentation
from app.models.schemas import Segment, Transcript, Deck
from app.services.video import validate_name, probe
from app.services.export import stamp, export_transcript
from app.services.llm import chunks, request_json, Facts
from app.services.slides import create_pptx


@pytest.mark.parametrize('host', ['127.0.0.1', 'localhost'])
def test_upload_on_actual_loopback_port_preserves_unicode_name(tmp_path, monkeypatch, host):
    from fastapi.testclient import TestClient
    from app.main import app, jobs, settings, storage

    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'port', 8000)
    storage.initialize()
    submitted = []
    monkeypatch.setattr(jobs, 'submit', submitted.append)
    origin = f'http://{host}:8785'
    client = TestClient(app, base_url=origin)
    name = 'Қазақстан тарихы.ҰБТ.Қарахан мемлекеті.MP4'
    for wrong_origin in ('http://127.0.0.1:8000', 'http://example.com:8785', 'null'):
        response = client.post('/api/jobs', headers={'Origin': wrong_origin}, files={'file': (name, b'video', 'video/mp4')})
        assert response.status_code == 403
    assert not submitted
    assert not list((tmp_path / 'jobs').iterdir())
    response = client.post('/api/jobs', headers={'Origin': origin}, files={'file': (name, b'video', 'video/mp4')})
    assert response.status_code == 202
    job_id = response.json()['job_id']
    assert submitted == [job_id]
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['name'] == name and job['status'] == 'queued'
    assert (tmp_path / 'jobs' / job_id / 'input.mp4').read_bytes() == b'video'


def test_upload_returns_job_id_when_worker_cannot_start(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app, jobs, settings, storage

    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    storage.initialize()

    def refuse_work(*args, **kwargs):
        raise RuntimeError('worker unavailable')

    from app.services import job_control
    monkeypatch.setattr(job_control, 'submit', refuse_work)
    client = TestClient(app)
    response = client.post('/api/jobs', files={'file': ('lecture.mp4', b'video', 'video/mp4')})
    assert response.status_code == 202
    job_id = response.json()['job_id']
    job = client.get(f'/api/jobs/{job_id}').json()
    assert (job['status'], job['error_code'], job['retryable']) == ('failed', 'worker_unavailable', True)
    assert (tmp_path / 'jobs' / job_id / 'input.mp4').read_bytes() == b'video'


@pytest.fixture
def transcript():
    return Transcript(language='kk', device='test fixture', model='fixture', segments=[Segment(start=i*10, end=i*10+8, text=f'Тақырып {i}: ә ғ қ ң ө ұ ү і. Деректерді талдау әдістері.') for i in range(6)])


@pytest.fixture
def deck():
    return Deck(lecture_title='Деректерді талдау', language='kk', keywords=['деректер'], slides=[dict(title=f'Тақырып {i}', summary='Әдістерді қарастыру', bullets=[f'ә ғ қ ң ө ұ ү і: әдіс {i}'], source_timestamps=[i*10]) for i in range(6)])


def test_export(transcript, tmp_path):
    export_transcript(transcript, tmp_path)
    assert 'ә ғ қ ң ө ұ ү і' in (tmp_path/'transcript.txt').read_text(encoding='utf-8')
    assert '00:00:50,000 --> 00:00:58,000' in (tmp_path/'transcript.srt').read_text(encoding='utf-8')
    assert stamp(3599.9996) == '01:00:00,000'


def test_pptx(deck, tmp_path):
    output = tmp_path/'lecture.pptx'
    create_pptx(deck, output)
    presentation = Presentation(output)
    assert len(presentation.slides) == 6
    assert abs(presentation.slide_width/presentation.slide_height - 16/9) < .001
    for slide in presentation.slides:
        assert 'ә ғ қ ң ө ұ ү і' in '\n'.join(s.text for s in slide.shapes if s.has_text_frame)


def test_chunks_preserve_tail():
    segments = [Segment(start=i, end=i+1, text=f'{i} ' + 'x'*80) for i in range(100)]
    result = list(chunks(segments, limit=300))
    assert result[-1][-1] == segments[-1]
    assert {s.start for batch in result for s in batch} == set(range(100))


@pytest.mark.parametrize('name', ['file.exe', '../file.txt', 'file.mp3'])
def test_formats(name):
    with pytest.raises(ValueError):
        validate_name(name)


@pytest.mark.parametrize('duration,streams', [(0, ['video','audio']), (999999,['audio','video']), (10,['video']), (10,['audio']), ('nan',['audio','video'])])
def test_media_validation(tmp_path, monkeypatch, duration, streams):
    video = tmp_path/'input.mp4'
    video.write_bytes(b'fixture')
    monkeypatch.setattr('app.services.video.shutil.which',lambda *_:'ffprobe')
    monkeypatch.setattr('app.services.video.run', lambda *a: json.dumps({'format': {'duration': duration}, 'streams': [{'codec_type': s} for s in streams]}))
    with pytest.raises(ValueError):
        probe(video)


def test_empty_size(tmp_path):
    path = tmp_path/'input.mp4'
    path.touch()
    with pytest.raises(ValueError):
        probe(path)


@pytest.mark.parametrize('duration,accepted',[(299.99,False),(300,True),(1801,True),(3600,True),(3600.01,False)])
def test_video_duration_range(tmp_path,monkeypatch,duration,accepted):
    path=tmp_path/'lecture.mp4';path.write_bytes(b'fixture')
    monkeypatch.setattr('app.services.video.shutil.which',lambda *_:'ffprobe')
    monkeypatch.setattr('app.services.video.run',lambda *a:json.dumps({
        'format':{'duration':duration},'streams':[{'codec_type':'video'},{'codec_type':'audio'}]}))
    if accepted:assert probe(path)==duration
    else:
        with pytest.raises(ValueError):probe(path)


def test_bad_deck(deck):
    data = deck.model_dump()
    data['slides'][1]['title'] = data['slides'][0]['title']
    with pytest.raises(ValueError):
        Deck.model_validate(data)


def test_json_repair(monkeypatch, tmp_path):
    from app.config import settings
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    calls = []
    class Response:
        is_error=False
        def raise_for_status(self): pass
        def json(self):
            return {'message': {'content': 'invalid' if len(calls) == 1 else '{"facts":[{"text":"Дерек","quote":"Дерек","timestamp":0}]}'}}
    def post(*args, **kwargs):
        calls.append(kwargs)
        return Response()
    monkeypatch.setattr('httpx.Client.post', post)
    assert request_json(Facts, 'test',system='Write all educational text in Russian.').facts[0].text == 'Дерек'
    assert len(calls) == 2
    assert len(calls[1]['json']['messages'])==2
    assert calls[1]['json']['messages'][1]['content'].startswith('test\n')
    assert calls[1]['json']['messages'][0]['content']==calls[0]['json']['messages'][0]['content']=='Write all educational text in Russian.'
    assert 'Preserve the requested output language.' in calls[1]['json']['messages'][1]['content']
    assert calls[1]['json']['messages'][1]['content'].isascii()
    assert not any(m['role']=='assistant' for m in calls[1]['json']['messages'])


def test_kk_supported():
    from faster_whisper.tokenizer import _LANGUAGE_CODES
    assert 'kk' in _LANGUAGE_CODES


def test_unclear_transcript_blocks_presentation(transcript):
    from app.services.cleaning import transcript_gate
    from app.models.content import QualityError
    for segment in transcript.segments:segment.text='[анықталмады]';segment.needs_review=True
    with pytest.raises(QualityError):transcript_gate(transcript)


def test_unsupported_number_rejected(transcript, deck):
    from app.services.llm import validate_sources
    deck.slides[0].bullets=['There are 987654 examples']
    with pytest.raises(ValueError):
        validate_sources(deck,transcript)


def test_formula_cannot_be_invented():
    from app.services.content import evidence_guard
    with pytest.raises(ValueError,match='equation'):evidence_guard('A=B','Матрицалар туралы дәріс')


def test_remote_ollama_forbidden():
    from app.config import Settings
    with pytest.raises(ValueError):
        Settings(ollama_url='https://external.example/api',_env_file=None)


def test_middle_of_lecture_must_be_covered(deck):
    from app.services.llm import validate_coverage
    sections=[(0,20),(20,40),(40,60)]
    validate_coverage(deck,sections)
    for slide in deck.slides:slide.source_timestamps=[0]
    with pytest.raises(ValueError,match='coverage is incomplete'):
        validate_coverage(deck,sections)

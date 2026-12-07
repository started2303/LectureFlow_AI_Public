"""Bridge tests use isolated storage and no inference. Not proof of real ASR."""
import json
import io
from functools import lru_cache
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app import storage
from app.config import settings
from app.main import app
from app.extension_identity import EXTENSION_ID
from app.services import jobs

HEADERS = {'Origin': 'chrome-extension://' + EXTENSION_ID, 'X-LectureFlow-Extension': '1'}
URL = 'https://stepik.org/lesson/816014/step/3'


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    storage.initialize()
    monkeypatch.setattr(jobs, 'submit', lambda *a, **kw: None)
    # No lifespan: no watchdog, cleanup or interrupted-job resumption.
    c = TestClient(app, raise_server_exceptions=False)
    yield c
    c.close()


@lru_cache
def media_bytes():
    import av
    import numpy as np
    output=io.BytesIO()
    with av.open(output,'w',format='webm') as container:
        stream=container.add_stream('libopus',rate=48000);stream.layout='mono'
        frame=av.AudioFrame.from_ndarray(np.ones((1,48000),dtype=np.int16)*1000,format='s16',layout='mono')
        frame.sample_rate=48000
        for packet in stream.encode(frame):container.mux(packet)
        for packet in stream.encode():container.mux(packet)
    return output.getvalue()


def post(client, url=URL, key=None, **kw):
    return client.post('/api/extension/jobs', headers=HEADERS,
        data={'source_lesson': url, 'request_key': key or str(uuid4()), 'media_kind': 'tab_audio'},
        files={'file': ('lesson.webm', media_bytes(), 'audio/webm')}, **kw)


def test_origin_boundary(client):
    assert client.get('/api/extension/ready').status_code == 403
    assert client.get('/api/extension/ready', headers={**HEADERS, 'Origin':'https://stepik.org'}).status_code == 403
    assert client.get('/api/extension/ready', headers=HEADERS).json()['api'] == 'lectureflow-extension-v1'
    assert client.options('/api/extension/jobs', headers=HEADERS).headers['access-control-allow-origin'] == HEADERS['Origin']
    assert client.post('/api/jobs', headers=HEADERS).status_code == 403


def test_idempotency_and_binding_before_submit(client, monkeypatch):
    seen = []
    monkeypatch.setattr(jobs, 'submit', lambda job_id: seen.append(storage.get(job_id)))
    first = post(client)
    assert first.status_code == 202, first.text
    again = post(client)
    assert again.json() == first.json()
    assert len(seen) == 1
    assert seen[0]['source_lesson'] == URL
    assert seen[0]['verification_mode'] == 'automatic'
    assert seen[0]['draft_on_gate_block'] is True
    assert seen[0]['media_kind'] == 'tab_audio'


@pytest.mark.parametrize('url', ['file:///secret', URL+'?token=secret', URL+'/../x', 'https://user:password@example.com/lesson/1'])
def test_reject_external_sources(client, url):
    assert post(client, url).status_code == 422
    assert client.get('/api/extension/jobs', headers=HEADERS).json() == []


def test_readonly_results_do_not_claim_verified(client):
    job_id = post(client).json()['job_id']
    storage.update(job_id, status='completed', error='SECRET traceback')
    storage.write_json(storage.folder(job_id)/'result.json', {'transcript': {'segments': []}, 'quality': {'status':'passed'}})
    response = client.get('/api/extension/jobs/'+job_id, headers=HEADERS)
    assert response.json()['verification'] == 'DRAFT · NOT VERIFIED'
    assert 'SECRET' not in response.text
    assert client.get(f'/api/extension/jobs/{job_id}/file/pptx', headers=HEADERS).status_code == 409
    assert client.get('/api/extension/jobs/not-a-uuid', headers=HEADERS).status_code == 404


def test_request_key_cannot_change_lesson(client):
    key = str(uuid4())
    assert post(client, key=key).status_code == 202
    assert post(client, URL.replace('/3','/4'), key=key).status_code == 409


def test_tab_audio_remux_and_validation(tmp_path, monkeypatch):
    import av
    import numpy as np
    from app.services.video import finalize_tab_audio, probe
    monkeypatch.setattr(settings, 'min_duration_seconds', 1)
    source = tmp_path/'input.webm'
    with av.open(str(source), 'w', format='webm') as container:
        stream = container.add_stream('libopus', rate=48000)
        stream.layout = 'mono'
        for i in range(100):
            samples = (np.sin(np.arange(960)*2*np.pi*440/48000)*1000).astype(np.int16).reshape(1,-1)
            frame = av.AudioFrame.from_ndarray(samples, format='s16', layout='mono')
            frame.sample_rate = 48000; frame.pts = i*960
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(): container.mux(packet)
    original = source.read_bytes()
    result = finalize_tab_audio(source)
    assert 1 <= probe(result, allow_audio_only=True) <= 3
    with pytest.raises(ValueError): probe(result)
    assert source.read_bytes() == original

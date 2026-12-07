import json
from uuid import uuid4
import pytest
from fastapi import HTTPException
from app.extension_sources import ResourceRequest,validate_resource,page_url
from tests.test_extension import client,HEADERS


def test_unknown_educational_domain_is_not_a_fixed_allowlist():
    assert page_url('https://new-university.example/course/lecture?id=12')


@pytest.mark.parametrize('resource',['file:///etc/passwd','http://127.0.0.1/private.webm','https://other.example/video.webm','https://school.example/video.webm?signature=secret'])
def test_resource_cannot_escape_origin(resource):
    with pytest.raises(HTTPException):
        validate_resource(ResourceRequest(page='https://school.example/lesson',resource=resource,basis='explicit-download'))


def test_resource_rejects_private_dns(monkeypatch):
    monkeypatch.setattr('socket.getaddrinfo',lambda *a,**kw:[(2,1,6,'',('192.168.0.1',443))])
    with pytest.raises(HTTPException):
        validate_resource(ResourceRequest(page='https://school.example/lesson',resource='https://school.example/movie.webm',basis='explicit-download'))


def test_captions_preserve_source_and_skip_asr(client,monkeypatch):
    from app.services import jobs
    from app import storage
    calls=[];monkeypatch.setattr(jobs,'submit',lambda *a:calls.append(a))
    text='Hydrogen is the lightest chemical element. Its atoms have one proton and one electron. Hydrogen reacts with oxygen to form water.'
    body=dict(source_lesson='https://example.edu/lesson',source_id='video-0',request_key=str(uuid4()),language='en',
              original='WEBVTT\n\n00:00.000 --> 00:10.000\n'+text,segments=[dict(start=0,end=10,text=text)],
              attribution=dict(title='Hydrogen',creator='Author',license='CC BY 4.0'))
    r=client.post('/api/extension/transcripts',headers=HEADERS,json=body);assert r.status_code==202,r.text
    job_id=r.json()['job_id'];assert calls==[(job_id,True)]
    assert storage.get(job_id)['asr_model']=='not-used'
    assert (storage.folder(job_id)/'original-captions.txt').read_text(encoding='utf8')==body['original']
    body['request_key']=str(uuid4());assert client.post('/api/extension/transcripts',headers=HEADERS,json=body).json()['job_id']==job_id
    assert len(calls)==1


def test_invalid_media_never_submits(client,monkeypatch):
    from app.services import jobs
    monkeypatch.setattr(jobs,'submit',lambda *a:pytest.fail('Invalid media submitted'))
    r=client.post('/api/extension/jobs',headers=HEADERS,data=dict(source_lesson='https://example.edu/lesson',request_key=str(uuid4()),media_kind='download'),files={'file':('fake.mp4',b'<html>not video</html>','video/mp4')})
    assert r.status_code==422


def test_retry_only_accepts_retryable_extension_jobs(monkeypatch):
    import app.main
    from app.extension_api import retry_extension_job

    job = {'status': 'failed', 'retryable': True}
    calls = []
    monkeypatch.setattr(app.main, 'require_job', lambda _: job)
    monkeypatch.setattr(app.main, 'retry_job', lambda *args, **kwargs: calls.append((args, kwargs)))
    with pytest.raises(HTTPException) as error:
        retry_extension_job('id')
    assert error.value.status_code == 409
    job['extension_request_key'] = str(uuid4())
    retry_extension_job('id')
    assert calls == [(('id',), {'draft_on_gate_block': True, 'verification_mode': 'automatic'})]
    job['status'] = 'queued'
    with pytest.raises(HTTPException):
        retry_extension_job('id')
    assert len(calls) == 1

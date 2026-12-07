"""Human ASR decisions stay separate from immutable audio evidence."""
import hashlib
import json
import wave
from uuid import uuid4

from app import storage
from app.models.schemas import Segment, Transcript
from test_api import client


def saved_job():
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir(parents=True)
    original=Transcript(language='kk',device='fixture',model='fixture',segments=[
        Segment(start=1,end=3,text='satuk bogra',words=[
            {'word':' satuk','probability':.60},{'word':' bogra','probability':.96}])])
    storage.save(dict(id=job_id,status='needs_review',stage='quality'))
    storage.write_json(folder/'original-transcript.json',original.model_dump())
    storage.write_json(folder/'result.json',dict(raw_transcript=original.model_dump(),
        transcript=original.model_dump(),quality={'status':'needs_review'},slides_stale=False))
    with wave.open(str(folder/'audio.wav'),'wb') as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000)
        audio.writeframes(b'\0\0'*16000*5)
    return job_id,folder


def test_review_audio_decision_and_stale_guard(client):
    job,folder=saved_job();before=(folder/'original-transcript.json').read_bytes()
    review=client.get(f'/api/jobs/{job}/asr-review').json()
    item=review['segments'][0]
    assert item['source_id']==0 and item['start']==1 and item['end']==3
    assert item['uncertain_words']==['satuk'] and item['alternatives']==[]
    response=client.get(f'/api/jobs/{job}/audio-review/0')
    assert response.status_code==200 and response.content[:4]==b'RIFF'
    payload=dict(decision='unclear',original_sha256=review['original_sha256'],
                 current_sha256=item['current_sha256'])
    assert client.post(f'/api/jobs/{job}/asr-review/0',json=payload).status_code==200
    result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
    assert result['transcript']['segments'][0]['needs_review']
    assert result['slides_stale'] and result['notes_stale']
    assert result['quality']['status']=='needs_review'
    assert (folder/'original-transcript.json').read_bytes()==before
    assert client.post(f'/api/jobs/{job}/asr-review/0',json=payload).status_code==409
    review=client.get(f'/api/jobs/{job}/asr-review').json()
    payload.update(decision='correct',text='verified by listener',
                   current_sha256=review['segments'][0]['current_sha256'])
    assert client.post(f'/api/jobs/{job}/asr-review/0',json=payload).status_code==200
    result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
    assert result['transcript']['segments'][0]['text']=='verified by listener'
    assert result['raw_transcript']['segments'][0]['text']=='satuk bogra'
    assert (folder/'original-transcript.json').read_bytes()==before
    decision=json.loads((folder/'asr-review-decisions.json').read_text(encoding='utf-8'))['0']
    assert decision['provenance']=='explicit_user_audio_review'


def test_review_rejects_stale_original_and_empty_correction(client):
    job,folder=saved_job();review=client.get(f'/api/jobs/{job}/asr-review').json()
    payload=dict(decision='correct',text='',original_sha256=review['original_sha256'],
                 current_sha256=review['segments'][0]['current_sha256'])
    assert client.post(f'/api/jobs/{job}/asr-review/0',json=payload).status_code==422
    payload['text']='candidate';payload['original_sha256']='0'*64
    assert client.post(f'/api/jobs/{job}/asr-review/0',json=payload).status_code==409
    assert not (folder/'asr-review-decisions.json').exists()

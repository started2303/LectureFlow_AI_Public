"""Бұрынғы файл сақталады, жаңа тексеру мәртебесі ойдан берілмейді."""
from uuid import uuid4
from app import storage
from test_api import client


def test_legacy_passed_flag_cannot_bypass_the_new_language_gate(client):
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    storage.save(dict(id=job_id,status='completed',stage='completed'))
    storage.write_json(folder/'result.json',dict(slides_stale=False,deck={'language':'ru'},quality={'status':'passed'}))
    target=folder/'presentation.pptx';target.write_bytes(b'Existing file fixture, not a real model result')
    before=target.read_bytes()
    response=client.get(f'/api/jobs/{job_id}/download/pptx')
    assert response.status_code==409
    assert target.read_bytes()==before

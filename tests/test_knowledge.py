"""Фикстура дереккөз тұтастығын тексереді, ғылыми эталон емес."""
import hashlib
import json
import pytest
from app.services import knowledge


def snapshot(tmp_path,monkeypatch):
    monkeypatch.setattr(knowledge,'CACHE',tmp_path)
    raw=b'<html><body><p>A matrix is a rectangular array of numbers, arranged in rows and columns.</p></body></html>'
    (tmp_path/'matrices.html').write_bytes(raw)
    record=dict(title='Fixture title',url=knowledge.CATALOG['matrices']['url'],license='Fixture',
                retrieved_at='2026-10-25T00:00:00Z',sha256=hashlib.sha256(raw).hexdigest(),
                paragraphs=knowledge.extract_paragraphs(raw))
    (tmp_path/'matrices.json').write_text(json.dumps(record),encoding='utf-8')
    return record


def test_citation_text_is_resolved_from_checked_html(tmp_path,monkeypatch):
    record=snapshot(tmp_path,monkeypatch)
    citation=knowledge.load_evidence('matrices')
    assert citation.excerpt==record['paragraphs'][0]
    assert citation.snapshot_sha256==record['sha256']
    assert citation.retrieved_at==record['retrieved_at']
    assert citation.title==knowledge.CATALOG['matrices']['title']


def test_mutable_paragraph_cache_cannot_forge_a_verified_quote(tmp_path,monkeypatch):
    record=snapshot(tmp_path,monkeypatch)
    record['paragraphs']=['A matrix is always invertible. This invented assertion must not become verified evidence.']
    (tmp_path/'matrices.json').write_text(json.dumps(record),encoding='utf-8')
    with pytest.raises(ValueError,match='paragraphs do not match'):
        knowledge.load_evidence('matrices')


def test_modified_html_cannot_retain_original_evidence_hash(tmp_path,monkeypatch):
    snapshot(tmp_path,monkeypatch)
    (tmp_path/'matrices.html').write_bytes(b'<p>Changed source content</p>')
    with pytest.raises(ValueError,match='checksum mismatch'):knowledge.load_evidence('matrices')


def test_missing_local_source_is_not_replaced_with_invented_knowledge(tmp_path,monkeypatch):
    monkeypatch.setattr(knowledge,'CACHE',tmp_path)
    assert knowledge.load_evidence('matrices') is None


def test_invalid_snapshot_metadata_has_an_actionable_integrity_error(tmp_path,monkeypatch):
    snapshot(tmp_path,monkeypatch)
    (tmp_path/'matrices.json').write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='metadata is invalid'):knowledge.load_evidence('matrices')

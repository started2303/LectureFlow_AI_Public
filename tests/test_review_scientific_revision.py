"""Offline runner guards for the saved V16.3 targeted scientific revision."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from scripts import review_scientific_revision as runner


@pytest.fixture
def saved():
    if not runner.DEFAULT_REVISION.is_dir():
        pytest.skip('Saved scientific revision is unavailable')
    return runner.DEFAULT_REVISION, runner.DEFAULT_CONFIRMATION


def test_dry_run_validates_provenance_and_does_not_call_inference(saved, monkeypatch):
    revision, confirmation = saved
    monkeypatch.setattr(runner.llm, 'review_claims', lambda *a, **k: pytest.fail('Inference in dry-run'))
    monkeypatch.setattr(runner.slide_critic, 'review_scientific', lambda *a, **k: pytest.fail('Inference in dry-run'))
    output = runner.ROOT / 'data/quality/test-scientific-review-dry-run-nonexistent'
    assert not output.exists()
    plan, data = runner.preflight(revision, confirmation, output)
    assert plan['source_batches'] == [4]
    assert plan['critic_batches'] == [5]
    assert plan['first_attempt_calls'] == 2
    assert plan['maximum_validation_attempts'] == 5
    assert plan['models']['qwen3:8b']
    assert len(data['original_registry']) == 59
    assert all(item['status'] == 'needs_review' for item in data['candidates'])
    assert not output.exists()


def test_missing_or_forged_visual_confirmation_blocks(saved, tmp_path):
    revision, confirmation = saved
    output = tmp_path / 'new'
    with pytest.raises(ValueError, match='Visual reading'):
        runner.preflight(revision, tmp_path / 'missing.json', output, quality_root=Path(tmp_path.anchor))
    forged = json.loads(confirmation.read_text(encoding='utf-8'))
    forged['transcriptions']['58-original-board'] = "11) (AB)' = B' A'"
    path = tmp_path / 'forged.json'
    path.write_text(json.dumps(forged), encoding='utf-8')
    with pytest.raises(ValueError, match='Visual reading'):
        runner.preflight(revision, path, output, quality_root=Path(tmp_path.anchor))
    assert not output.exists()


def test_changed_source_or_frame_refuses_review(saved, tmp_path):
    revision, confirmation = saved
    copy = tmp_path / 'revision'
    shutil.copytree(revision, copy)
    output = tmp_path / 'new'
    image = copy / 'frames/frame-0024.jpg'
    image.write_bytes(b'fake frame')
    with pytest.raises(ValueError, match='Visual evidence hash mismatch'):
        runner.preflight(copy, confirmation, output, quality_root=Path(tmp_path.anchor))
    assert not output.exists()


def test_payload_tamper_refused_even_with_recomputed_revision_hash(saved, tmp_path):
    revision, confirmation = saved
    copy = tmp_path / 'revision'
    shutil.copytree(revision, copy)
    payload = json.loads((copy / 'revision.json').read_text(encoding='utf-8'))
    payload['review_requests']['source_review'][0]['claim'] = 'Unsupported extra fact'
    (copy / 'revision.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    manifest = json.loads((copy / 'manifest.json').read_text(encoding='utf-8'))
    manifest['revision_sha256'] = hashlib.sha256((copy / 'revision.json').read_bytes()).hexdigest()
    (copy / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    visual = json.loads(confirmation.read_text(encoding='utf-8'))
    visual['revision_sha256'] = manifest['revision_sha256']
    acknowledgement = tmp_path / 'visual.json'
    acknowledgement.write_text(json.dumps(visual), encoding='utf-8')
    with pytest.raises(ValueError, match='Source review payload'):
        runner.preflight(copy, acknowledgement, tmp_path / 'new', quality_root=Path(tmp_path.anchor))


def test_execute_preserves_needs_review_and_writes_mocked_gate_audits(saved, tmp_path, monkeypatch):
    revision, confirmation = saved
    plan, data = runner.preflight(revision, confirmation, tmp_path / 'result', quality_root=Path(tmp_path.anchor))
    import httpx
    from app.models.content import Review, Finding

    class Client:
        def __init__(self, **kwargs):
            assert kwargs['trust_env'] is False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, url):
            return httpx.Response(200, json={'models': [dict(name=name, digest=digest)
                for name, digest in plan['models'].items()]}, request=httpx.Request('GET', url))

    @contextmanager
    def fake_session():
        token = runner.llm.MODEL_SESSION.set(dict(requests=2, review_cache_hits=0, generated_cache_hits=0))
        try:
            yield
        finally:
            runner.llm.MODEL_SESSION.reset(token)

    monkeypatch.setattr(httpx, 'Client', Client)
    monkeypatch.setattr(runner.llm, 'model_session', fake_session)
    monkeypatch.setattr(runner.llm, 'review_claims', lambda items, purpose, **kwargs:
        Review(issues=[Finding(item_id=0, verdict='unclear', reason='Visual wording remains ambiguous')]))
    monkeypatch.setattr(runner.slide_critic, 'review_scientific', lambda items, model:
        [dict(item_id=item['item_id'], verdict='unclear', reason='Needs scientific review') for item in items])
    outcome = runner.execute(plan, data)
    assert outcome['status'] == 'needs_review' and not outcome['application_allowed']
    assert not outcome['verified_export_allowed']
    assert outcome['source_review'] == 'issues' and outcome['scientific_review'] == 'issues'
    assert (tmp_path / 'result/preflight.json').is_file()
    assert (tmp_path / 'result/provenance.json').is_file()
    assert (tmp_path / 'result/source-review.json').is_file()
    assert (tmp_path / 'result/scientific-review.json').is_file()
    assert (tmp_path / 'result/outcome.json').is_file()
    assert not (revision / 'source-review.json').exists()


def test_review_failure_saves_diagnostic_without_promotion(saved, tmp_path, monkeypatch):
    revision, confirmation = saved
    plan, data = runner.preflight(revision, confirmation, tmp_path / 'failed', quality_root=Path(tmp_path.anchor))
    import httpx

    class Client:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, url):
            return httpx.Response(200, json={'models': [dict(name=name, digest=digest)
                for name, digest in plan['models'].items()]}, request=httpx.Request('GET', url))

    def refuse(*_args, **_kwargs):
        raise ValueError('Reviewer rejected an incomplete decision')

    monkeypatch.setattr(httpx, 'Client', Client)
    monkeypatch.setattr(runner.llm, 'review_claims', refuse)
    monkeypatch.setattr(runner.slide_critic, 'review_scientific',
        lambda *_: pytest.fail('Scientific critic must not run after source transport failure'))
    with pytest.raises(ValueError, match='incomplete decision'):
        runner.execute(plan, data)
    outcome = json.loads((tmp_path / 'failed/outcome.json').read_text(encoding='utf-8'))
    assert outcome['status'] == 'needs_review'
    assert not outcome['application_allowed'] and not outcome['verified_export_allowed']
    assert outcome['source_review'] == 'pending' and outcome['scientific_review'] == 'pending'
    assert 'incomplete decision' in outcome['diagnostic']
    assert (tmp_path / 'failed/provenance.json').is_file()


def test_existing_output_or_unverified_model_blocks_before_inference(saved, tmp_path, monkeypatch):
    revision, confirmation = saved
    with pytest.raises(ValueError, match='new separate'):
        runner.preflight(revision, confirmation, revision, quality_root=Path(tmp_path.anchor))
    monkeypatch.setattr(runner, 'offline_tags', lambda *_: [])
    with pytest.raises(ValueError, match='model digest'):
        runner.preflight(revision, confirmation, tmp_path / 'new', quality_root=Path(tmp_path.anchor))

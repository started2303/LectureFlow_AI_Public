import json
import shutil
import sys
from datetime import datetime, timezone

import pytest

from scripts import prepare_deadline_notes as deadline


@pytest.fixture
def review_copy(tmp_path, monkeypatch):
    output = tmp_path/'review-package'
    (output/'review-9').mkdir(parents=True)
    shutil.copy2(deadline.OUT/'proposal.json', output/'proposal.json')
    original = deadline.OUT/'review-9'
    for name in ('result.json',):
        shutil.copy2(original/name, output/'review-9'/name)
    audit_before = {p.name: p.read_bytes() for p in (original/'llm-audit').glob('*.json')}
    monkeypatch.setattr(deadline, 'OUT', output)
    return output, audit_before, original


def decision(output, choice='accept'):
    proposal = deadline.read(output/'proposal.json')
    return dict(reviewer='University mathematics reviewer',
                reviewed_at=datetime.now(timezone.utc).isoformat(), choice=choice,
                justification='For compatible dimensions, columns of A equal rows of B; here 2 equals 2.',
                source_ids=proposal['paragraphs'][8]['source_ids'],
                proposal_sha256=deadline.file_sha256(output/'proposal.json'),
                review_result_sha256=deadline.file_sha256(output/'review-9/result.json'))


def run_impact(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['prepare_deadline_notes', '--coverage-impact', '9'])
    deadline.main()


def test_explicit_accept_enables_offline_impact_without_changing_model_audit(review_copy, monkeypatch, capsys):
    output, audit_before, original = review_copy
    record = output/'review-input.json'
    record.write_text(json.dumps(decision(output)), encoding='utf8')
    snapshot = deadline.build()
    stored = deadline.record_human_decision(record, 9, snapshot[4], snapshot[3])
    assert deadline.read(stored)['model_verdict'][0]['verdict'] == 'incorrect'
    assert deadline.read(stored)['notes_quality'] == 'needs_review'
    run_impact(monkeypatch)
    assert 'Changed passage inputs' in capsys.readouterr().out
    assert audit_before == {p.name: p.read_bytes() for p in (original/'llm-audit').glob('*.json')}


@pytest.mark.parametrize('alter', ['reject', 'missing_reason', 'stale_proposal', 'stale_result', 'changed_source'])
def test_invalid_or_rejected_decisions_cannot_enable_impact(review_copy, monkeypatch, alter):
    output, _, _ = review_copy
    value = decision(output, 'reject' if alter == 'reject' else 'accept')
    if alter == 'missing_reason': value['justification'] = ''
    if alter == 'stale_proposal': value['proposal_sha256'] = '0'*64
    if alter == 'stale_result': value['review_result_sha256'] = '0'*64
    if alter == 'changed_source': value['source_ids'] = [64, 66]
    record = output/'review-input.json'
    record.write_text(json.dumps(value), encoding='utf8')
    if alter not in {'reject'}:
        snapshot = deadline.build()
        with pytest.raises(ValueError):deadline.record_human_decision(record, 9, snapshot[4], snapshot[3])
    else:
        snapshot = deadline.build()
        deadline.record_human_decision(record, 9, snapshot[4], snapshot[3])
    with pytest.raises(ValueError, match='explicit matching human decision'):
        run_impact(monkeypatch)


def test_existing_model_rejection_still_blocks_without_human_record(review_copy, monkeypatch):
    with pytest.raises(ValueError, match='explicit matching human decision'):
        run_impact(monkeypatch)


@pytest.mark.parametrize('changed', ['proposal_text', 'proposal_sources', 'review_result'])
def test_recorded_accept_cannot_follow_changed_evidence(review_copy, monkeypatch, changed):
    output, _, _ = review_copy
    record = output/'review-input.json'
    record.write_text(json.dumps(decision(output)), encoding='utf8')
    snapshot = deadline.build()
    deadline.record_human_decision(record, 9, snapshot[4], snapshot[3])
    target = output/('review-9/result.json' if changed == 'review_result' else 'proposal.json')
    value = deadline.read(target)
    if changed == 'review_result':
        value['scientific'][0]['reason'] = 'Changed model explanation'
    elif changed == 'proposal_text':
        value['paragraphs'][8]['text'] = 'Changed educational statement'
    else:
        value['paragraphs'][8]['source_ids'] = [64, 66]
    target.write_text(json.dumps(value), encoding='utf8')
    with pytest.raises(ValueError):
        run_impact(monkeypatch)

"""Keep Qwen scientific mistakes visible without turning them into approval."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from app.services import slide_critic
from scripts.review_scientific_revision import reconcile_scientific_findings


ROOT = Path(__file__).resolve().parents[1]
REVISION = ROOT / 'data/quality/v163-scientific-revision-20261108-v2/revision.json'
REVIEW = ROOT / 'data/quality/v163-scientific-review-20261109-v1'


@pytest.fixture
def saved():
    if not REVISION.is_file() or not (REVIEW / 'scientific-review.json').is_file():
        pytest.skip('Local saved scientific review is unavailable')
    return (json.loads(REVISION.read_text(encoding='utf-8')),
        json.loads((REVIEW / 'scientific-review.json').read_text(encoding='utf-8')))


def multiply(left, right):
    assert len(left[0]) == len(right)
    return [[sum(a * b for a, b in zip(row, column))
        for column in zip(*right)] for row in left]


def transpose(matrix):
    return [list(column) for column in zip(*matrix)]


def test_matrix_associativity_with_compatible_rectangular_dimensions():
    a = [[1, 2, 0], [0, 1, 3]]       # 2x3
    b = [[2, 1], [1, 0], [0, 2]]       # 3x2
    c = [[1, 4], [2, 3]]               # 2x2
    assert multiply(multiply(a, b), c) == multiply(a, multiply(b, c))


def test_matrix_multiplication_is_not_commutative_in_general():
    a = [[1, 2], [0, 1]]
    b = [[1, 0], [3, 1]]
    assert multiply(a, b) != multiply(b, a)


def test_transpose_of_product_reverses_order_not_associativity():
    a = [[1, 2], [0, 1]]
    b = [[1, 0], [3, 1]]
    assert transpose(multiply(a, b)) == multiply(transpose(b), transpose(a))
    assert transpose(multiply(a, b)) != multiply(transpose(a), transpose(b))


def test_saved_item_ids_provenance_and_conflict_remain_pending(saved):
    revision, findings = saved
    report = reconcile_scientific_findings(revision, findings)
    assert report['expected_item_ids'] == [0, 1, 2, 3, 5]
    assert report['conflicts'] == [1]
    assert report['status'] == 'needs_review'
    assert not report['application_allowed'] and not report['verified_export_allowed']
    rows = {row['item_id']: row for row in report['findings']}
    assert [rows[i]['candidate_id'] for i in [0, 1, 2, 3]] == [
        '27-scalar', '27-associative', '28-scoped', '57-explicit']
    assert [rows[i]['original_claim_id'] for i in [0, 1, 2, 3, 5]] == [27, 27, 28, 57, 24]
    assert rows[1]['source_ids'] == [85] and rows[1]['source_timestamps'] == [418.38]
    assert rows[1]['original_verdict'] == 'incorrect'
    assert 'not associative' in rows[1]['original_reason']
    assert rows[1]['conflict']['mathematical_law'] == '(AB)C = A(BC) for compatible dimensions'
    assert rows[5]['original_verdict'] == 'non_academic'
    assert rows[5]['source_ids'] == [42]
    assert 'unresolved numerical continuation' in rows[5]['coverage_caution']
    assert all(row['status'] == 'needs_review' and not row['application_allowed'] for row in rows.values())
    assert 4 not in rows  # independent correction never entered the Qwen payload


def test_saved_source_review_selected_visual_identity_five(saved):
    _, _findings = saved
    source = json.loads((REVIEW / 'source-review.json').read_text(encoding='utf-8'))
    assert source['issues'] == []
    lines = (REVIEW / 'review-evidence.jsonl').read_text(encoding='utf-8').splitlines()
    evidence = json.loads(lines[0])
    decision = next(row for row in evidence['decisions'] if row['item_id'] == 1)
    assert decision['verdict'] == 'supported' and decision['citation_valid']
    assert decision['evidence_ids'] == [3]
    assert '5) A (BC) = (AB) C' in decision['evidence_quotes'][0]


def test_scientific_critic_can_return_a_false_rejection_without_formal_veto(saved, monkeypatch):
    revision, _ = saved
    request = revision['review_requests']['scientific_review'][1]

    def fake_json(schema, prompt, validator, **_kwargs):
        response = schema.model_validate({'decisions': [dict(item_id=1, verdict='incorrect',
            reason='Matrix multiplication is not associative; false claim.')]})
        validator(response)
        return response

    monkeypatch.setattr(slide_critic.llm, 'request_json', fake_json)
    result = slide_critic.review_scientific([request], 'offline-fixture-model')
    assert result[0]['verdict'] == 'incorrect'  # actual gate trusts this model verdict
    combined = deepcopy(revision['review_requests']['scientific_review'])
    findings = [dict(item_id=item['item_id'], verdict='clear', reason='') for item in combined]
    findings[1] = result[0]
    report = reconcile_scientific_findings(revision, findings)
    assert report['conflicts'] == [1]
    assert report['findings'][1]['original_verdict'] == 'incorrect'
    assert report['status'] == 'needs_review'


def test_unrelated_or_incomplete_verdicts_never_gain_approval(saved):
    revision, findings = saved
    missing = [item for item in findings if item['item_id'] != 5]
    with pytest.raises(ValueError, match='IDs'):
        reconcile_scientific_findings(revision, missing)
    duplicate = findings + [findings[0]]
    with pytest.raises(ValueError, match='IDs'):
        reconcile_scientific_findings(revision, duplicate)
    other_reason = deepcopy(findings)
    other_reason[1]['reason'] = 'The statement has an unresolved dimension condition.'
    report = reconcile_scientific_findings(revision, other_reason)
    assert report['conflicts'] == []
    assert report['findings'][1]['original_verdict'] == 'incorrect'
    assert not report['application_allowed']

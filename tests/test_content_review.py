"""The browser review records human choices without applying content edits."""
from copy import deepcopy
from html import unescape
import json

import pytest

from scripts import content_review as review


@pytest.fixture
def valid_record():
    return dict(schema_version=1,checklist_sha256=review.file_hash(review.CHECKLIST),
        reviewer='Offline fixture',reviewed_at='2026-11-10T10:00:00+06:00',
        decisions=[dict(decision_id=decision_id,choice='needs_review',
            evidence_confirmed=False,note='') for decision_id in review.IDS])


def test_report_covers_six_original_decisions_and_separates_evidence(tmp_path):
    path=review.build(tmp_path/'new-review')
    text=path.read_text(encoding='utf-8')
    for decision_id in review.IDS:
        assert f'id="{decision_id}"' in text
        assert f'name="choice-{decision_id}"' in text
        assert f'Сохранённый кадр для {decision_id}' in text
    assert text.count('type="radio"')==18
    assert 'type="radio" checked' not in text
    assert 'Слова преподавателя' in text
    assert 'Подтверждённые сведения' in text
    assert 'Научное / редакторское предложение' in text
    assert 'Четвертое и пятое свойства это ассоциативность' in text
    assert "(AB)' = A'B'" in unescape(text)
    assert '(AB)^T = B^T A^T' in text
    assert 'unsupported numbers' in text
    assert 'data:image/jpeg;base64,' in text
    with pytest.raises(FileExistsError):
        review.build(tmp_path/'new-review')


def test_review_record_is_separate_and_never_allows_application(valid_record):
    saved=review.validate_decisions(valid_record,review.file_hash(review.CHECKLIST))
    assert saved['status']=='recorded_for_review'
    assert saved['application_allowed'] is False
    assert saved['content_snapshot_created'] is False
    assert all(row['choice']=='needs_review' for row in saved['decisions'])


@pytest.mark.parametrize('change',[
    lambda r:r.update(checklist_sha256='0'*64),
    lambda r:r['decisions'].pop(),
    lambda r:r['decisions'][0].update(decision_id='C42'),
    lambda r:r['decisions'][0].update(choice='approved'),
    lambda r:r['decisions'][0].update(choice='accept',note='Approved without visual check'),
    lambda r:r['decisions'][0].update(choice='reject'),
    lambda r:r.update(application_allowed=True),
])
def test_incomplete_tampered_or_implicit_approval_is_rejected(valid_record,change):
    changed=deepcopy(valid_record)
    change(changed)
    with pytest.raises(ValueError):
        review.validate_decisions(changed,review.file_hash(review.CHECKLIST))


def test_explicit_accept_is_only_recorded_and_exclusive_save(tmp_path,monkeypatch,valid_record):
    isolated=tmp_path/'review';isolated.mkdir()
    monkeypatch.setattr(review,'OUTPUT',isolated)
    record=deepcopy(valid_record)
    record['decisions'][0].update(choice='accept',evidence_confirmed=True,note='I checked the saved citation and frame.')
    incoming=tmp_path/'download.json';incoming.write_text(json.dumps(record),encoding='utf-8')
    path=isolated/'review-decisions.json'
    assert review.save(incoming,path)==path
    saved=json.loads(path.read_text(encoding='utf-8'))
    assert saved['decisions'][0]['choice']=='accept'
    assert not saved['application_allowed'] and not saved['content_snapshot_created']
    with pytest.raises(ValueError,match='new file'):
        review.save(incoming,path)


def test_visual_input_hashes_and_pending_checklist_remain_valid():
    checklist,revision=review.review_inputs()
    assert len(checklist['checklist'])==6
    assert all(row['approval']=='pending' for row in checklist['checklist'])
    assert revision['transpose_product']['correction_is_lecturer_quote'] is False
    assert checklist['budget_preflight']['status']=='blocked_before_inference'


def test_saved_needs_review_and_exact_temporal_binding_are_not_approval():
    checklist,revision=review.review_inputs()
    audit=review.evidence_audit(checklist,revision)
    assert audit['status']=='needs_review'
    assert not audit['application_allowed'] and not audit['content_snapshot_created']
    assert all(row['choice']=='needs_review' and not row['evidence_confirmed']
        for row in audit['decisions'])
    assert len(audit['temporal_frames'])==8
    assert all(row['source_start']<=row['at']<row['source_end']
        for row in audit['temporal_frames'])
    old={row['at']:row['off_interval_source_ids'] for row in audit['legacy_visual_candidates']}
    assert 85 in old[410] and 98 in old[490] and 101 in old[490]
    assert all(row['visual_formula_status']=='agent_observed_not_human_approved'
        for row in audit['temporal_frames'])


def test_math_and_audience_coverage_are_independent_of_visual_approval():
    checklist,revision=review.review_inputs()
    audit=review.evidence_audit(checklist,revision)
    math=audit['mathematical_checks']
    assert math['source_42_subtraction']['computed']==[[7,-2],[4,-6],[9,6]]
    assert math['board_addition']['computed']==[[-1,4],[8,2],[-1,4]]
    assert all(math[key] for key in (
        'property_1_addition_commutative','property_2_addition_associative',
        'property_3_scalar_distributive','property_4_scalar_compatibility',
        'property_5_matrix_associativity','property_9_scalar_transpose',
        'transpose_reversed_order'))
    wrong=math['lecturer_same_order_counterexample']
    assert wrong['correct']!=wrong['wrong']
    assert wrong['separate_correction']=='(AB)^T = B^T A^T'
    audience=audit['audience_claim']
    assert audience['phrase_present'] and not audience['whole_segment_noneducational']
    assert audience['coverage_without_audience_claims']==['missing']
    assert audit['source_statuses']['source_99']=='needs_review'

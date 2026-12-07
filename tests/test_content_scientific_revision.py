"""The content proposal keeps disputed science and uncovered speech explicit."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.prepare_content_revision import (BOARD_FIVE, EXAMPLE_A, EXAMPLE_B,
    EXAMPLE_RESULT, OUTPUT, RECONCILIATION, REVIEW, REVISION,
    build_content_revision, prepare)


@pytest.fixture
def inputs():
    root = Path(__file__).resolve().parents[1]
    source = root / 'data/quality/v163-draft-pptx-resume-20261107-v5/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8/result.json'
    if not all(path.is_file() for path in (source,REVISION/'revision.json',RECONCILIATION,REVIEW/'scientific-review.json')):
        pytest.skip('Saved lecture scientific revision is unavailable')
    return (json.loads(source.read_text(encoding='utf-8')),
        json.loads((REVISION/'revision.json').read_text(encoding='utf-8')),
        json.loads((REVIEW/'scientific-review.json').read_text(encoding='utf-8')),
        json.loads(RECONCILIATION.read_text(encoding='utf-8')),
        json.loads((REVIEW/'review-evidence.jsonl').read_text(encoding='utf-8').splitlines()[0])['decisions'])


def test_every_affected_occurrence_keeps_original_and_status(inputs):
    original,scientific,review,reconciliation,source = inputs
    package = build_content_revision(*inputs)
    assert package['original_registry'] == original['notes_source_content']['claims']
    assert [item['claim_id'] for item in package['decisions']] == [24,25,27,28,57,58]
    assert all(item['scientific_status']=='needs_review' and not item['accepted']
        and not item['application_allowed'] for item in package['decisions'])
    by_id={item['claim_id']:item for item in package['decisions']}
    assert by_id[25]['occurrence_of']==24
    assert by_id[24]['source_ids']==by_id[25]['source_ids']==[42]
    assert by_id[27]['review_item_ids']==[0,1]
    assert by_id[58]['review_item_ids']==[]
    assert package['status']=='needs_review' and not package['application_allowed']
    assert not package['verified_export_allowed']


def test_board_five_is_scoped_and_associativity_reason_is_not_erased(inputs):
    package=build_content_revision(*inputs)
    assert [item['formula'] for item in BOARD_FIVE]==[
        'A+B=B+A','(A+B)+C=A+(B+C)','lambda(A+B)=lambda A+lambda B',
        'lambda(AB)=(lambda A)B=A(lambda B)','A(BC)=(AB)C']
    assert 'no claim that AB=BA' in package['board_five']['scope']
    assert package['formal_adjudication']['mathematically_correct']
    assert package['formal_adjudication']['index_proof']
    assert package['formal_adjudication']['original_qwen_rejection']['verdict']=='incorrect'
    assert package['formal_adjudication']['status']=='needs_review'
    assert not package['formal_adjudication']['automatic_approval']
    assert package['item_2_evidence_gap']['selected_evidence_ids']==[4]
    assert package['item_2_evidence_gap']['status']=='needs_review'


def test_source_42_visual_arithmetic_is_explicit_but_not_covered(inputs):
    package=build_content_revision(*inputs)
    assert [[a-b for a,b in zip(row_a,row_b)] for row_a,row_b in zip(EXAMPLE_A,EXAMPLE_B)]==EXAMPLE_RESULT
    example=package['source_42']['visual_example']
    assert example['A_minus_B']==[[7,-2],[4,-6],[9,6]]
    assert example['spoken_entries']==['3-(-4)=7','1-3=-2']
    assert example['status']=='needs_review'
    assert package['source_42']['not_silently_covered']
    assert package['coverage_preview']['source_statuses'][42]==['requires_visual_context']
    assert package['pending_context']['use_as_verified_evidence'] is False
    assert package['coverage_preview']['source_statuses'][99]==['needs_review']
    assert package['coverage_preview']['source_statuses'][100]==['needs_review']
    assert package['coverage_preview']['source_statuses'][101]==['source_inaccuracy']


def test_incorrect_transpose_is_separate_from_independent_law(inputs):
    package=build_content_revision(*inputs)
    entry=package['transpose_product']
    assert entry['original_board']=="(AB)' = A'B'"
    assert entry['correction']=='(AB)^T = B^T A^T'
    assert entry['correction_origin']=='independent_mathematical_explanation'
    assert not entry['correction_is_lecturer_quote']
    assert entry['source_id']==101 and entry['source_timestamp']==498.4
    assert entry['correction_status']=='needs_review'


def test_changed_content_invalidates_notes_but_not_original_cache_files(inputs):
    package=build_content_revision(*inputs)
    compatibility=package['cache_compatibility']
    assert compatibility['changed_content_digest_probe']!=compatibility['saved_notes_content_digest']
    assert 'Notes sources changed' in compatibility['saved_notes_validate_error']
    assert not compatibility['old_notes_reusable_for_changed_content']
    assert not compatibility['old_notes_checkpoints_reusable_for_changed_content']
    assert not compatibility['old_notes_coverage_checkpoints_reusable_for_changed_content']
    cache=json.loads((OUTPUT/'original-cache-check.json').read_text(encoding='utf-8'))
    assert cache['concepts_cache']['key_match'] and cache['concepts_cache']['read_with_recomputed_key']=='hit'
    assert cache['academic_cache']['key_match'] and cache['academic_cache']['read']=='hit'


def test_wrong_source_or_saved_review_blocks_a_new_revision(inputs):
    original,scientific,review,reconciliation,source=inputs
    changed=deepcopy(original)
    next(item for item in changed['notes_source_content']['claims'] if item['id']==27)['source_timestamps']=[0.0]
    with pytest.raises(ValueError,match='original content|reference'):
        build_content_revision(changed,scientific,review,reconciliation,source)
    changed_review=deepcopy(review)
    changed_review[1]['verdict']='clear'
    with pytest.raises(ValueError,match='false Qwen rejection'):
        build_content_revision(original,scientific,changed_review,reconciliation,source)
    with pytest.raises(ValueError,match='without overwriting'):
        prepare()

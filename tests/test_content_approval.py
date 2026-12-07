"""No changed content snapshot may arise from an unsigned evidence checklist."""
from copy import deepcopy
import json

import pytest

from scripts.prepare_content_approval import OUTPUT, REVISION, SOURCE_JOB, approval_plan, prepare


@pytest.fixture
def inputs():
    if not REVISION.is_file():
        pytest.skip('Saved content revision is unavailable')
    return (json.loads(REVISION.read_text(encoding='utf-8')),
        json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8')),
        json.loads((REVISION.parent/'original-cache-check.json').read_text(encoding='utf-8')))


def test_all_decisions_retain_original_citations_and_require_approval(inputs):
    report=approval_plan(*inputs)
    assert report['status']=='needs_review'
    assert not report['application_allowed'] and not report['verified_export_allowed']
    assert [row['decision_id'] for row in report['checklist']]==['C24','C42','C27','C28','C57','C58']
    assert report['accepted_changed_decisions']==[]
    assert all(row['approval']=='pending' and row['approver'] is None and not row['apply_to_content']
        for row in report['checklist'])
    assert all(row['source_references'] and all('start' in ref and 'quote' in ref for ref in row['source_references'])
        for row in report['checklist'])
    by_id={row['decision_id']:row for row in report['checklist']}
    assert [claim['id'] for claim in by_id['C24']['original_claims']]==[24,25]
    assert by_id['C27']['source_references'][0]['start']==418.38
    assert by_id['C58']['source_references'][-1]['start']==498.4
    assert report['snapshot']['created'] is False
    assert not (OUTPUT/'content-snapshot.json').exists()


def test_cache_readiness_counts_all_globally_rekeyed_notes_passages(inputs):
    report=approval_plan(*inputs)
    cache=report['cache_compatibility']
    assert cache['notes_generation_passages']==10
    assert cache['directly_affected_passages']==[4,9,10]
    assert cache['globally_rekeyed_notes_passages']==10
    assert not cache['changed_content_notes_valid']
    assert not cache['old_plan_reusable_as_whole']
    assert report['cost_estimate']['new_qwen_minimum_if_content_changes']==10
    assert report['cost_estimate']['max_llm_requests_unchanged']==120
    assert not report['presentation_readiness']['ready_for_draft_pptx']
    budget=report['budget_preflight']
    assert budget['status']=='blocked_before_inference'
    assert budget['minimum_notes_generation_calls']==10
    assert budget['historical_scenario_total_before_slides']==122
    assert budget['historical_scenario_exceeds_budget']


def test_proposed_wordings_are_checked_against_unchanged_runtime_guards(inputs):
    report=approval_plan(*inputs)
    probes={row['candidate_id']:row for row in report['runtime_gate_probes']}
    assert set(probes)=={'27-scalar','27-associative','28-scoped','57-explicit'}
    assert "['1', '2'] (ordinal)" in probes['27-scalar']['evidence_guard']
    assert "['3'] (quantity)" in probes['27-associative']['evidence_guard']
    assert all(probes[key]['evidence_guard']=='passed' for key in ('28-scoped','57-explicit'))
    assert all(row['source_vocabulary_guard']=='passed' for row in probes.values())


def test_promotion_or_lost_pending_coverage_is_rejected(inputs):
    revision,result,cache=inputs
    promoted=deepcopy(revision)
    promoted['decisions'][0]['accepted']=True
    with pytest.raises(ValueError,match='promoted'):
        approval_plan(promoted,result,cache)
    hidden=deepcopy(revision)
    hidden['coverage_preview']['source_statuses']['99']=['covered']
    with pytest.raises(ValueError,match='coverage'):
        approval_plan(hidden,result,cache)


def test_changed_claim_or_failed_original_cache_blocks_checklist(inputs):
    revision,result,cache=inputs
    altered=deepcopy(result)
    altered['notes_source_content']['claims'][0]['source_quotes'][0]='changed'
    with pytest.raises(ValueError,match='registry'):
        approval_plan(revision,altered,cache)
    unavailable=deepcopy(cache)
    unavailable['concepts_cache']['read_with_recomputed_key']='miss'
    with pytest.raises(ValueError,match='cache'):
        approval_plan(revision,result,unavailable)


def test_changed_decision_citation_or_timestamp_blocks_checklist(inputs):
    revision,result,cache=inputs
    changed=deepcopy(revision)
    changed['decisions'][2]['source_quotes'][0]='unrelated'
    with pytest.raises(ValueError,match='original claim evidence'):
        approval_plan(changed,result,cache)
    changed=deepcopy(revision)
    changed['decisions'][2]['original']['source_timestamps'][0]+=1
    with pytest.raises(ValueError,match='original claim evidence'):
        approval_plan(changed,result,cache)


def test_preparer_refuses_to_overwrite_existing_checklist():
    if not OUTPUT.exists():pytest.skip('Offline approval package is unavailable')
    with pytest.raises(FileExistsError):
        prepare()

"""Offline audit of the preserved v4 run; no model or PPTX is started."""
import json
from pathlib import Path

import pytest

from app.services.atomic_content import (
    heading_dimension_guard,heading_fragment_reason,heading_length_reason,
    heading_vocabulary_with_verified_operations)
from app.services.content import evidence_guard
from scripts.audit_saved_presentation_plan import inspect_saved_plan


JOB='4241de8b-cdfc-40a2-9eef-39be9c49bae8'
SAVED=Path(__file__).resolve().parents[1]/'data/quality/v163-draft-pptx-resume-20261107-v4/data/jobs'/JOB


@pytest.mark.skipif(not (SAVED/'source-storyboard.json').is_file(),reason='Private saved v4 run is unavailable')
def test_all_saved_v4_slide_groups_keep_sources_and_expose_title_risks():
    read=lambda name:json.loads((SAVED/name).read_text(encoding='utf-8'))
    slides=read('source-storyboard.json')['slides']
    result=read('result.json')
    segments=result['transcript']['segments']
    claims={claim['id']:claim for claim in result['notes_source_content']['claims']}
    assert len(slides)==31
    issues=[]
    for slide in slides:
        ids=slide['source_ids'];claim_ids=slide['claim_ids']
        assert 1<=len(claim_ids)<=4 and 1<=len(ids)<=8
        assert all(set(claims[i]['source_ids'])<=set(ids) for i in claim_ids)
        assert slide['source_timestamps']==[segments[i]['start'] for i in ids]
        proof=' '.join(segments[i]['text'] for i in ids)
        title=slide['topic']
        reasons=[reason for reason in (heading_length_reason(title),heading_fragment_reason(title)) if reason]
        try:
            evidence_guard(title,proof)
            heading_dimension_guard(title,proof)
            heading_vocabulary_with_verified_operations(title,proof,[claims[i]['text'] for i in claim_ids],'ru')
        except ValueError as exc:
            reasons.append(str(exc))
        if reasons:issues.append(slide['index']+2)
    assert issues==[5,8,11,13,14,15,29]
    # The v4 repair candidate is a permitted morphological form, but this
    # lexical fact alone does not establish semantic or slide-gate acceptance.
    source=segments[33]['text'];claim=claims[36]['text']
    evidence_guard('Сложение первых элементов первых строк матриц',source)
    heading_vocabulary_with_verified_operations(
        'Сложение первых элементов первых строк матриц',source,[claim],'ru')
    assert result['notes']['notes_quality']=='needs_review'


@pytest.mark.skipif(not (SAVED.parent.parent.parent.parent/'v163-draft-pptx-resume-20261107-v5').exists(),
    reason='Private saved v5 run is unavailable')
def test_v5_reconstructed_plan_exposes_systemic_grouping_and_context_risks():
    root=Path(__file__).resolve().parents[1]
    v5=root/'data/quality/v163-draft-pptx-resume-20261107-v5/data'
    report=inspect_saved_plan(v5,JOB)
    assert (report['raw_slides'],report['planned_slides'],report['optimistic_attached_slides'])==(42,41,31)
    assert (report['canonical_claims'],report['assigned_claims'])==(54,54)
    assert report['missing_claim_ids']==report['duplicate_claim_ids']==[]
    assert report['single_claim_slides']==33 and report['short_single_claim_slides']==23
    assert len(report['unresolved_short_claim_ids'])==11 and 58 in report['unresolved_short_claim_ids']
    assert report['assignment_batch_groups']==[23,13,5]
    assert report['saved_storyboard']['slides']==31
    bad=next(group for group in report['groups'] if group['slide']==42)
    assert bad['claim_ids']==[58] and bad['source_ids']==[101]
    assert any('operation and objects' in issue for issue in bad['issues'])
    assert report['anaphoric_claims_with_unreviewed_context']==[dict(
        claim_id=58,source_ids=[101],preceding_needs_review_source_ids=[99,100],
        text='То же самое касается относительно умножения.')]
    assert {33,36,38,39,42}<=set(report['heading_issue_slides'])

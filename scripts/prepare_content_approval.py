"""Prepare an offline approval checklist; never apply pending content edits."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.models.content import VerifiedLecture
from app.models.schemas import Transcript
from app.services.academic_notes import source_sections
from app.services.academic_writing import EDITORIAL_FUNCTION_WORDS
from app.services.content import evidence_guard
from app.services.grounding import source_vocabulary_guard
from scripts.prepare_scientific_revision import digest

QUALITY = ROOT / 'data/quality'
REVISION = QUALITY / 'v163-content-revision-20261109-v2/content-revision.json'
SOURCE_JOB = QUALITY / 'v163-draft-pptx-resume-20261107-v5/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
OUTPUT = QUALITY / 'v163-content-approval-20261110-v3'
SCIENTIFIC = QUALITY / 'v163-scientific-revision-20261108-v2/revision.json'


def approval_plan(revision, result, cache_report):
    """Bind each decision to original evidence, leaving every approval blank."""
    content = VerifiedLecture.model_validate(result['notes_source_content'])
    transcript = Transcript.model_validate(result['transcript'])
    if revision['original_registry'] != [claim.model_dump() for claim in content.claims]:
        raise ValueError('Source registry differs from the prepared revision')
    decisions = {item['claim_id']: item for item in revision['decisions']}
    if set(decisions) != {24,25,27,28,57,58}:
        raise ValueError('Affected claim inventory changed')
    originals = {claim.id: claim.model_dump() for claim in content.claims}
    if len(originals) != len(content.claims) or len(decisions) != len(revision['decisions']):
        raise ValueError('Duplicate claim or decision ID in approval evidence')
    for claim_id, item in decisions.items():
        original = originals[claim_id]
        if (original['id'] != claim_id or item['original'] != original or
                any(item[key] != original[key] for key in
                    ('source_ids', 'source_quotes', 'source_timestamps'))):
            raise ValueError(f'Decision {claim_id} differs from original claim evidence')
        if any(source_id >= len(transcript.segments) or source_id < 0 or
                quote != transcript.segments[source_id].text or
                timestamp != transcript.segments[source_id].start
                for source_id, quote, timestamp in zip(
                    item['source_ids'], item['source_quotes'], item['source_timestamps'])):
            raise ValueError(f'Decision {claim_id} cites changed transcript evidence')
        if not (len(item['source_ids']) == len(item['source_quotes']) ==
                len(item['source_timestamps'])):
            raise ValueError(f'Decision {claim_id} has incomplete source evidence')
    if any(item['accepted'] or item['scientific_status'] != 'needs_review' for item in decisions.values()):
        raise ValueError('An unapproved decision was promoted')
    if (revision['coverage_preview']['source_statuses'] != {
            '42':['requires_visual_context'], '99':['needs_review'],
            '100':['needs_review'], '101':['source_inaccuracy']}):
        raise ValueError('Pending source coverage changed')
    if (not cache_report['concepts_cache']['key_match'] or
            cache_report['concepts_cache']['read_with_recomputed_key'] != 'hit' or
            not cache_report['academic_cache']['key_match'] or
            cache_report['academic_cache']['read'] != 'hit'):
        raise ValueError('Original cache baseline is no longer valid')
    specs = [
        ('C24', [24,25], [42], 'Exclude only the audience address from educational claims; retain both original occurrences and the full source 42 in coverage.',
         'Qwen classified the phrase non_academic; its segment also contains mathematical speech.',
         'Human decision on classification and duplicate handling; source 42 remains pending until its example is bound.'),
        ('C42', [], [41,42], 'Bind the visually read 3x2 subtraction example as a separate source-specific proposal, without overwriting transcript text.',
         'Frames 202/205/210 s and six checked entrywise subtractions.',
         'Human confirmation of frame reading and source binding; no existing source/scientific gate accepted this new example.'),
        ('C27', [27], [85], 'Separate scalar compatibility (#4) and matrix-product associativity (#5), preserving factor order.',
         'Qwen source review chose visual #4/#5; index proof establishes A(BC)=(AB)C for compatible dimensions.',
         'Human adjudication of the preserved false Qwen incorrect verdict for item 1 and approval of exact claim wording.'),
        ('C28', [28], [80,81,82,83,84,85,86], 'Restrict the analogy to the five displayed properties, excluding multiplication commutativity.',
         'Board frame 410 s lists #1–#5; source review selected only the general speech of source 86.',
         'Human source binding of the exact five-property list; the selected Qwen citation alone is insufficient.'),
        ('C57', [57], [98], 'Explain scalar compatibility with ordinary transpose using board identity #9.',
         'Qwen source supported visual #9 and scientific critic returned clear.',
         'Human confirmation of visual-to-source binding and exact wording; retain needs_review until approval.'),
        ('C58', [58], [99,100,101], 'Keep original same-order board formula as source inaccuracy; put the reverse-order law in a distinct mathematical note.',
         'Frame 490/502 s shows (AB) prime = A prime B prime; formal matrix proof gives (AB)^T=B^T A^T.',
         'Human approval of source_inaccuracy and note placement; sources 99–100 remain needs_review, not evidence.'),
    ]
    checklist = []
    for decision_id,claim_ids,source_ids,proposed,evidence,risk in specs:
        originals = [decisions[i]['original'] for i in claim_ids]
        references = [dict(source_id=i,start=transcript.segments[i].start,
            quote=transcript.segments[i].text,needs_review=transcript.segments[i].needs_review)
            for i in source_ids]
        checklist.append(dict(decision_id=decision_id,claim_ids=claim_ids,
            original_claims=originals,source_references=references,
            proposed_decision=proposed,evidence=evidence,risk_or_required_check=risk,
            approval='pending',approver=None,approved_content_hash=None,
            apply_to_content=False))
    batches = source_sections(content,transcript)
    affected_sources = {42,85,86,98,99,100,101}
    affected = [index+1 for index,batch in enumerate(batches)
        if affected_sources & {part['source_id'] for part in batch}]
    if affected != [4,9,10] or len(batches) != 10:
        raise ValueError('Notes passage boundaries changed; cost estimate is stale')
    cache = revision['cache_compatibility']
    if not all(cache[field] is False for field in (
            'old_notes_reusable_for_changed_content',
            'old_notes_checkpoints_reusable_for_changed_content',
            'old_completion_state_reusable_for_changed_content',
            'old_notes_coverage_checkpoints_reusable_for_changed_content',
            'old_coverage_report_reusable_for_changed_content')):
        raise ValueError('Changed-content cache warning was lost')
    scientific = json.loads(SCIENTIFIC.read_text(encoding='utf-8'))
    gate_probes = []
    for candidate in scientific['candidates'][:4]:
        source_text = ' '.join(candidate['source_quotes'])
        results = {}
        for name,check in (
                ('evidence_guard',lambda:evidence_guard(candidate['text'],source_text)),
                ('source_vocabulary_guard',lambda:source_vocabulary_guard(
                    candidate['text'],source_text+' '+EDITORIAL_FUNCTION_WORDS))):
            try:check();results[name]='passed'
            except ValueError as exc:results[name]=str(exc)
        gate_probes.append(dict(candidate_id=candidate['candidate_id'],
            source_ids=candidate['source_ids'],**results))
    if ([row['candidate_id'] for row in gate_probes if row['evidence_guard']!='passed']
            != ['27-scalar','27-associative']):
        raise ValueError('Runtime evidence guard compatibility changed; re-evaluate the snapshot plan')
    return dict(status='needs_review',application_allowed=False,verified_export_allowed=False,
        original_claim_occurrences=len(content.claims),
        original_canonical_claims=sum(claim.duplicate_of is None for claim in content.claims),
        checklist=checklist,accepted_changed_decisions=[],
        runtime_gate_probes=gate_probes,
        snapshot=dict(created=False,reason='No explicit human approvals exist; no changed VerifiedLecture may be staged.',
            only_apply_explicitly_approved_decisions=True,
            content_revision_sha256=digest(REVISION),
            unresolved_source_ids=[42,99,100,101]),
        cache_compatibility=dict(
            original_concepts_cache='hit for unchanged transcript and original content',
            original_academic_cache='hit for original content only',
            original_notes_drafts='10/10 valid for original content only',
            changed_content_notes_valid=False,
            notes_generation_passages=len(batches),
            directly_affected_passages=affected,
            globally_rekeyed_notes_passages=len(batches),
            notes_coverage_checkpoint_rule='Reuse only an identical current prompt/data/policy key after built-in payload revalidation; never infer compatibility from filename or source IDs.',
            old_slide_generated_responses='Only exact prompt/model/generation/settings matches after new claim planning and validation; otherwise miss.',
            old_plan_reusable_as_whole=False),
        cost_estimate=dict(
            new_qwen_minimum_if_content_changes=10,
            basis='All ten notes generation checkpoint keys include the global content digest; no approved migration exists.',
            prior_notes_paragraph_verification_calls=18,
            prior_notes_coverage_calls=94,
            rough_notes_calls_without_compatible_reuse='10 generation + about 18 paragraph checks + up to roughly 94 coverage calls/repairs; 122 before slide calls is possible.',
            uncertainty='Coverage has per-request exact-key caches; actual misses and repairs depend on accepted content and new prose. Slide call count is also unknown.',
            max_llm_requests_unchanged=120),
        budget_preflight=dict(
            status='blocked_before_inference',
            max_llm_requests=120,
            minimum_notes_generation_calls=10,
            remaining_after_minimum_notes_generation=110,
            historical_notes_verification_and_coverage_calls=18+94,
            historical_scenario_total_before_slides=10+18+94,
            historical_scenario_exceeds_budget=True,
            reason='Changed content has no accepted snapshot or measured exact-key cache-hit forecast; a safe slide-call reserve cannot yet be demonstrated.'),
        presentation_readiness=dict(ready_for_draft_pptx=False,
            blockers=['No explicit content approvals or compatible snapshot',
                'The two proposed claim 27 wordings fail current numeric evidence_guard on ordinals/quantity absent from speech 85',
                'New visual source 42 example has no accepted binding',
                'Sources 99–100 remain needs_review; source 101 is inaccurate',
                'Changed notes and coverage are not validated',
                'The saved 22-group plan uses old claim IDs/text and has not passed all slide gates']))


def prepare():
    if OUTPUT.exists():
        raise FileExistsError('Approval package already exists; never overwrite it')
    revision = json.loads(REVISION.read_text(encoding='utf-8'))
    for path,expected in revision['provenance']['input_sha256'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Input changed since content revision: '+path)
    for path,expected in revision['provenance']['frame_sha256'].items():
        if digest(ROOT/path) != expected:
            raise ValueError('Frame changed since content revision: '+path)
    for frame in revision['provenance']['scientific_frame_sha256']:
        path = SCIENTIFIC.parent / frame['path']
        if digest(path) != frame['sha256'] or frame['status'] != 'needs_review':
            raise ValueError('Scientific frame changed or lost review status: '+str(path))
    result = json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    cache = json.loads((REVISION.parent/'original-cache-check.json').read_text(encoding='utf-8'))
    report = approval_plan(revision,result,cache)
    report['provenance'] = dict(content_revision_sha256=digest(REVISION),
        source_result_sha256=digest(SOURCE_JOB/'result.json'),
        cache_report_sha256=digest(REVISION.parent/'original-cache-check.json'),
        scientific_revision_sha256=digest(SCIENTIFIC))
    OUTPUT.mkdir(parents=True,exist_ok=False)
    with (OUTPUT/'approval-checklist.json').open('x',encoding='utf-8') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return report


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    report=prepare()
    print(json.dumps(dict(decisions=len(report['checklist']),approved=0,
        snapshot_created=False,new_qwen_minimum_if_content_changes=report['cost_estimate']['new_qwen_minimum_if_content_changes'])))


if __name__=='__main__':main()

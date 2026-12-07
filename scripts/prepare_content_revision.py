"""Prepare an unapplied, evidence-bound content decision package offline."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.models.content import VerifiedLecture, SourceLimitation
from app.models.schemas import Transcript
from app.services import academic_notes
from app.services.lecture_coverage import analyze
from scripts.prepare_scientific_revision import digest
from scripts.review_scientific_revision import preflight, reconcile_scientific_findings

QUALITY = ROOT / 'data/quality'
REVISION = QUALITY / 'v163-scientific-revision-20261108-v2'
REVIEW = QUALITY / 'v163-scientific-review-20261109-v1'
RECONCILIATION = QUALITY / 'v163-scientific-review-reconciliation-20261109/reconciliation.json'
CONFIRMATION = QUALITY / 'v163-scientific-review-visual-confirmation-20261109.json'
OUTPUT = QUALITY / 'v163-content-revision-20261109-v2'
FRAMES = {
    'at-202.jpg': 'e078e31cbc0e249d0a9b16cc6a252855c57ed9afea353786e7e6dd262002a9ff',
    'at-205.jpg': '0e1c872adad6278659bb19ff1d520918054bd99a6d60a3a5269626fb331b26b0',
    'at-210.jpg': 'cbbb45708eac3b318d7cc252b2ad8a32793a3cf9fe4f6fcceaa4db4a7630ace8',
}
BOARD_FIVE = [
    dict(number=1, formula='A+B=B+A', property='commutativity of addition'),
    dict(number=2, formula='(A+B)+C=A+(B+C)', property='associativity of addition'),
    dict(number=3, formula='lambda(A+B)=lambda A+lambda B', property='scalar distributivity over addition'),
    dict(number=4, formula='lambda(AB)=(lambda A)B=A(lambda B)', property='scalar compatibility with product'),
    dict(number=5, formula='A(BC)=(AB)C', property='associativity of matrix product'),
]
EXAMPLE_A = [[3, 1], [6, -2], [4, 5]]
EXAMPLE_B = [[-4, 3], [2, 4], [-5, -1]]
EXAMPLE_RESULT = [[7, -2], [4, -6], [9, 6]]


def build_content_revision(result, scientific, review, reconciliation, source_decisions):
    """Decide mathematics and provenance; make no accepted content model."""
    transcript = Transcript.model_validate(result['transcript'])
    content = VerifiedLecture.model_validate(result['notes_source_content'])
    claims = {claim.id: claim for claim in content.claims}
    if len(claims) != 59 or len([c for c in claims.values() if c.duplicate_of is None]) != 54:
        raise ValueError('Unexpected original claim inventory')
    if scientific['original_registry'] != [claim.model_dump() for claim in content.claims]:
        raise ValueError('Scientific revision no longer matches original content')
    if reconciliation['conflicts'] != [1] or reconciliation['status'] != 'needs_review':
        raise ValueError('Saved scientific conflict was changed')
    source_by_id = {item['item_id']: item for item in source_decisions}
    if set(source_by_id) != {0, 1, 2, 3} or any(
            item['verdict'] != 'supported' or not item['citation_valid'] for item in source_decisions):
        raise ValueError('Unexpected source review verdict')
    findings = {item['item_id']: item for item in review}
    if set(findings) != {0, 1, 2, 3, 5}:
        raise ValueError('Unexpected scientific review item IDs')
    for claim in content.claims:
        for sid, quote, at in zip(claim.source_ids, claim.source_quotes, claim.source_timestamps, strict=True):
            segment = transcript.segments[sid]
            if segment.text != quote or segment.start != at:
                raise ValueError('Original source reference changed')
    if claims[25].duplicate_of != 24:
        raise ValueError('Audience-address duplicate occurrence changed')
    if scientific['visual_transcription_candidates'][4]['text'] != "11) (AB)' = A' B'":
        raise ValueError('Original transpose formula changed')
    if scientific['candidates'][4]['formula'] != '(AB)^T = B^T A^T':
        raise ValueError('Independent correction changed')
    if scientific['candidates'][1]['formula'] != 'A (BC) = (AB) C':
        raise ValueError('Associativity formula changed')
    if source_by_id[1]['evidence_ids'] != [3] or '5) A (BC) = (AB) C' not in source_by_id[1]['evidence_quotes'][0]:
        raise ValueError('Associativity source binding changed')
    if source_by_id[2]['evidence_ids'] != [4]:
        raise ValueError('Scoped five-property evidence selection changed')
    if findings[1]['verdict'] != 'incorrect' or 'not associative' not in findings[1]['reason'].casefold():
        raise ValueError('Original false Qwen rejection is not preserved')
    if findings[5]['verdict'] != 'non_academic':
        raise ValueError('Audience-address classification changed')
    if [[a-b for a,b in zip(left,right)] for left,right in zip(EXAMPLE_A, EXAMPLE_B)] != EXAMPLE_RESULT:
        raise ValueError('Visual subtraction arithmetic is inconsistent')
    if transcript.segments[41].text != '3 минус минус 4 это 7.' or transcript.segments[42].text != (
            'дальше 1, минус 3, минус 2, ну и так далее, надеюсь, принцип вам понятен.'):
        raise ValueError('Source 42 speech changed')
    # Independent index proof: [(AB)C]ij = sum_k sum_l Aik Bkl Clj = [A(BC)]ij.
    decisions = []
    for claim_id in (24, 25, 27, 28, 57, 58):
        claim = claims[claim_id]
        item_ids = {24:[5], 25:[5], 27:[0,1], 28:[2], 57:[3], 58:[]}[claim_id]
        treatment = {
            24:'Audience address is non-academic; propose exclusion from slide assertions only after source 42 coverage is resolved.',
            25:'Duplicate occurrence of 24; retain in audit and apply the same proposed disposition, never drop silently.',
            27:'Split the under-specified spoken umbrella into scalar compatibility and matrix associativity; formal law resolves the false critic reason, not the scientific status.',
            28:'Scope the comparison to board identities 1–5 only; selected model evidence was speech alone, so manual board binding remains required.',
            57:'Visual identity 9 supports scalar compatibility with ordinary transposition; wording remains a pending visual-bound proposal.',
            58:'Retain the original erroneous board identity as source inaccuracy; put the correct reversed-order law in a separate mathematical note, never lecturer speech.',
        }[claim_id]
        decisions.append(dict(claim_id=claim_id, occurrence_of=claim.duplicate_of,
            original=claim.model_dump(), source_ids=claim.source_ids,
            source_quotes=claim.source_quotes, source_timestamps=claim.source_timestamps,
            review_item_ids=item_ids,
            source_verdicts={str(i):source_by_id[i] for i in item_ids if i in source_by_id},
            scientific_verdicts={str(i):findings[i] for i in item_ids},
            proposed_treatment=treatment, scientific_status='needs_review',
            accepted=False, application_allowed=False))
    limits = [SourceLimitation.model_validate(item) for item in scientific['proposed_source_limitations']]
    preview = content.model_copy(deep=True)
    preview.claims = [claim for claim in preview.claims if claim.id not in {24,25,58}]
    preview.source_limitations.extend([limits[0],limits[3]])
    coverage = analyze(preview,transcript)
    statuses = {sid:sorted({unit['status'] for unit in coverage['units'] if sid in unit['source_ids']})
        for sid in (42,99,100,101)}
    if (statuses[42] != ['requires_visual_context'] or
            statuses[99] != ['needs_review'] or statuses[100] != ['needs_review'] or
            statuses[101] != ['source_inaccuracy']):
        raise ValueError('Coverage simulation hides an unresolved source')
    notes = result['notes']
    changed = content.model_copy(deep=True)
    next(claim for claim in changed.claims if claim.id == 27).text = scientific['candidates'][1]['text']
    proposed_digest = academic_notes.digest(changed.model_dump())
    if proposed_digest == notes['content_sha256']:
        raise ValueError('Changed content unexpectedly matches old notes checkpoint')
    try:
        academic_notes.validate_saved(notes,changed,transcript,result['educational_content'])
    except ValueError as exc:
        notes_rejection = str(exc)
    else:
        raise ValueError('Old notes unexpectedly validate against changed content')
    dispositions = [d.model_dump() for d in content.review_dispositions if {99,100}&set(d.source_ids)]
    if {sid for item in dispositions for sid in item['source_ids']} != {99,100}:
        raise ValueError('Pending 99-100 scientific dispositions were lost')
    return dict(status='needs_review', application_allowed=False, verified_export_allowed=False,
        original_registry=[claim.model_dump() for claim in content.claims],
        decisions=decisions, board_five=dict(speech_source_ids=list(range(80,87)),
            frame='data/quality/v163-scientific-revision-20261108-v2/frames/frame-0020.jpg',
            properties=BOARD_FIVE, scope='Compatible matrix dimensions and scalar arithmetic; no claim that AB=BA.'),
        formal_adjudication=dict(item_id=1, mathematically_correct=True,
            law='A(BC)=(AB)C for compatible dimensions',
            index_proof='Both entries equal sum over k,l of A[i,k] B[k,l] C[l,j].',
            original_qwen_rejection=findings[1],
            status='needs_review', automatic_approval=False),
        item_2_evidence_gap=dict(selected_evidence_ids=source_by_id[2]['evidence_ids'],
            selected_quotes=source_by_id[2]['evidence_quotes'],
            issue='The selected sentence does not enumerate identities 1-5; the board does. Confirm source binding separately.',
            status='needs_review'),
        source_42=dict(source_ids=[41,42], source_timestamps=[transcript.segments[i].start for i in (41,42)],
            source_quotes=[transcript.segments[i].text for i in (41,42)],
            visual_example=dict(A=EXAMPLE_A,B=EXAMPLE_B,A_minus_B=EXAMPLE_RESULT,
                spoken_entries=['3-(-4)=7','1-3=-2'], status='needs_review',
                meaning='Visually read complete subtraction; not accepted as a new transcript-grounded claim'),
            audience_phrase_classification='non_academic',
            coverage_status='requires_visual_context',
            not_silently_covered=True),
        transpose_product=dict(source_id=101,source_quote=transcript.segments[101].text,
            source_timestamp=transcript.segments[101].start,
            original_board="(AB)' = A'B'", original_board_status='source_inaccuracy_needs_review',
            correction='(AB)^T = B^T A^T',correction_origin='independent_mathematical_explanation',
            correction_status='needs_review', correction_is_lecturer_quote=False),
        pending_context=dict(source_ids=[99,100,101],
            segments=[dict(source_id=i,**transcript.segments[i].model_dump()) for i in (99,100,101)],
            review_dispositions=dispositions, use_as_verified_evidence=False),
        coverage_preview=dict(kind='unapplied_diagnostic_only',source_statuses=statuses,
            status=coverage['status'], missing_source_ids=coverage['missing_source_ids']),
        cache_compatibility=dict(original_concepts_and_academic_cache='unchanged and valid only for original content',
            changed_content_digest_probe=proposed_digest, saved_notes_content_digest=notes['content_sha256'],
            saved_notes_validate_error=notes_rejection,
            old_notes_reusable_for_changed_content=False,
            old_notes_checkpoints_reusable_for_changed_content=False,
            old_completion_state_reusable_for_changed_content=False,
            old_notes_coverage_checkpoints_reusable_for_changed_content=False,
            old_coverage_report_reusable_for_changed_content=False,
            old_content_and_academic_cache_payloads_reusable_as_revised_content=False),
        presentation_readiness=dict(ready_for_draft_pptx=False,
            reason='No accepted revised VerifiedLecture; source 42 visual example and 99-100 remain pending, source 101 is inaccurate, and the saved 22-group plan contains original 24/27/28/57/58.',
            old_plan_groups=22, revised_plan_exists=False,
            required=['Adjudicate all affected source/scientific decisions without changing originals',
                'Create a new content snapshot and compatible notes/coverage; retain source notes',
                'Replan all claims and explicit gaps; pass scientific, source, coverage, structural, editorial and design gates']))


def prepare(output=OUTPUT):
    output = Path(output).resolve()
    if output != OUTPUT.resolve() or not output.is_dir() or (output/'content-revision.json').exists():
        raise ValueError('Use the existing new isolated frame folder without overwriting a revision')
    for name,expected in FRAMES.items():
        if digest(output/'frames'/name) != expected:
            raise ValueError(f'Source 42 frame changed: {name}')
    # Existing scientific preflight remains the sole provenance validator.
    preflight(REVISION,CONFIRMATION,output/'unused-preflight-output')
    report = json.loads(RECONCILIATION.read_text(encoding='utf-8'))
    if any(digest(ROOT/path) != expected for path,expected in report['inputs'].items()):
        raise ValueError('Saved scientific review changed')
    scientific = json.loads((REVISION/'revision.json').read_text(encoding='utf-8'))
    review = json.loads((REVIEW/'scientific-review.json').read_text(encoding='utf-8'))
    if reconcile_scientific_findings(scientific,review)['conflicts'] != [1]:
        raise ValueError('Scientific conflict is not reproducible')
    source_log = json.loads((REVIEW/'review-evidence.jsonl').read_text(encoding='utf-8').splitlines()[0])
    source = Path(json.loads((REVISION/'manifest.json').read_text(encoding='utf-8'))['source_directory'])
    result = json.loads((source/'result.json').read_text(encoding='utf-8'))
    package = build_content_revision(result,scientific,review,report,source_log['decisions'])
    old_plan = json.loads((QUALITY/'v163-plan-readiness-20261108/group-plan.json').read_text(encoding='utf-8'))
    if len(old_plan['groups']) != 22 or len({cid for group in old_plan['groups'] for cid in group}) != 54:
        raise ValueError('Saved offline plan identity changed')
    inputs = {str(path.relative_to(ROOT)):digest(path) for path in (REVISION/'revision.json',
        RECONCILIATION,REVIEW/'scientific-review.json',REVIEW/'source-review.json',
        REVIEW/'review-evidence.jsonl',source/'result.json',
        QUALITY/'v163-plan-readiness-20261108/group-plan.json')}
    frames = {str((output/'frames'/name).relative_to(ROOT)):expected for name,expected in FRAMES.items()}
    package['provenance'] = dict(input_sha256=inputs,frame_sha256=frames,
        scientific_frame_sha256=json.loads((REVISION/'manifest.json').read_text(encoding='utf-8'))['inspected_frames'],
        saved_review_responses_unmodified=True, inference_calls=0)
    for name,value in [('content-revision.json',package),('readiness.json',package['presentation_readiness'])]:
        with (output/name).open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,indent=2)
            stream.write('\n')
    return package


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=OUTPUT)
    args=parser.parse_args()
    package=prepare(args.output)
    print(json.dumps(dict(status=package['status'],affected_occurrences=len(package['decisions']),
        draft_ready=package['presentation_readiness']['ready_for_draft_pptx'],inference_calls=0)))


if __name__=='__main__':main()

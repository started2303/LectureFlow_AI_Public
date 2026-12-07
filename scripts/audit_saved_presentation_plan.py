"""Reconstruct a saved ClaimAssignments plan and audit it without inference."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from app.models.claims import ClaimAssignments
from app.models.schemas import Transcript,Slide,Deck
from app.models.content import VerifiedLecture
from app.services.atomic_content import presentation_plan_preflight,claim_group_preflight,presentation_sources
from app.services.presentation_design import compact_plan,group_claims_by_evidence
from app.services.academic_writing import editorial_gate


def inspect_candidate_gates(groups,headings,claims,texts,sources,transcript):
    """Use the production deterministic gates without requesting inference.

    Headings/layout are proposals. An empty list of deterministic findings is
    never a scientific approval; the independent critic remains mandatory.
    """
    from app.services.content import structural_quality,evidence_guard
    from app.services.atomic_content import (heading_length_reason,heading_fragment_reason,
        heading_dimension_guard,heading_vocabulary_with_verified_operations)
    from app.services.academic_guard import validate_assertion
    from app.services.slide_critic import formal_matrix_error,risk_reasons
    from app.services.grounding import source_vocabulary_guard
    from app.services.presentation_design import inspect_design
    if len(headings)!=len(groups):raise ValueError('Every candidate group needs one heading')
    cover=Slide(title='Матрицы' if transcript.language=='ru' else 'Offline audit',layout='title',
        source_timestamps=claims[groups[0][0]].source_timestamps)
    slides=[];heading_issues=[];claim_checks=[];structural_issues=[]
    for index,(group,title) in enumerate(zip(groups,headings)):
        cited=sorted({source for i in group for source in sources[i]})
        proof=' '.join(transcript.segments[i].text for i in cited)
        reasons=list(filter(None,(heading_length_reason(title),heading_fragment_reason(title))))
        try:
            evidence_guard(title,proof)
            heading_dimension_guard(title,proof)
            heading_vocabulary_with_verified_operations(title,proof,[texts[i] for i in group],transcript.language)
        except ValueError as exc:reasons.append(str(exc))
        if reasons:heading_issues.append(dict(group=index,claim_ids=group,reasons=reasons))
        slide=Slide(title=title,layout='explanation',bullets=[texts[i] for i in group],claim_ids=group,
            source_timestamps=[transcript.segments[i].start for i in cited])
        slides.append(slide)
        single=Deck(lecture_title=cover.title,language=transcript.language,keywords=[cover.title],slides=[cover,slide])
        try:structural_quality(single,transcript)
        except ValueError as exc:structural_issues.append(dict(group=index,claim_ids=group,reason=str(exc)))
        for claim_id in group:
            claim=claims[claim_id];own_proof=' '.join(claim.source_quotes);vetoes=[]
            for guard in (evidence_guard,source_vocabulary_guard,validate_assertion):
                try:guard(claim.text,own_proof)
                except ValueError as exc:vetoes.append(dict(check=guard.__name__,reason=str(exc)))
            formal=formal_matrix_error(claim.text)
            if formal:vetoes.append(dict(check='formal_matrix_error',reason=formal))
            claim_checks.append(dict(claim_id=claim_id,deterministic_vetoes=vetoes,
                critic_risk_reasons=risk_reasons(claim.text),scientific_status='not_reassessed'))
    deck=Deck(lecture_title=cover.title,language=transcript.language,keywords=[cover.title],slides=[cover,*slides])
    try:
        structural_quality(deck,transcript)
        structural=dict(status='passed')
    except ValueError as exc:structural=dict(status='needs_review',reason=str(exc))
    return dict(heading_issues=heading_issues,structural=structural,structural_slide_issues=structural_issues,
        editorial=editorial_gate(deck),plain_text_design=inspect_design(deck),claim_checks=claim_checks,
        limitation='No inference, semantic approval, visual acceptance, scientific status change or export.')


def inspect_saved_plan(data_dir,job_id,curated_groups_path=None):
    directory=data_dir/'jobs'/job_id
    result=json.loads((directory/'result.json').read_text(encoding='utf-8'))
    transcript=Transcript.model_validate(result['transcript'])
    content=result['notes_source_content']
    claims={item['id']:item for item in content['claims'] if item.get('duplicate_of') is None}
    texts={i:item['text'] for i,item in claims.items()}
    sources={i:item['source_ids'] for i,item in claims.items()}
    batches={}
    for path in (directory/'llm-audit').glob('*.json'):
        audit=json.loads(path.read_text(encoding='utf-8'))
        if audit.get('schema')!='ClaimAssignments':continue
        try:value=json.loads(audit['response']['message']['content'])
        except (KeyError,TypeError,ValueError):continue
        assignments=value.get('assignments',{})
        if not assignments or any(not isinstance(title,str) for title in assignments.values()):continue
        key=tuple(sorted(map(int,assignments)))
        record=(audit['response'].get('created_at',''),path.name,value)
        if key not in batches or record[0]>batches[key][0]:batches[key]=record
    ordered=sorted(batches.values())
    if not ordered or [i for _,_,value in ordered for i in value['assignments']]!=list(dict.fromkeys(
            i for _,_,value in ordered for i in value['assignments'])):
        raise ValueError('Saved assignment batches overlap or are missing')
    if {int(i) for _,_,value in ordered for i in value['assignments']}!=set(claims):
        raise ValueError('Saved assignments do not cover every canonical claim')
    combined={};headings={};offset=0
    for _,_,value in ordered:
        chunk_groups={}
        for claim_id,title in value['assignments'].items():
            if title not in chunk_groups:
                chunk_groups[title]=offset+len(chunk_groups)
                headings[str(chunk_groups[title])]=title
            combined[claim_id]=chunk_groups[title]
        offset+=len(chunk_groups)
    assignment=ClaimAssignments(lecture_title=ordered[0][2]['lecture_title'],
        assignments=combined,headings=headings)
    raw=assignment.to_plan(texts,sources)
    compact=compact_plan(raw,texts,sources)
    report=presentation_plan_preflight(compact,claims,texts,sources,transcript,transcript.language,
        content.get('review_dispositions',[]),content.get('learning_units',[]))
    verified=VerifiedLecture.model_validate(content)
    canonical={claim.id:claim for claim in verified.claims if claim.duplicate_of is None}
    presentation_ids={i:presentation_sources(claim,verified.claims) for i,claim in canonical.items()}
    proposed_groups=group_claims_by_evidence(canonical,texts,presentation_ids)
    proposed=claim_group_preflight(proposed_groups,canonical,texts,presentation_ids,
        verified.review_dispositions,verified.learning_units,transcript)
    proposed['single_claim_groups']=sum(len(group)==1 for group in proposed_groups)
    proposed['group_claim_counts']=[len(group) for group in proposed_groups]
    proposed['classification']={str(i):('dependent_on_unreviewed_context'
        if i in {item['claim_id'] for item in proposed['anaphoric_claims_with_unreviewed_context']}
        else 'short_isolated_needs_review' if i in proposed['short_single_claim_ids']
        else 'related_explanation_candidate' if any(i in group and len(group)>1 for group in proposed_groups)
        else 'standalone_topic_candidate') for i in canonical}
    report['proposed_grouping']=proposed
    if curated_groups_path is not None:
        curated=json.loads(Path(curated_groups_path).read_text(encoding='utf-8'))
        result_digest=hashlib.sha256((directory/'result.json').read_bytes()).hexdigest()
        if curated.get('source_result_sha256',result_digest)!=result_digest:
            raise ValueError('Curated plan belongs to a different saved result')
        groups=curated['groups']
        checked=claim_group_preflight(groups,canonical,texts,presentation_ids,
            verified.review_dispositions,verified.learning_units,transcript)
        if checked['missing_claim_ids'] or checked['duplicate_claim_ids'] or checked['over_capacity_groups']:
            raise ValueError('Curated plan loses, duplicates or overfills canonical claims')
        checked['group_claim_counts']=[len(group) for group in groups]
        checked['review_notes']=curated.get('review_notes',{})
        checked['source_result_sha256']=result_digest
        checked['claim_review_requests']=curated.get('claim_review_requests',{})
        checked['status']='offline_candidate_requires_heading_scientific_editorial_design_gates'
        preview=Deck(lecture_title='Offline audit',language=transcript.language,
            keywords=['Offline audit'],slides=[Slide(title='Offline audit',layout='title',
                source_timestamps=checked['groups'][0]['source_timestamps'])]+[
                Slide(title=f'Offline group {index}',layout='explanation',
                    bullets=[texts[i] for i in group],claim_ids=group,
                    source_timestamps=checked['groups'][index]['source_timestamps'])
                for index,group in enumerate(groups)])
        checked['editorial_preview_on_unchanged_bullets']=editorial_gate(preview)
        checked['editorial_preview_limitation']='Synthetic titles/layout only; this does not validate final slides.'
        if 'headings' in curated:
            checked['headings']=curated['headings']
            checked['deterministic_gates']=inspect_candidate_gates(groups,curated['headings'],canonical,
                texts,presentation_ids,transcript)
        report['curated_grouping']=checked
    storyboard=directory/'source-storyboard.json'
    report.update(raw_slides=len(raw.slides),assignment_audits=[name for _,name,_ in ordered],
        assignment_batch_groups=[len(set(value['assignments'].values())) for _,_,value in ordered],
        potential_sparse_text_slides=[g['slide'] for g in report['groups'] if g['word_count']<18],
        saved_storyboard=dict(slides=len(json.loads(storyboard.read_text(encoding='utf-8'))['slides']),
            sha256=hashlib.sha256(storyboard.read_bytes()).hexdigest()) if storyboard.is_file() else None,
        limitation='Static checks only. A repaired plan still requires source, semantic, scientific, editorial and design gates.')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id')
    parser.add_argument('--source-data',type=Path,required=True)
    parser.add_argument('--output-report',type=Path,required=True)
    parser.add_argument('--curated-groups',type=Path)
    args=parser.parse_args()
    source=args.source_data.resolve();output=args.output_report.resolve()
    if output.is_relative_to(source):raise SystemExit('Write the report outside the saved source data')
    report=inspect_saved_plan(source,args.job_id,args.curated_groups)
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:report[key] for key in ('raw_slides','planned_slides',
        'optimistic_attached_slides','canonical_claims','single_claim_slides',
        'short_single_claim_slides','unresolved_short_claim_ids','heading_issue_slides')}
        |{'proposed_group_count':report['proposed_grouping']['group_count'],
          'proposed_group_claim_counts':report['proposed_grouping']['group_claim_counts'],
          'proposed_blocked_claim_ids':report['proposed_grouping']['blocked_claim_ids'],
          'curated_group_count':report['curated_grouping']['group_count'] if args.curated_groups else None,
          'curated_blocked_claim_ids':report['curated_grouping']['blocked_claim_ids'] if args.curated_groups else None},ensure_ascii=False,indent=2))


if __name__=='__main__':main()

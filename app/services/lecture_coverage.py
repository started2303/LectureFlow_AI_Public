"""Semantic-unit coverage with auditable gaps; citations alone are not completeness."""
import re


def analyze(content,transcript,deck=None):
    from app.services.source_disposition import noneducational as context_only
    canonical=[c for c in content.claims if c.duplicate_of is None]
    used={i for slide in deck.slides for i in slide.claim_ids} if deck else {c.id for c in canonical}
    rows=[]
    limits=getattr(content,'source_limitations',[])
    visual={i for item in limits if item.kind=='requires_visual_context' for i in item.source_ids}
    inaccurate={i for item in limits if item.kind=='source_inaccuracy' for i in item.source_ids}
    ambiguous={i for item in limits for i in item.source_ids}
    review={i for d in getattr(content,'review_dispositions',[]) or [] for i in d.source_ids}
    # Draft-mode gaps: quoted for review like dispositions, never covered.
    drafted=sorted({i for g in getattr(content,'draft_gaps',[]) or [] for i in g.source_ids})
    review|=set(drafted)
    for unit in content.learning_units:
        primary={i for i in unit.source_ids if not context_only(transcript.segments[i].text)}
        supported=[c for c in canonical if (set(c.source_ids)-set(getattr(c,'context_source_ids',[]) or []))&(primary-ambiguous)]
        same_kind=[c for c in supported if c.kind==unit.kind]
        # A definition cannot stand in for a missing worked example/formula.
        if unit.kind in {'example','formula','algorithm'}:supported=same_kind
        matched=[c.id for c in supported]
        rendered=[i for i in matched if i in used]
        remaining=primary-ambiguous
        if not primary:status='context_only'
        elif primary&ambiguous and all(any(i in c.source_ids for c in supported) for i in remaining):
            # Shown-but-unspoken material is neither verified nor a model gap.
            status=('requires_visual_context' if primary&ambiguous<=visual else
                    'source_inaccuracy' if primary&ambiguous<=inaccurate else 'source_ambiguity')
        elif rendered:status='covered'
        # Rejected wording recorded for review: neither covered nor silently missing.
        elif primary and primary<=review|ambiguous:status='needs_review'
        else:status='missing'
        rows.append(dict(title=unit.title,kind=unit.kind,source_ids=unit.source_ids,
                         source_timestamps=[transcript.segments[i].start for i in unit.source_ids],
                         accepted_claim_ids=matched,presented_claim_ids=rendered,
                         status=status,
                         depth='brief' if sum(len(c.text.split()) for c in supported)<18 else 'substantive'))
    gaps=[r for r in rows if r['status']=='missing']
    # Independent of the model's unit inventory: contiguous educational speech
    # without any accepted claim is reported, so "0 missing" cannot hide it.
    from app.services.atomic_content import coverage_gaps
    from app.models.content import QualityError
    completeness='checked'
    try:uncovered=sorted(coverage_gaps(content,transcript)) if transcript.segments else []
    except QualityError as exc:
        # The transcript gate rejects the source itself; extraction stops there
        # too. Reported explicitly, never as an empty (complete) result.
        uncovered=[];completeness='unavailable: '+str(exc)[:200]
    runs=[]
    for i in uncovered:
        if runs and i==runs[-1][-1]+1:runs[-1].append(i)
        else:runs.append([i])
    return dict(status='needs_review' if gaps or uncovered or review else 'mapped' if rows else 'inventory_unavailable',
        uncovered_source_ids=uncovered,uncovered_runs=[[r[0],r[-1]] for r in runs],completeness_check=completeness,
        units=rows,total_units=len(rows),covered_units=sum(r['status']=='covered' for r in rows),missing_units=len(gaps),
        source_ambiguity_units=sum(r['status']=='source_ambiguity' for r in rows),
        requires_visual_context_units=sum(r['status']=='requires_visual_context' for r in rows),
        source_inaccuracy_units=sum(r['status']=='source_inaccuracy' for r in rows),
        needs_review_units=sum(r['status']=='needs_review' for r in rows),
        visual_context_source_ids=sorted(visual),context_only_units=sum(r['status']=='context_only' for r in rows),
        missing_source_ids=sorted({i for r in gaps for i in r['source_ids']}|set(uncovered)),
        draft_gap_source_ids=drafted,
        brief_units=sum(r['depth']=='brief' for r in rows),
        limitation='Learning units are inventoried from chronological source windows. Source-ID overlap locates coverage; it is not proof of full semantic equivalence or exhaustive lecture understanding.')

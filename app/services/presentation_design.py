"""Presentation composition from verified content, without generating facts."""
from collections import Counter
import re


def select_theme(deck,requested='auto'):
    if requested!='auto':return requested
    if any(s.matrix or s.formula or s.teaching for s in deck.slides):return 'scientific'
    return 'academic'


def group_claims_by_evidence(claims,texts,sources):
    """Propose source-ordered groups before any slide heading is written.

    Source overlap or a nearby, distinctive shared subject is required.
    Capacity limits are the existing slide limits. Unrelated short claims stay
    visible as isolated groups for the editorial gate instead of being hidden.
    """
    ordered=sorted(claims,key=lambda i:(min(sources[i]),max(sources[i]),i))
    words=lambda value:{w[:5] for w in re.findall(r'[^\W\d_]+',value.casefold()) if len(w)>=5}
    topic={i:words(claims[i].topic) for i in ordered}
    body={i:words(texts[i]) for i in ordered}
    frequency=Counter(word for i in ordered for word in topic[i])
    generic={'свойс','понят','пример','резул','опера','defin','prope','examp','resul',
             'қаси','мысал','нәтиж','операц'}
    distinctive=lambda i:{word for word in topic[i]
        if frequency[word]<=max(2,len(ordered)//6) and word not in generic}
    topic_key=lambda i:' '.join(re.findall(r'[^\W\d_]+',claims[i].topic.casefold()))
    groups=[]
    for claim_id in ordered:
        selected=None;score=0
        for index,group in enumerate(groups):
            ids=group+[claim_id]
            if (len(ids)>4 or sum(len(texts[i]) for i in ids)>520 or
                    len({source for i in ids for source in sources[i]})>8):continue
            near=min(abs(a-b) for i in group for a in sources[i] for b in sources[claim_id])
            overlap=any(set(sources[i])&set(sources[claim_id]) for i in group)
            shared_topic=set().union(*(distinctive(i) for i in group))&distinctive(claim_id)
            same_topic=any(topic_key(i)==topic_key(claim_id) for i in group)
            if (not overlap and not same_topic and
                    ('operation' in {claims[i].kind for i in ids} or 'algorithm' in {claims[i].kind for i in ids}) and
                    len({claims[i].kind for i in ids})>1):
                continue
            shared_body=set().union(*(body[i] for i in group))&body[claim_id]
            relation=(5 if overlap and (same_topic or len(shared_body)>=2) else
                      4 if near<=4 and same_topic else
                      3 if near<=2 and shared_topic else 0)
            if relation>score:
                selected=index;score=relation
        if selected is None:groups.append([claim_id])
        else:groups[selected].append(claim_id)
    return groups


def compact_plan(plan,texts,sources):
    """Combine adjacent sparse continuations of the same supported subject.

    No new assertion or heading is written. The caller must run the normal
    heading/evidence validation on the resulting groups before accepting them.
    """
    result=plan.model_copy(deep=True);slides=[]
    base=lambda title:re.sub(r'\s*·\s*[IVX]+$','',title).casefold().strip()
    sparse=lambda slide:sum(len(texts[i].split()) for i in slide.claim_ids)<18
    terms=lambda slide:{w[:5] for i in slide.claim_ids for w in re.findall(r'[^\W\d_]+',texts[i].casefold()) if len(w)>=5}
    from app.services.numeric_evidence import mentions
    quantities=lambda slide:{n.value for i in slide.claim_ids for n in mentions(texts[i]) if n.role=='quantity'}
    for slide in result.slides:
        previous=slides[-1] if slides else None
        nearby=previous and min(abs(a-b) for i in previous.claim_ids for a in sources[i]
                                for j in slide.claim_ids for b in sources[j])<=3
        repeated_quantity=previous and quantities(previous)&quantities(slide)
        related=previous and (base(previous.title)==base(slide.title) or
                              len(slide.claim_ids)==1 and nearby and repeated_quantity and len(terms(previous)&terms(slide))>=2)
        if previous and related and (sparse(previous) or sparse(slide)):
            ids=previous.claim_ids+slide.claim_ids
            if (len(ids)<=4 and sum(len(texts[i]) for i in ids)<=520 and
                    len({source for i in ids for source in sources[i]})<=8):
                previous.claim_ids=ids
                continue
        slides.append(slide)
    result.slides=slides
    return result


def attach_isolated(plan,texts,sources):
    """Copy of an already validated plan with lone short assertions attached."""
    result=plan.model_copy(deep=True)
    terms=lambda slide:{w[:5] for i in slide.claim_ids for w in re.findall(r'[^\W\d_]+',texts[i].casefold()) if len(w)>=5}
    result.slides=_attach_isolated(result.slides,texts,sources,terms)
    return result


def _attach_isolated(slides,texts,sources,terms):
    """Attach a lone short assertion (the editorial gate's 'isolated short
    assertion') to an adjacent slide on the same subject.

    Same capacity limits as above; the assertion text is unchanged and the
    caller re-validates headings and evidence. Without a nearby slide that
    shares a substantive term, the slide stays and the gate still blocks it.
    """
    isolated=lambda slide:len(slide.claim_ids)==1 and len(texts[slide.claim_ids[0]].split())<10
    fits=lambda ids:(len(ids)<=4 and sum(len(texts[i]) for i in ids)<=520 and
                     len({source for i in ids for source in sources[i]})<=8)
    index=0
    while index<len(slides):
        slide=slides[index]
        if isolated(slide) and len(slides)>1:
            for target in (index-1,index+1):
                if not 0<=target<len(slides):continue
                other=slides[target]
                distance=min(abs(a-b) for i in other.claim_ids for a in sources[i] for b in sources[slide.claim_ids[0]])
                ids=other.claim_ids+slide.claim_ids if target<index else slide.claim_ids+other.claim_ids
                if distance<=3 and terms(other)&terms(slide) and fits(ids):
                    other.claim_ids=ids;del slides[index];index=max(0,index-1);break
            else:index+=1
            continue
        index+=1
    return slides


def claim_layout(claims):
    kinds={claim.kind for claim in claims}
    # "operation" is not evidence of a sequence of steps. Keep independent
    # operations as explanations instead of inventing a causal flow.
    if len(claims)>1 and kinds<={'property','condition'}:return 'takeaways'
    if kinds=={'definition'}:return 'definition'
    return 'explanation'


def inspect_design(deck):
    pages=[]
    for index,slide in enumerate(deck.slides):
        words=sum(len(text.split()) for text in slide.bullets)
        visual='lecture_with_teaching_example' if slide.teaching else 'matrix_dimensions' if slide.matrix and not slide.result_matrix else 'matrix_operation' if slide.matrix else 'formula' if slide.formula else 'text'
        issues=[]
        if slide.layout not in {'title','references'} and not slide.recap and visual=='text' and words<18:
            issues.append('Sparse source content: combine related assertions or add a separately cited teaching example')
        if slide.title.casefold().strip() in {'мысал','пример','example','түсіндірме','explanation'}:
            issues.append('Generic heading needs a specific subject')
        pages.append(dict(index=index,layout=slide.layout,visual=visual,words=words,
                          origin=slide.origin,issues=issues))
    return dict(status='needs_review' if any(p['issues'] for p in pages) else 'passed',
                pages=pages,limitation='Composition heuristics, not scientific or visual acceptance')

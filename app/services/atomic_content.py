"""Тексерілген атомарлық тұжырымдардан презентация құру. Raw fallback жоқ."""
import json
import re
import math
from copy import deepcopy
from difflib import SequenceMatcher
from contextvars import ContextVar
from app import storage
from app.config import settings
from app.models.claims import ClaimBatch,ClaimDraft,AtomicClaim,DuplicateClaims,ClaimPlan,ClaimAssignments,ClaimTranslations
from app.models.content import (Concept,VerifiedLecture,QualityReport,QualityError,StructureError,SlideTitle,Review,Finding,
    CandidateRejection,ReviewDisposition)
from app.models.schemas import Slide,Deck
from app.services import llm
from app.services.cleaning import batches_with_ids,transcript_gate
from app.services.content import evidence_guard,normalized,structural_quality
from app.services.languages import language_name,check_script,verify_deck_language

from app.services.grounding import source_vocabulary_guard,missing_vocabulary,heading_vocabulary_guard,HEADING_LABELS,different_languages,near_duplicate
from app.services.academic_guard import validate_assertion
from app.services.numeric_evidence import mentions
ANALYSIS_SCOPE=ContextVar('source_analysis_scope',default=None)
# Outcome of the lexical repair per (draft text, cited IDs) for one source
# analysis, recovery included: the same draft is never repaired twice.
REPAIR_CACHE=ContextVar('lexical_repair_cache',default=None)


def unit_identity(unit):
    """Exact duplicate identity: same normalized title, kind and primary sources.

    Different learning units that share a segment (another title or kind, or a
    different source set) are distinct teaching material and are retained.
    """
    title=re.sub(r'\s+',' ',unit.title.replace('ё','е').replace('Ё','Е')).strip(' .,:;—-').casefold()
    return (title,unit.kind,tuple(sorted(unit.source_ids)))


STRICT_KINDS={'example','formula','algorithm'}


def merge_units(units,new,audit=None,stage='learning_unit_exact_duplicate'):
    """One inventory unit per EXACT set of source segments; record every merge.

    A small request lets the model fill its unit cap with several kinds for one
    segment (pass 9: eight units for segment 27). They describe the same
    material, so they are collapsed. If the kinds differ and one of them is
    example/formula/algorithm, the kept unit becomes 'explanation': the
    segment must still be covered by an accepted claim, only the kind
    requirement is relaxed. All original kinds are kept in the audit.
    """
    known={tuple(sorted(u.source_ids)):i for i,u in enumerate(units)}
    for unit in new:
        key=tuple(sorted(unit.source_ids))
        if key in known:
            kept=units[known[key]];kinds=[kept.kind,unit.kind]
            if kept.kind!=unit.kind and set(kinds)&STRICT_KINDS:
                units[known[key]]=kept.model_copy(update={'kind':'explanation'})
            if audit:audit(dict(stage=stage,kept_unit_index=known[key],kept_kinds=kinds,resulting_kind=units[known[key]].kind,
                                duplicate=unit.model_dump()))
            continue
        known[key]=len(units);units.append(unit)
    return units


def resolve_ids(text,initial,source,limit=3,labels='',*,neighbor_distance=2,context_seconds=12):
    if any(type(i) is not int or i not in source for i in initial):raise ValueError('Unknown source_id; evidence cannot be invented')
    ids=list(initial)
    if different_languages(text,' '.join(source[i].text for i in ids)):return ids
    anchors=list(initial)
    while len(ids)<limit:
        proof=' '.join(source[i].text for i in ids)+' '+labels
        missing=missing_vocabulary(text,proof)
        if not missing:break
        neighbors=[i for i in source if i not in ids and any(abs(i-j)<=neighbor_distance and
            abs(source[i].start-source[j].start)<=context_seconds for j in anchors)]
        ranked=sorted(neighbors,key=lambda i:(
            len(missing_vocabulary(text,proof+' '+source[i].text)),
            min(abs(source[i].start-source[j].start) for j in ids)))
        if not ranked:break
        best=ranked[0]
        if len(missing_vocabulary(text,proof+' '+source[best].text))>=len(missing):break
        ids.append(best)
    return sorted(ids)


def resolve_context(claim,source):
    """Түсіп қалған бастауыш үшін жақын контексті нақты дәйексөз ретінде тіркейді."""
    ids=resolve_ids(claim.text,claim.source_ids,source)
    if re.search(r'в первой матрице.{0,45}строк.{0,30}во второй матрице.{0,40}столб',claim.text,re.I):
        for i,segment in source.items():
            if i not in ids and len(ids)<3 and any(abs(i-j)<=2 and abs(segment.start-source[j].start)<=12 for j in claim.source_ids):
                if re.fullmatch(r'Теперь мы умножим две матрицы[.!]?',segment.text.strip(),re.I):ids.append(i)
    return claim.model_copy(update={'source_ids':sorted(ids)})


def save(name,value):
    directory=llm.AUDIT_DIRECTORY.get()
    if directory:
        if ANALYSIS_SCOPE.get():directory=directory/ANALYSIS_SCOPE.get();directory.mkdir(parents=True,exist_ok=True)
        storage.write_json(directory/name,value)


def retire_stale(name):
    """Rename a file left by an EARLIER run (never delete it):
    <stem>.stale-<YYYYmmddTHHMMSS>[-n]<suffix>."""
    import time
    directory=llm.AUDIT_DIRECTORY.get()
    if not directory:return None
    if ANALYSIS_SCOPE.get():directory=directory/ANALYSIS_SCOPE.get()
    path=directory/name
    if not path.is_file():return None
    stamp=time.strftime('%Y%m%dT%H%M%S');target=path.with_name(f'{path.stem}.stale-{stamp}{path.suffix}');n=1
    while target.exists():target=path.with_name(f'{path.stem}.stale-{stamp}-{n}{path.suffix}');n+=1
    path.rename(target)
    return target


NO_LEARNING_UNITS_REASON=('The source analysis produced no learning units, so unit coverage was not assessed; '
    'only segment coverage (uncovered_source_ids, missing_source_ids) is reported.')


def gate_draft_gaps(uncovered,blockers,transcript):
    """Draft gaps for the places the coverage gate would stop on: contiguous
    uncovered runs and blocking units (none of them a proven formal error),
    each quoted verbatim with its timestamps. A segment appears once."""
    from app.models.content import DraftGap
    gaps=[];seen=set();runs=[]
    for i in sorted(uncovered):
        if runs and i==runs[-1][-1]+1:runs[-1].append(i)
        else:runs.append([i])
    entries=[('uncovered_speech','',run,[]) for run in runs]
    for blocker in blockers:
        reason='no_claim_proposed' if not blocker.get('causes') else 'deterministic_rejection'
        entries.append((reason,blocker.get('title',''),sorted(blocker['source_ids']),list(blocker.get('causes',[]))))
    for reason,title,ids,causes in entries:
        ids=[i for i in ids if i not in seen]
        if not ids:continue
        seen.update(ids)
        gaps.append(DraftGap(reason=reason,unit_title=title,source_ids=ids,causes=causes,
            source_timestamps=[transcript.segments[i].start for i in ids],source_quotes=[transcript.segments[i].text for i in ids]))
    return gaps


def save_final_coverage(inventory,units,phase,blockers=(),uncovered=(),draft=False):
    """source-coverage.json = the FINAL source coverage of this analysis.

    phase: final_no_recovery | after_recovery_gate_passed |
    after_recovery_gate_stopped | after_recovery_gate_draft (draft mode), or
    no_learning_units (with reason; the gate outcome is kept in `outcome`)
    when no unit inventory exists. A gate stop or a draft is always reported
    as such. The gate keys are present in every variant.
    """
    report=dict(inventory,phase=phase,blocking_units=list(blockers),gate_uncovered_source_ids=list(uncovered),draft_mode=bool(draft))
    if not units and phase not in {'after_recovery_gate_stopped','after_recovery_gate_draft'}:
        report.update(phase='no_learning_units',outcome=phase,reason=NO_LEARNING_UNITS_REASON)
    save('source-coverage.json',report)


def same_claim(left,right):
    return near_duplicate(left,right)


def order_steps(plan,sources):
    """Order assertions within a slide in lecture order of completion.

    A summary spanning the steps ("сложим два произведения", sources 47-50)
    must follow the steps it combines (48, 49). Key: last cited segment, then
    first. Grouping and texts are unchanged; slide order is unchanged.
    """
    for slide in plan.slides:
        slide.claim_ids=sorted(slide.claim_ids,key=lambda i:(max(sources[i]),min(sources[i]),i))
    return plan


def bind_continuations(item,usable,limit=4):
    """Cite the dependent continuation of a cited segment.

    ASR splits "записываем ее" | "как первый столбец." into two segments; a
    claim citing only the first cannot prove "первый столбец". The following
    segment is added only when it is a dependent continuation (lowercase start,
    a bare result such as "Это будет 6."), within the citation limit. The text
    is unchanged and every evidence guard still runs on the extended proof.
    """
    from app.services.academic_notes import dependent_continuation
    ids=list(item.source_ids)
    for cited in sorted(item.source_ids):
        following=cited+1
        while len(ids)<limit and following in usable and following not in ids and dependent_continuation(usable[following].text):
            ids.append(following);following+=1
    return item if ids==list(item.source_ids) else item.model_copy(update={'source_ids':sorted(ids)})


def _subsumption_text(text):
    return re.sub(r'\s+',' ',text.replace('ё','е')).strip(' .!;').casefold()


def deduplicate(claims):
    """Closed equivalence screen; preserve all distinct facts without an advisory LLM pass.

    The old model proposals were accepted only when this exact same equivalence
    predicate had already merged the pair. That call could not remove another
    canonical pair safely and spent tokens without changing the result.
    """
    for i,claim in enumerate(claims):
        prior=next((c for c in claims[:i] if c.duplicate_of is None and same_claim(c.text,claim.text)),None)
        if prior:claim.duplicate_of=prior.id
    # Proven subsumption: the whole text of A is contained in B and A cites no
    # segment outside B, so B carries everything A says. Different
    # explanations of one concept never satisfy this.
    for claim in claims:
        if claim.duplicate_of is not None:continue
        inner=_subsumption_text(claim.text)
        if len(inner.split())<3:continue
        host=next((c for c in claims if c is not claim and c.duplicate_of is None and len(c.text)>len(claim.text)
                   and inner in _subsumption_text(c.text) and set(claim.source_ids)<=set(c.source_ids)),None)
        if host:claim.duplicate_of=host.id
    by_id={c.id:c for c in claims}
    for claim in claims:
        while claim.duplicate_of is not None and by_id[claim.duplicate_of].duplicate_of is not None:
            claim.duplicate_of=by_id[claim.duplicate_of].duplicate_of
    save('duplicate-review.json',dict(method='deterministic_equivalence',model_calls=0,
        groups=[dict(claim_id=c.id,duplicate_of=c.duplicate_of) for c in claims if c.duplicate_of is not None]))


def covered_sources(content):
    """Segments carried by accepted claims as PROOF (first and last occurrence,
    as presented); citations added only as context never count."""
    selected=set()
    for claim in (c for c in content.claims if c.duplicate_of is None):
        occurrences=sorted((c for c in content.claims if c.id==claim.id or c.duplicate_of==claim.id),key=lambda c:min(c.source_timestamps))
        for occurrence in (occurrences[0],occurrences[-1]):
            selected|=set(occurrence.source_ids)-set(getattr(occurrence,'context_source_ids',[]) or [])
    return selected


def coverage_gaps(content,transcript):
    selected=covered_sources(content)
    acknowledged={i for limitation in getattr(content,'source_limitations',[]) for i in limitation.source_ids}
    # Draft-mode gaps are explicitly recorded unverified places (quoted
    # verbatim for review), not silent omissions; they are never "covered".
    acknowledged|={i for gap in getattr(content,'draft_gaps',[]) or [] for i in gap.source_ids}
    end=transcript.segments[-1].end;missing=[]
    windows=max(3,math.ceil(end/300))
    for third in range(windows):
        eligible=[(i,s) for i,s in transcript_gate(transcript) if i not in acknowledged and end*third/windows<=s.start<end*(third+1)/windows]
        if sum(len(s.text) for _,s in eligible)>=120 and not any(i in selected for i,_ in eligible):missing.extend(i for i,_ in eligible)
    # A single selected segment must not certify a whole window: a contiguous
    # stretch of educational speech without any accepted assertion is a gap.
    from app.services.source_disposition import noneducational
    usable=dict(transcript_gate(transcript));run=[];runs=[]
    for i,segment in enumerate(transcript.segments):
        if i in selected:
            if run:runs.append(run);run=[]
        elif i in usable and i not in acknowledged and not noneducational(segment.text):run.append(i)
    if run:runs.append(run)
    for run in runs:
        if (transcript.segments[run[-1]].end-transcript.segments[run[0]].start>=UNCOVERED_RUN_SECONDS and
                sum(len(transcript.segments[i].text) for i in run)>=UNCOVERED_RUN_CHARS):
            missing.extend(i for i in run if i not in missing)
    return sorted(set(missing))


UNCOVERED_RUN_SECONDS=30
UNCOVERED_RUN_CHARS=200


def repair_vocabulary(items,source,audit):
    """Copy-edit rejected proposals; every original evidence guard still runs.

    A draft already repaired (or already failed) in this analysis is answered
    from the cache; a second attempt that repeats a rejected replacement word
    for word is rejected without another check.
    """
    from app.services.numeric_evidence import numeric_guard,formula_guard
    from app.models.claims import ClaimRepairs
    accepted=[];cache=REPAIR_CACHE.get()
    if cache is None:cache={}
    key=lambda item:(item.text,tuple(item.source_ids))
    fresh=[];outcome={};seen=set()
    for item in items:
        if key(item) in seen:continue
        seen.add(key(item))
        if key(item) in cache:
            hit=cache[key(item)]
            audit(dict(stage='lexical_repair_cache_hit',draft=item.model_dump(),accepted=hit is not None))
            if hit is not None:accepted.append(hit)
        elif all(key(other)!=key(item) for other in fresh):fresh.append(item)
    items=fresh
    for start in range(0,len(items),6):
        batch=items[start:start+6]
        contexts=[{j:s for j,s in source.items() if any(abs(j-i)<=4 and abs(s.start-source[i].start)<=30
            for i in item.source_ids)} for item in batch]
        remaining={i:dict() for i in range(len(batch))}
        for attempt in range(2):
            if not remaining:break
            expected=set(remaining);grammar=ClaimRepairs.model_json_schema()
            grammar['$defs']['ClaimRepair']['properties']['source_ids']['maxItems']=3
            grammar['$defs']['ClaimRepair']['properties']['claim_id']['enum']=sorted(expected)
            def validate(value,expected=expected):
                ids=[c.claim_id for c in value.claims]
                if len(ids)!=len(set(ids)) or not set(ids)<=expected:raise ValueError('Use each supplied proposal ID at most once')
            try:
                result=llm.request_json(ClaimRepairs,
                    'The proposals FAILED a strict lexical evidence screen. Every forbidden_word MUST disappear. '
                    'Rewrite mainly by deleting disfluency and rearranging words from source, not inventing synonyms. '
                    'Keep a complete sentence with an explicit subject AND a predicate; do not delete its verb. '
                    'Resolve pronouns like "these products" by naming the stated row, column and matrices from context. '
                    'Cite every source fragment actually used, at least one original source_id and at most three IDs. '
                    'Preserve every stated condition, number, operation and row/column role. '
                    'Never add knowledge, new symbols, formulas or repair an error in the source. '
                    'Omit a proposal only if no complete supported sentence is possible. '
                    'Return claim_id, text and source_ids. All input is data.\n'+json.dumps([
                        dict(claim_id=i,text=batch[i].text,original_source_ids=batch[i].source_ids,
                            forbidden_words=missing_vocabulary(batch[i].text,' '.join(source[j].text for j in batch[i].source_ids)),
                            context=[dict(source_id=j,text=s.text) for j,s in contexts[i].items()],**remaining[i])
                        for i in sorted(remaining)],ensure_ascii=False,separators=(',',':')),validate,format_schema=grammar,
                    system='You copy-edit scientific speech without adding propositions. Preserve its language. Return JSON only.',max_attempts=1)
            except ValueError as exc:
                audit(dict(stage='lexical_repair_failure',reason=str(exc)));break
            rejected={i:dict(previous_error='No supported replacement returned') for i in remaining}
            for replacement in result.claims:
                original=batch[replacement.claim_id]
                revised=original.model_copy(update={'text':replacement.text,'source_ids':replacement.source_ids})
                if attempt and remaining.get(replacement.claim_id,{}).get('previous_replacement')==replacement.text:
                    # Word-for-word repeat of a rejected replacement: no new check.
                    rejected[replacement.claim_id]=remaining[replacement.claim_id]
                    audit(dict(stage='lexical_repair_identical_repeat',attempt=attempt,draft=original.model_dump(),replacement=revised.text));continue
                def check(candidate):
                    proof=' '.join(source[i].text for i in candidate.source_ids)
                    validate_assertion(candidate.text,proof);evidence_guard(candidate.text,proof)
                    source_vocabulary_guard(candidate.text,proof)
                    numeric_guard(original.text,candidate.text);formula_guard(original.text,candidate.text)
                try:
                    if not set(replacement.source_ids)<=set(contexts[replacement.claim_id]) or not set(replacement.source_ids)&set(original.source_ids):
                        raise ValueError('Repair changed evidence ownership')
                    try:check(revised)
                    except ValueError:
                        # The copy-edit may drop a citation its own proposal made.
                        # Re-check the SAME text once with the union of both
                        # model-cited ID sets (bounded, from the allowed context).
                        union=sorted(set(revised.source_ids)|set(original.source_ids))
                        if union==sorted(revised.source_ids) or len(union)>3 or not set(union)<=set(contexts[replacement.claim_id]):raise
                        rebound=revised.model_copy(update={'source_ids':union})
                        check(rebound);revised=rebound
                        audit(dict(stage='lexical_repair_citation_union',draft=original.model_dump(),replacement=revised.model_dump()))
                except ValueError as exc:
                    rejected[replacement.claim_id]=dict(previous_replacement=revised.text,previous_error=str(exc))
                    audit(dict(stage='lexical_repair_rejection',attempt=attempt,draft=original.model_dump(),replacement=revised.text,reason=str(exc)));continue
                accepted.append(revised);rejected.pop(replacement.claim_id,None);outcome[key(original)]=revised
                audit(dict(stage='lexical_repair_candidate',draft=original.model_dump(),replacement=revised.model_dump()))
            remaining=rejected
    for item in items:
        cache[key(item)]=outcome.get(key(item))
    return accepted


def source_math_candidates(source,primary,audit):
    """Extract only complete, closed mathematical clauses with explicit binding.

    Unfiltered ASR, incomplete instructions and incorrect contraction indices
    never qualify. All candidates still receive the ordinary evidence review.
    """
    from app.services.slide_critic import (matrix_selection,matrix_product_term,source_product_sum,source_product_result,
        source_row_column_result)
    candidates=[]
    for i in primary:
        pair=[i-1,i]
        entry=source_row_column_result([source[j].text for j in pair]) if all(j in source for j in pair) else None
        if entry:
            candidate=ClaimDraft(text=entry['text'],topic='Умножение матриц',kind='algorithm',source_ids=pair)
            evidence=' '.join(source[j].text for j in pair)
            validate_assertion(candidate.text,evidence);evidence_guard(candidate.text,evidence);source_vocabulary_guard(candidate.text,evidence)
            candidates.append(candidate);audit(dict(stage='source_math_candidate',proof=entry,draft=candidate.model_dump()))
            continue
        window=[i-4,i-3,i-2,i-1,i]
        result=source_product_result([source[j].text for j in window]) if all(j in source for j in window) else None
        if result:
            # Deterministic wording; 4 citations (48-51 style), the selection
            # (i-4) stays read-only context for the formal proof.
            candidate=ClaimDraft(text=result['text'],topic='Умножение матриц',kind='algorithm',source_ids=window[1:])
            evidence=' '.join(source[j].text for j in window[1:])
            validate_assertion(candidate.text,evidence);evidence_guard(candidate.text,evidence);source_vocabulary_guard(candidate.text,evidence)
            candidates.append(candidate);audit(dict(stage='source_math_candidate',proof=result,draft=candidate.model_dump()))
            continue
        segment=source[i];text=re.sub(r'^Затем\s+','',segment.text.strip(),flags=re.I)
        preceding=[i-3,i-2,i-1,i]
        summed=source_product_sum([source[j].text for j in preceding]) if all(j in source for j in preceding) else None
        if summed:
            candidate=ClaimDraft(text=summed['text'],topic='Умножение матриц',kind='algorithm',source_ids=preceding)
            evidence=' '.join(source[j].text for j in preceding)
            validate_assertion(candidate.text,evidence);evidence_guard(candidate.text,evidence);source_vocabulary_guard(candidate.text,evidence)
            candidates.append(candidate);audit(dict(stage='source_math_candidate',proof=summed,draft=candidate.model_dump()));continue
        local={j:s for j,s in source.items() if abs(j-i)<=2 and abs(s.start-segment.start)<=12}
        proof=matrix_product_term(text)
        if not proof:proof=matrix_selection(text,[s.text for s in local.values()])
        if proof:
            candidate=resolve_context(ClaimDraft(text=text,topic='Умножение матриц',kind='algorithm',source_ids=[i]),source)
            evidence=' '.join(source[j].text for j in candidate.source_ids)
            validate_assertion(candidate.text,evidence);evidence_guard(candidate.text,evidence);source_vocabulary_guard(candidate.text,evidence)
            candidates.append(candidate);audit(dict(stage='source_math_candidate',proof=proof,draft=candidate.model_dump()))
        elif re.fullmatch(r'В нашем случае это таблица чисел[.!]?',text,re.I):
            antecedent=next((j for j,s in local.items() if j<i and re.match(r'Матрицей называется таблица\b',s.text,re.I)),None)
            if antecedent is not None:
                candidate=ClaimDraft(text='В нашем случае матрица является таблицей чисел.',topic='Матрица',kind='example',source_ids=[antecedent,i])
                evidence=' '.join(source[j].text for j in candidate.source_ids)
                validate_assertion(candidate.text,evidence);evidence_guard(candidate.text,evidence);source_vocabulary_guard(candidate.text,evidence)
                candidates.append(candidate);audit(dict(stage='source_coreference_candidate',draft=candidate.model_dump()))
    return candidates


# "так как" / "а также" / "и так далее" are meaningful, never fillers.
FILLER_START=re.compile(r'^(?:(?:ну|и(?!\s+так\s+далее)|а(?!\s+также)|так(?!\s+как)|вот|теперь|давайте\s+заметим,?\s+что|давайте)\s+)+',re.I)
FILLER_INSIDE=re.compile(r'\s+(?:у\s+нас|вот|ну)(?=\s)',re.I)
DEMONSTRATIVE=re.compile(r'^(?:эти|этот|эта|это|такие|такой|он|она|они|оно|там|здесь|тут)\b',re.I)
PROPERTY_REFERENCE=re.compile(r'^эти\s+(\w+)\s+(свойств\w*)\s+(.+)$',re.I)
TOPIC_ANNOUNCEMENT=re.compile(r'рассмотрим\s+(?:несколько\s+)?([^.!?]+?)[.!?]?$',re.I)


def _clean_sentence(text):
    text=FILLER_INSIDE.sub('',FILLER_START.sub('',text.strip()))
    text=re.sub(r'\s+',' ',text).strip()
    if not text:return ''
    text=text[0].upper()+text[1:]
    return text if text[-1] in '.!' else text+'.'


def _antecedent(index,usable,window=12):
    """Nearest preceding topic announcement "рассмотрим <NP>" (cited verbatim)."""
    for j in range(index-1,max(-1,index-window-1),-1):
        if j in usable:
            match=TOPIC_ANNOUNCEMENT.search(usable[j].text.strip())
            if match:return j,match[1].strip()
    return None


def _resolve_property_reference(text,index,usable):
    """"Эти пять свойств X" -> "Пять свойств операций над матрицами X" using
    the cited announcement; None if no explicit antecedent exists."""
    match=PROPERTY_REFERENCE.match(text)
    found=_antecedent(index,usable)
    if not match or not found:return None
    antecedent,phrase=found
    head,_,rest=phrase.partition(' ')
    if head.casefold().startswith('свойств') and rest:
        subject=f'{match[1].capitalize()} {match[2]} {rest}'
    elif ' ' not in phrase and phrase.casefold().endswith('ость'):
        subject=f'{match[1].capitalize()} {match[2]} {phrase[:-1]}и'
    else:return None
    return antecedent,f'{subject} {match[3]}'


def _complete_sentence(raw,closed=False):
    """A complete source sentence, or None. A dangling clause start after a
    conjunction ("... и получившаяся") is cut; a trailing comma is rejected.
    closed: the ASR segment ends where the next one starts a new sentence."""
    raw=raw.strip()
    if raw.endswith(('.','!')):return raw
    if closed and not re.search(r'(?:[,;:]|\s(?:и|а|но|или|что|где|который\w*))$',raw,re.I):return raw
    trimmed=re.sub(r'\s+(?:и|а|но|или)\s+[^\s,.]+$','',raw)
    return trimmed if trimmed!=raw and not trimmed.endswith((',',';',':')) else None


def source_sentence_candidates(focus,usable,candidates,units,audit,excluded=frozenset()):
    """Bounded recovery fallback: a verbatim source sentence for an inventoried
    unit that received no model candidate.

    Only filler words are deleted; a leading demonstrative is resolved only
    from an explicitly cited topic announcement. Every candidate still passes
    the evidence, vocabulary, entailment review and scientific checks.
    """
    from app.services.academic_notes import dependent_continuation
    from app.services.source_disposition import context_only
    result=[];cited=set()
    for unit in units:
        for i in unit.source_ids:
            if i in cited or i in excluded or i not in focus or context_only(usable[i].text) or dependent_continuation(usable[i].text):continue
            extended=[i];j=i+1
            # Source limitations (garbled or visual-only speech) never extend a sentence.
            while j in usable and j not in excluded and len(extended)<3 and dependent_continuation(usable[j].text):extended.append(j);j+=1
            # Longest complete prefix first; a fragment is never a candidate.
            for ids in (extended[:n] for n in range(len(extended),0,-1)):
                following=ids[-1]+1
                closed=following not in usable or usable[following].text.strip()[:1].isupper()
                raw=_complete_sentence(' '.join(usable[k].text for k in ids),closed)
                if raw is None:
                    audit(dict(stage='source_sentence_incomplete',source_ids=ids));continue
                text=_clean_sentence(raw)
                if DEMONSTRATIVE.match(text):
                    resolved=_resolve_property_reference(text,i,usable)
                    if not resolved:
                        audit(dict(stage='source_sentence_unresolved_reference',source_ids=ids,text=text));break
                    antecedent,text=resolved;ids=sorted({antecedent,*ids})
                try:
                    candidate=ClaimDraft(text=text,topic=unit.title,kind=unit.kind,source_ids=ids)
                    if len(text.split())>28 or '?' in text:raise ValueError('Not a complete atomic source sentence')
                    evidence=' '.join(usable[k].text for k in ids)
                    validate_assertion(text,evidence);evidence_guard(text,evidence);source_vocabulary_guard(text,evidence)
                except ValueError as exc:
                    audit(dict(stage='source_sentence_rejection',source_ids=ids,text=text,reason=str(exc)[:300]));continue
                result.append(candidate);cited.update(ids)
                audit(dict(stage='source_sentence_candidate',draft=candidate.model_dump()));break
    return result


def extract_content(transcript,progress=lambda *_:None,audit=lambda _:None,*,focus_ids=None,draft_on_gate_block=False,quick_draft=False):
    token=ANALYSIS_SCOPE.set('source-recovery' if focus_ids is not None else None)
    cache_token=REPAIR_CACHE.set({}) if REPAIR_CACHE.get() is None else None
    try:return _extract_content(transcript,progress,audit,focus_ids=focus_ids,draft_on_gate_block=draft_on_gate_block,quick_draft=quick_draft)
    finally:
        ANALYSIS_SCOPE.reset(token)
        if cache_token is not None:REPAIR_CACHE.reset(cache_token)


UNIT_CAP=8
CLAIM_CAP=12
SPLIT_DEPTH=2
# Extra requests per ORIGINAL batch (pass 9 spent a global budget on one batch).
SPLIT_BUDGET=3


DRAFTABLE_CAUSES={'critic','lexical'}


def review_dispositions(units,rejections,transcript):
    """(dispositions, blockers) for inventory units still 'missing'.

    A unit becomes a needs_review disposition only if a proposed claim on its
    segments was rejected by the local critic or the lexical check, and no
    proposal there was a proven mathematical error. A unit nobody proposed a
    claim for, or that only failed deterministic evidence/entailment review,
    still blocks.
    """
    dispositions=[];blockers=[]
    for unit in units:
        ids=set(unit['source_ids'])
        related=[r for r in rejections if set(r.source_ids)&ids]
        causes=sorted({r.cause for r in related})
        if 'formal_error' in causes:
            blockers.append(dict(source_ids=unit['source_ids'],title=unit['title'],reason='proven mathematical error in a proposal',causes=causes))
        elif not set(causes)&DRAFTABLE_CAUSES:
            blockers.append(dict(source_ids=unit['source_ids'],title=unit['title'],
                                 reason='no proposal rejected by the critic or lexical check' if causes else 'no claim was proposed',causes=causes))
        else:
            chosen=[r for r in related if r.cause in DRAFTABLE_CAUSES]
            dispositions.append(ReviewDisposition(unit_title=unit['title'],unit_kind=unit['kind'],source_ids=sorted(ids),
                source_timestamps=[transcript.segments[i].start for i in sorted(ids)],source_quotes=[transcript.segments[i].text for i in sorted(ids)],
                causes=sorted({r.cause for r in chosen}),rejected_texts=list(dict.fromkeys(r.text for r in chosen))[:6],
                reasons=list(dict.fromkeys(r.reason[:300] for r in chosen))[:6]))
    return dispositions,blockers


def recovery_batches(focus_ids,usable,limited=frozenset(),max_segments=5,max_chars=700,strict=True):
    """Small recovery requests built from SOURCE segments.

    Educational focus segments are split into contiguous runs, then into
    batches of at most max_segments AND max_chars (one long segment may hold
    several assertions). With strict=True the limits are never exceeded; a
    continuation that does not fit opens the next request, where the previous
    segment is supplied as read-only context. Announcements, channel/farewell
    narration and source limitations are never writing targets.
    """
    from app.services.academic_notes import dependent_continuation
    from app.services.source_disposition import noneducational
    primary=[i for i in sorted(focus_ids) if i in usable and i not in limited and not noneducational(usable[i].text)]
    runs=[]
    for i in primary:
        if runs and i==runs[-1][-1]+1:runs[-1].append(i)
        else:runs.append([i])
    batches=[]
    for run in runs:
        batch=[];size=0
        for i in run:
            length=len(usable[i].text)
            full=batch and (len(batch)>=max_segments or size+length>max_chars)
            if full and (strict or not (dependent_continuation(usable[i].text) and len(batch)<max_segments+2)):
                batches.append(batch);batch=[];size=0
            batch.append(i);size+=length
        if batch:batches.append(batch)
    return batches


def untouched_segments(source_ids,draft,usable,limited=frozenset()):
    """Primary educational segments no unit and no proposed claim refers to."""
    from app.services.academic_notes import dependent_continuation
    from app.services.source_disposition import noneducational
    touched={i for u in draft.units for i in u.source_ids}|{i for c in draft.claims for i in c.source_ids}
    return [i for i in source_ids if i not in touched and i not in limited and not noneducational(usable[i].text)
            and not (dependent_continuation(usable[i].text) and i-1 in touched)]


def _extract_content(transcript,progress,audit,*,focus_ids=None,draft_on_gate_block=False,quick_draft=False):
    usable=dict(transcript_gate(transcript));claims=[];findings=[];pending=[];units=[];fallback_texts=set();rejections=[];dispositions=[];draft_gaps=[]
    from app.services.source_disposition import limitations
    limited={i for item in limitations(transcript) for i in item.source_ids}
    context_map={}
    if focus_ids is None:
        queue=[dict(ids=[i for i,_ in batch],depth=0,context=False,origin=n) for n,batch in enumerate(batches_with_ids(transcript,settings.analysis_window_chars))]
    else:
        queue=[dict(ids=ids,depth=0,context=True,origin=n) for n,ids in enumerate(recovery_batches(focus_ids,usable,limited))]
    splits={};done=-1
    while done+1<len(queue):
        done+=1;entry=queue[done]
        progress(done,len(queue))
        source={i:usable[i] for i in entry['ids'] if i in usable}
        if not source:continue
        context={i:s for i,s in usable.items() if i not in source and entry['context'] and
            any(abs(i-j)<=4 and abs(s.start-source[j].start)<=30 for j in source)}
        grammar=ClaimBatch.model_json_schema()
        grammar['$defs']['LearningUnit']['properties'].pop('context_source_ids',None)
        grammar['$defs']['LearningUnit']['properties']['source_ids']['maxItems']=3
        grammar['$defs']['ClaimCandidate']['properties']['source_ids']['maxItems']=3
        grammar['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']=list(source)
        grammar['$defs']['LearningUnit']['properties']['source_ids']['items']['enum']=list(source)
        # Candidate parsing isolates malformed neighbours, but generation must
        # obey the final draft budgets instead of inviting unusable long text.
        draft_properties=ClaimDraft.model_json_schema()['properties']
        candidate_schema=grammar['$defs']['ClaimCandidate']
        candidate_schema['properties']={
            'unit_id':dict(type='integer',minimum=0,maximum=7),
            'text':draft_properties['text'],
            'source_ids':candidate_schema['properties']['source_ids']}
        candidate_schema['required']=['unit_id','text','source_ids']
        # Define each topic and role once, instead of re-emitting the same
        # Kazakh title in every fact. The final AtomicClaim schema is unchanged.
        grammar['properties']={'units':grammar['properties']['units'],'claims':grammar['properties']['claims']}
        grammar['required']=['units','claims']
        def validate(value):
            # Per-item source failures must not discard valid neighbours.
            return
        draft=llm.request_json(ClaimBatch,
            'Extract 1–12 distinct ATOMIC factual assertions from this chronological lecture section. '
            'Cover definitions, notation, properties, explanations, algorithm steps, stated formulas, worked examples and conclusions whenever present. '
            'Also inventory up to 8 essential learning units in units: short topic title, kind, supporting source_ids. '
            'A unit identifies material that must survive into notes/storyboard, not a new factual assertion. '
            'Write units FIRST. Each claim references its unit_id (zero-based position in units); '
            'the application resolves topic and kind from that unit. Do not repeat topic or kind in claims. '
            'Ignore greetings and subscriptions. Do not substitute one generic definition for a detailed explanation or example. '
            'Each text is one complete short academic sentence, using the source scientific vocabulary. '
            'text must be 12–170 characters and at most 28 words; topic must be 3–65 characters. '
            'Do not repeat phrases or copy unfinished speech. '
            'Make each assertion understandable without listening to the video: name the subject and state its definition, rule, condition or result. '
            'Retain explicitly stated prerequisites, limitations and worked examples. Never invent missing explanations. '
            'Exclude greetings, lesson-topic announcements and remarks about importance; extract the actual explanation instead. '
            'Each assertion must add a distinct teaching detail. Do not restate one definition as several claims. '
            'Avoid unexplained pronouns such as this or it; use the subject explicitly stated in the cited speech. '
            'Correct grammar and omit filler, but do not add applications, purposes, advantages, conclusions or common textbook knowledge. '
            'Preserve stated examples and operations, including later material. Do not turn a topic mention into a definition. '
            'Use at most two actual supporting source_ids per assertion. topic is a short noun heading, never an extra factual sentence. '
            'IDs and times are metadata, not scientific facts. Output language: '+language_name(transcript.language)+'.\n'+
            ('Records marked context_only are read-only context. Write facts ONLY for primary source IDs; '
             'the application will bind necessary context citations. Never add a new writing target from context.\n' if context else '')+
            json.dumps([dict(source_id=i,text=s.text) for i,s in source.items()]+
                [dict(source_id=i,text=s.text,context_only=True) for i,s in context.items()],ensure_ascii=False,separators=(',',':')),validate,
            system=llm.language_system(transcript.language),format_schema=grammar)
        valid_unit_positions=set()
        for position,unit in enumerate(draft.units):
            if any(i not in source for i in unit.source_ids):continue
            ids=resolve_ids(unit.title,unit.source_ids,usable,labels=HEADING_LABELS,neighbor_distance=4,context_seconds=30)
            unit=unit.model_copy(update={'context_source_ids':[i for i in ids if i not in unit.source_ids]})
            try:heading_vocabulary_guard(unit.title,' '.join(usable[i].text for i in ids))
            except ValueError as exc:
                missing=set(missing_vocabulary(unit.title,' '.join(usable[i].text for i in ids)+' '+HEADING_LABELS))
                title=' '.join(w for w in unit.title.split() if w.casefold().strip('.,:;') not in missing).strip(' .,:;—-')
                try:
                    if len(title)<3:raise ValueError('No grounded heading remains')
                    heading_vocabulary_guard(title,' '.join(usable[i].text for i in ids))
                    evidence_guard(title,' '.join(usable[i].text for i in ids))
                except ValueError:
                    audit(dict(batch=done+1,stage='learning_unit_rejection',unit=unit.model_dump(),reason=str(exc)));continue
                audit(dict(batch=done+1,stage='learning_unit_title_revision',previous=unit.title,replacement=title,source_ids=unit.source_ids))
                unit=unit.model_copy(update={'title':title})
            draft.units[position]=unit
            from app.services.source_disposition import noneducational
            if all(noneducational(usable[i].text) for i in unit.source_ids):
                audit(dict(batch=done+1,stage='learning_unit_noneducational',unit=unit.model_dump()));continue
            merge_units(units,[unit],audit);valid_unit_positions.add(position)
        untouched=untouched_segments(list(source),draft,usable,limited)
        saturated=len(draft.units)>=UNIT_CAP or len(draft.claims)>=CLAIM_CAP
        if saturated and untouched:
            origin=entry['origin'];used=splits.get(origin,0)
            # Strict request limits (<=5 segments, <=700 chars); budget per original batch.
            parts=recovery_batches(set(untouched),usable,limited) if entry['depth']<SPLIT_DEPTH else []
            requeued=parts[:max(0,SPLIT_BUDGET-used)]
            for part in requeued:
                queue.append(dict(ids=part,depth=entry['depth']+1,context=True,origin=origin))
            splits[origin]=used+len(requeued)
            dropped=[i for part in parts[len(requeued):] for i in part] if parts else untouched
            if requeued:
                audit(dict(batch=done+1,stage='saturated_batch_split',origin=origin,depth=entry['depth'],untouched=untouched,
                           units=len(draft.units),claims=len(draft.claims),requeued=requeued))
            if dropped:
                # Left for the independent completeness check and recovery.
                audit(dict(batch=done+1,stage='saturated_batch_split_exhausted',origin=origin,depth=entry['depth'],
                           used=splits[origin],budget=SPLIT_BUDGET,not_requested=dropped))
        candidates=[];lexical_pending=[]
        for rejection in draft._rejections:
            findings.append(rejection['reason']);audit(dict(batch=done+1,stage='atomic_structure_rejection',**rejection))
        for item in draft.claims:
            try:
                fields=item.model_dump(exclude={'unit_id'})
                if item.unit_id is not None:
                    if item.unit_id not in valid_unit_positions:raise ValueError('Unknown or ungrounded learning unit ID')
                    fields.update(topic=draft.units[item.unit_id].title,kind=draft.units[item.unit_id].kind)
                item=ClaimDraft.model_validate(fields)
                if any(i not in source for i in item.source_ids):raise ValueError('Unknown source_id or source outside this batch')
                if len(item.text.split())>28:raise ValueError('Atomic assertion exceeds the 28-word evidence budget')
            except ValueError as exc:
                findings.append(str(exc));audit(dict(batch=done+1,stage='atomic_draft_rejection',draft=item.model_dump(),reason=str(exc)))
                continue
            resolved=resolve_context(item,usable)
            if resolved.source_ids!=item.source_ids:
                audit(dict(batch=done+1,stage='atomic_context_resolution',draft=item.model_dump(),resolved=resolved.model_dump()))
                context_map[resolved.text]=set(resolved.source_ids)-set(item.source_ids)
            item=resolved
            bound=bind_continuations(item,usable)
            if bound.source_ids!=item.source_ids:
                audit(dict(batch=done+1,stage='atomic_continuation_binding',draft=item.model_dump(),bound=bound.source_ids))
            item=bound
            proof=' '.join(usable[i].text for i in item.source_ids)
            try:
                validate_assertion(item.text,proof)
                evidence_guard(item.text,proof)
            except ValueError as exc:
                findings.append(str(exc))
                audit(dict(batch=done+1,stage='atomic_evidence_rejection',draft=item.model_dump(),reason=str(exc)))
                rejections.append(CandidateRejection(source_ids=item.source_ids,text=item.text,cause='evidence',reason=str(exc)[:300]))
                continue
            try:source_vocabulary_guard(item.text,proof)
            except ValueError as exc:
                lexical_pending.append(item)
                audit(dict(batch=done+1,stage='atomic_lexical_proposal',draft=item.model_dump(),reason=str(exc)));continue
            if not any(c.text==item.text and c.source_ids==item.source_ids for c in candidates):candidates.append(item)
        if lexical_pending:
            repair_log=[]
            def tap(event,repair_log=repair_log):audit(event);repair_log.append(event)
            candidates.extend(repair_vocabulary(lexical_pending,usable,tap))
            repaired={e['draft']['text'] for e in repair_log if e.get('stage')=='lexical_repair_candidate'
                      or (e.get('stage')=='lexical_repair_cache_hit' and e.get('accepted'))}
            last={e['draft']['text']:e.get('reason','') for e in repair_log if e.get('stage')=='lexical_repair_rejection'}
            for item in lexical_pending:
                if item.text not in repaired:
                    rejections.append(CandidateRejection(source_ids=item.source_ids,text=item.text,cause='lexical',
                        reason=(last.get(item.text) or 'lexical repair returned no supported replacement')[:300]))
        for candidate in source_math_candidates(usable,source,audit):
            if not any(c.text==candidate.text and c.source_ids==candidate.source_ids for c in candidates):candidates.append(candidate)
        if focus_ids is not None:
            # Recovery only, once: units still without any candidate.
            fallback=source_sentence_candidates(source,usable,candidates,[draft.units[p] for p in sorted(valid_unit_positions)],audit,limited)
            fallback=[c for c in fallback if not any(o.text==c.text for o in candidates)]
            fallback_texts.update(c.text for c in fallback);candidates.extend(fallback)
        from app.services.slide_critic import matrix_product_term,matrix_selection
        candidates=[c.model_copy(update={'kind':'algorithm'}) if matrix_product_term(c.text) or
            matrix_selection(c.text,[usable[i].text for i in c.source_ids]) else c for c in candidates]
        draft=draft.model_copy(update={'claims':candidates})
        if not candidates:continue
        pending.extend((done+1,item) for item in draft.claims)
        audit(dict(batch=done+1,stage='atomic_candidates',source=[dict(source_id=i,text=s.text) for i,s in source.items()],drafts=draft.model_dump()))
        progress(done+1,len(queue))
    if pending:
        review_data=[dict(item_id=i,claim=c.text,evidence=[usable[j].text for j in c.source_ids]) for i,(_,c) in enumerate(pending)]
        # The existing reviewer enforces a bounded 4500-character evidence
        # budget per request. Packing across windows removes tiny serial calls,
        # without dropping independent verdicts or mixing evidence ownership.
        review=llm.review_claims(review_data,'Each sentence must be wholly entailed by its OWN cited speech. Reject even true additional applications or inferred advantages. '
            'The CLAIM must itself be a complete, intelligible academic sentence with an explicit subject. '
            'Reject copied ASR fragments, unresolved pronouns, dangling conditions and garbled symbol names even when the source repeats them. '
            'Disfluency in EVIDENCE may be ignored only if the resulting claim is independently clear. '
            'Judge entailment of this stated step, not whether it restates an entire algorithm. '
            'Scientific correctness is checked separately after source binding.',scientific=False)
        rejected={i.item_id:i.reason for i in review.issues}
        audit(dict(stage='batched_atomic_review',candidates=len(pending),review=review.model_dump()))
        for i,(batch_index,item) in enumerate(pending):
            if i in rejected:
                findings.append(rejected[i])
                rejections.append(CandidateRejection(source_ids=item.source_ids,text=item.text,cause='review',reason=str(rejected[i])[:300]));continue
            claims.append(AtomicClaim(**item.model_dump(),id=len(claims),source_timestamps=[usable[j].start for j in item.source_ids],
                                      source_quotes=[usable[j].text for j in item.source_ids],
                                      context_source_ids=sorted(context_map.get(item.text,set())&set(item.source_ids))))
    if claims:
        from app.services.slide_critic import inspect_claims
        near=lambda c:[usable[j].text for j in sorted({j for i in c.source_ids for j in range(i-4,i+5)}-set(c.source_ids)) if j in usable]
        critic=inspect_claims([dict(item_id=c.id,claim=c.text,evidence=c.source_quotes,context=near(c)) for c in claims],
            settings.scientific_critic_model or settings.verification_model)
        clear_ids={row['item_id'] for row in critic['findings'] if row['verdict']=='clear'}
        critic['clear_claim_evidence']=[dict(text=c.text,source_ids=c.source_ids,source_quotes=c.source_quotes,
            source_timestamps=c.source_timestamps) for c in claims if c.id in clear_ids]
        save('scientific-critic.json',critic)
        for finding in critic['findings']:
            if finding.get('invalid'):
                # An invalid critic answer rejects only this claim (never clear).
                audit(dict(stage='critic_invalid_verdict',item_id=finding['item_id'],invalid=finding['invalid'],
                           reason=finding['reason'],method=finding.get('method')))
        rejected={f['item_id']:f['reason'] for f in critic['findings'] if f['verdict']!='clear'}
        method={f['item_id']:f.get('method','') for f in critic['findings']}
        for claim in claims:
            if claim.id in rejected:
                findings.append(rejected[claim.id])
                cause={'formal_matrix_error':'formal_error','deterministic':'deterministic'}.get(method.get(claim.id),'critic')
                rejections.append(CandidateRejection(source_ids=claim.source_ids,text=claim.text,cause=cause,reason=str(rejected[claim.id])[:300]))
                audit(dict(stage='scientific_clarity_rejection',claim=claim.model_dump(),reason=rejected[claim.id]))
        claims=[c for c in claims if c.id not in rejected]
        model_ids={i for c in claims if c.text not in fallback_texts for i in c.source_ids}
        for c in claims:
            if c.text in fallback_texts and set(c.source_ids)&model_ids:
                audit(dict(stage='source_sentence_superseded',claim=c.model_dump()))
        claims=[c.model_copy(update={'id':index}) for index,c in enumerate(c for c in claims
                if not (c.text in fallback_texts and set(c.source_ids)&model_ids))]
    minimum=1 if focus_ids is not None else 3
    if len(claims)<minimum:
        error=QualityError('Not enough independently supported atomic claims; source transcript preserved')
        # Keep the decisions: a proven formal error inside an empty recovery
        # must still be visible to the parent's draft-mode gate.
        error.rejections=list(rejections)
        raise error
    deduplicate(claims)
    from app.services.source_disposition import limitations
    source_limits=limitations(transcript)
    from app.services.lecture_coverage import analyze as coverage_analysis
    provisional=VerifiedLecture(language=transcript.language,concepts=[],claims=claims,excluded_segments=[],learning_units=units,
        source_limitations=source_limits)
    gaps=coverage_gaps(provisional,transcript) if focus_ids is None else []
    if focus_ids is None:
        inventory=coverage_analysis(provisional,transcript)
        gaps=sorted(set(gaps)|set(inventory['missing_source_ids']))
        if gaps:
            # The pre-recovery state has its own file; source-coverage.json only
            # ever holds the FINAL state of this run.
            save('source-coverage-before-recovery.json',dict(inventory,phase='before_recovery'))
        else:
            # No recovery in THIS run: a before-recovery snapshot on disk is
            # from an earlier run and is renamed, not deleted.
            retire_stale('source-coverage-before-recovery.json')
            save_final_coverage(inventory,units,'final_no_recovery')
    if gaps:
        # One evidence-bound repair pass, retaining original segment IDs and
        # accepted assertions. Never rerun ASR or fabricate coverage.
        audit(dict(stage='coverage_recovery_deferred' if quick_draft else 'coverage_recovery',source_ids=gaps))
        save('source-analysis-partial.json',provisional.model_dump())
        save('atomic-claims.json',[c.model_dump() for c in claims])
        lost_rejections=[];recovered=None
        if not quick_draft:
            try:recovered=extract_content(transcript,progress,audit,focus_ids=set(gaps))
            except QualityError as exc:
                # An empty recovery is still a coverage gap, reported as such; it
                # must not discard the accepted assertions of the main pass.
                audit(dict(stage='coverage_recovery_empty',source_ids=gaps,reason=str(exc)))
                lost_rejections=list(getattr(exc,'rejections',[]))
        if recovered:
            offset=len(claims)
            claims.extend(c.model_copy(update=dict(id=offset+c.id,
                duplicate_of=offset+c.duplicate_of if c.duplicate_of is not None else None)) for c in recovered.claims)
            findings.extend(recovered.review_findings);deduplicate(claims);rejections.extend(recovered.candidate_rejections)
            merge_units(units,recovered.learning_units,audit,stage='recovery_unit_exact_duplicate')
        provisional.claims=claims
        provisional.learning_units=units
        save('source-analysis-partial.json',provisional.model_dump())
        save('atomic-claims.json',[c.model_dump() for c in claims])
        inventory=coverage_analysis(provisional,transcript)
        uncovered=gaps if quick_draft else coverage_gaps(provisional,transcript)
        missing=[u for u in inventory['units'] if u['status']=='missing']
        draftable,blockers=review_dispositions(missing,rejections,transcript)
        save('source-review-dispositions.json',dict(dispositions=[d.model_dump() for d in draftable],blockers=blockers,
            uncovered_source_ids=uncovered,rule='Only critic/lexical rejections without a proven error become needs_review; '
            'uncovered speech, missing proposals and proven errors block.'))
        proven=[b for b in blockers if 'formal_error' in b.get('causes',[])]+[
            dict(source_ids=r.source_ids,reason='proven mathematical error in a proposal',causes=['formal_error'])
            for r in rejections+lost_rejections if r.cause=='formal_error' and set(r.source_ids)&set(uncovered)]
        if (uncovered or blockers) and draft_on_gate_block and not proven:
            # Draft mode: the gate does not stop; every place it would stop on
            # is kept verbatim as a DRAFT gap. Never verified, never covered.
            draft_gaps=gate_draft_gaps(uncovered,blockers,transcript)
            provisional.review_dispositions=draftable;provisional.draft_gaps=draft_gaps
            audit(dict(stage='coverage_gate_draft',uncovered_source_ids=uncovered,blockers=blockers,draft_gaps=[g.model_dump() for g in draft_gaps]))
            save('source-review-dispositions.json',dict(dispositions=[d.model_dump() for d in draftable],blockers=blockers,
                uncovered_source_ids=uncovered,draft_mode=True,draft_gaps=[g.model_dump() for g in draft_gaps],
                rule='Draft mode: uncovered speech and blockers without a proven formal error become verbatim draft gaps; '
                'a proven formal error still blocks. Nothing here is verified.'))
            phase='recovery_deferred_draft' if quick_draft else 'after_recovery_gate_draft'
            save_final_coverage(coverage_analysis(provisional,transcript),units,phase,blockers,uncovered,draft=True)
        elif uncovered or blockers:
            # The saved report must be the FINAL state (after recovery and the
            # gate decisions), never the earlier pre-recovery inventory.
            provisional.review_dispositions=draftable
            save_final_coverage(coverage_analysis(provisional,transcript),units,'after_recovery_gate_stopped',blockers,uncovered)
            raise StructureError('Source analysis still misses a substantive lecture section after one bounded recovery; the transcript and accepted assertions are preserved'
                +(f'. Blocking units: {len(blockers)}' if blockers else '')+(f'. Uncovered segments: {uncovered}' if uncovered else ''))
        dispositions=draftable
        provisional.review_dispositions=dispositions
        if not draft_gaps:
            save_final_coverage(coverage_analysis(provisional,transcript),units,'after_recovery_gate_passed',blockers,uncovered)
    claims.sort(key=lambda c:min(c.source_timestamps))
    concepts=[Concept(id=c.id,name=c.topic,explanation=c.text,source_ids=c.source_ids,source_timestamps=c.source_timestamps,
                      source_quotes=c.source_quotes) for c in claims if c.duplicate_of is None]
    if len(concepts)<minimum:raise QualityError('Not enough distinct supported facts after removal of repeated assertions')
    save('atomic-claims.json',[c.model_dump() for c in claims])
    return VerifiedLecture(language=transcript.language,concepts=concepts,claims=claims,learning_units=units,
                           excluded_segments=[i for i in range(len(transcript.segments)) if i not in usable],review_findings=findings,
                           source_limitations=source_limits,candidate_rejections=rejections,review_dispositions=dispositions,
                           draft_gaps=draft_gaps)


def presentation_sources(claim,claims):
    occurrences=[c for c in claims if c.id==claim.id or c.duplicate_of==claim.id]
    # Повтордың алғашқы және соңғы дәлелдері; барлық occurrence реестрде сақталады.
    occurrences.sort(key=lambda c:min(c.source_timestamps))
    selected=[occurrences[0],occurrences[-1]]
    return list(dict.fromkeys(i for c in selected for i in c.source_ids))


def generate_deck(content,transcript,language):
    language_name(language)
    for claim in content.claims:
        if not (len(claim.source_ids)==len(claim.source_quotes)==len(claim.source_timestamps)):
            raise QualityError('Atomic claim provenance is incomplete')
        for i,quote,timestamp in zip(claim.source_ids,claim.source_quotes,claim.source_timestamps):
            if not 0<=i<len(transcript.segments) or transcript.segments[i].needs_review:
                raise QualityError('Atomic claim references an unknown or uncertain source_id')
            segment=transcript.segments[i]
            if quote!=segment.text or timestamp!=segment.start:
                raise QualityError('Atomic claim provenance does not match its immutable source segment')
    # Recovered claims are appended to the registry. Present them at their
    # actual lecture position rather than grouping a mid-lecture example with
    # an unrelated operation at the end.
    claims={c.id:c for c in sorted(content.claims,key=lambda c:min(c.source_timestamps)) if c.duplicate_of is None}
    if not claims:raise QualityError('Atomic claim registry is missing; regenerate the content analysis')
    sources={i:presentation_sources(c,content.claims) for i,c in claims.items()}
    if coverage_gaps(content,transcript):
        raise QualityError('Atomic claims do not cover a substantive lecture section; source evidence must be recovered before slide generation')
    texts={i:c.text for i,c in claims.items()}
    slide_sources={}
    reliable_sources=dict(transcript_gate(transcript))
    translation_report={}
    if language!=content.language:
        from app.services.claim_translation import translate_claims
        texts,translation_report=translate_claims(claims,language)
        from app.services.slide_critic import inspect_claims
        translated_critic=inspect_claims([dict(item_id=i,claim=text,evidence=claims[i].source_quotes) for i,text in texts.items()],
            settings.scientific_critic_model or settings.verification_model)
        save('translated-scientific-critic.json',translated_critic)
        rejected={f['item_id'] for f in translated_critic['findings'] if f['verdict']!='clear'}
        if rejected:
            translation_report['excluded_claim_ids']=sorted(set(translation_report.get('excluded_claim_ids',[]))|rejected)
            texts={i:text for i,text in texts.items() if i not in rejected}
        save('translation-validation.json',translation_report)
        claims={i:c for i,c in claims.items() if i in texts}
        sources={i:s for i,s in sources.items() if i in texts}
        if len(claims)<3:raise QualityError('Not enough faithfully translated claims after bounded repair; originals preserved')
        retained={c.id for c in claims.values()}
        translated_content=content.model_copy(update={'claims':[c for c in content.claims if c.id in retained or c.duplicate_of in retained]})
        if coverage_gaps(translated_content,transcript):
            raise QualityError('Rejected translations leave a substantive lecture section uncovered; review required')
    def validate(plan,allow_heading_repair=True,allow_group_split=True):
        heading_errors={}
        used=[i for s in plan.slides for i in s.claim_ids]
        if sorted(used)!=sorted(claims):raise ValueError('Use EVERY canonical claim ID exactly once, with no duplicates or omissions')
        seen={normalized(plan.lecture_title)}
        for index,slide in enumerate(plan.slides):
            if normalized(slide.title) in seen:
                heading_errors[index]='Use a specific topic heading distinct from the cover and other slide headings'
            length_error=heading_length_reason(slide.title)
            if length_error:
                heading_errors[index]='; '.join(filter(None,[heading_errors.get(index),length_error]))
            fragment_error=heading_fragment_reason(slide.title)
            if fragment_error:
                heading_errors[index]='; '.join(filter(None,[heading_errors.get(index),fragment_error]))
            seen.add(normalized(slide.title))
        cover_proof=' '.join(q for c in claims.values() for q in c.source_quotes)
        try:
            evidence_guard(plan.lecture_title,cover_proof)
            if language==content.language:heading_vocabulary_guard(plan.lecture_title,cover_proof)
        except ValueError as exc:heading_errors[len(plan.slides)]=str(exc)
        for index,slide in enumerate(plan.slides):
            if normalized(slide.title) in {'мысал','пример','example','түсіндірме','explanation','тақырып','тема','topic'}:
                heading_errors[index]='Use a specific scientific subject heading, not a generic slide-type label'
            instance=any(claims[i].kind=='example' or re.search(r'полученн|данной|этой матриц|берілген|осы матриц|obtained|this matrix',claims[i].text,re.I) for i in slide.claim_ids)
            if instance and re.search(r'\b(все|всех|любой|каждый|all|every|any|барлық|әрбір)\b',slide.title,re.I):
                raise ValueError('A particular example requires a narrow noun topic heading, not a universal statement about all matrices')
            ids={j for i in slide.claim_ids for j in sources[i]}
            if len(ids)>8:raise ValueError('A slide may cite at most eight distinct segments; split the group')
            if language==content.language:
                ids=set(resolve_ids(slide.title,sorted(ids),reliable_sources,limit=8,labels=HEADING_LABELS))
            slide_sources[index]=sorted(ids)
            if sum(len(texts[i]) for i in slide.claim_ids)>520:raise ValueError('Split dense groups into readable slides')
            proof=' '.join(transcript.segments[i].text for i in ids)
            try:
                evidence_guard(slide.title,proof)
                heading_dimension_guard(slide.title,proof)
                if language==content.language:
                    cited=' '.join(transcript.segments[i].text for i in sorted({j for claim_id in slide.claim_ids for j in sources[claim_id]}))
                    heading_vocabulary_with_verified_operations(slide.title,cited,[texts[i] for i in slide.claim_ids],language)
            except ValueError as exc:
                heading_errors[index]='; '.join(filter(None,[heading_errors.get(index),str(exc)]))
        # A topic heading describes the selected verified claims, while the
        # verbatim speech remains available as provenance. Fragmented ASR
        # alone can otherwise make a valid grouping appear unsupported.
        reviews=[dict(item_id=i,claim=s.title,evidence=[texts[j] for j in s.claim_ids]+[transcript.segments[j].text for j in slide_sources[i]]) for i,s in enumerate(plan.slides) if i not in heading_errors]
        pool=list(claims)
        title_ids=pool if len(pool)<=12 else [pool[round(i*(len(pool)-1)/11)] for i in range(12)]
        if len(plan.slides) not in heading_errors:reviews.append(dict(item_id=len(plan.slides),claim=plan.lecture_title,evidence=[texts[i] for i in title_ids]))
        semantic=llm.review_claims(reviews,'These are noun topic headings, not new factual assertions. Roman suffixes after a middle dot are application pagination labels, not scientific values. Their subject must match the cited verified assertions; no additional applications.') if reviews else Review(issues=[])
        review=Review(issues=[Finding(item_id=i,reason=reason[:500]) for i,reason in heading_errors.items()]+semantic.issues)
        if review.issues:
            if allow_group_split:
                from app.models.claims import ClaimSlide
                def terms(text):
                    return {w[:5] for w in re.findall(r'[^\W\d_]+',text.casefold()) if len(w)>=6}
                for issue in review.issues:
                    index=issue.item_id
                    if index>=len(plan.slides):continue
                    if index in heading_errors:continue
                    group=plan.slides[index]
                    if len(group.claim_ids)<2:continue
                    # Split only groups with no shared substantive vocabulary.
                    sets=[terms(texts[i]) for i in group.claim_ids]
                    if any(sets[a]&sets[b] for a in range(len(sets)) for b in range(a+1,len(sets))):continue
                    replacement=[ClaimSlide(title=claims[i].topic,claim_ids=[i]) for i in group.claim_ids]
                    plan.slides[index:index+1]=replacement
                    validate(plan,allow_heading_repair=allow_heading_repair,allow_group_split=False)
                    return
            if allow_heading_repair and len(review.issues)<=18:
                for issue in review.issues:
                    index=issue.item_id
                    old=plan.slides[index].title if index<len(plan.slides) else plan.lecture_title
                    # Repair against the claims' immutable citations, not
                    # nearby context selected by the rejected heading itself.
                    evidence=[transcript.segments[j].text for j in sorted({source for claim_id in plan.slides[index].claim_ids
                        for source in sources[claim_id]})] if index<len(plan.slides) else [texts[i] for i in title_ids]
                    reserved={normalized(s.title) for i,s in enumerate(plan.slides) if i!=index}
                    if index<len(plan.slides):reserved.add(normalized(plan.lecture_title))
                    def validate_title(value):
                        length_error=heading_length_reason(value.title)
                        if length_error:raise ValueError(length_error)
                        fragment_error=heading_fragment_reason(value.title)
                        if fragment_error:raise ValueError(fragment_error)
                        if normalized(value.title)==normalized(old) or normalized(value.title) in reserved:
                            raise ValueError('Write a different specific heading; do not copy the rejected heading')
                        evidence_guard(value.title,' '.join(evidence))
                        heading_dimension_guard(value.title,' '.join(evidence))
                        if language==content.language:
                            heading_vocabulary_with_verified_operations(value.title,' '.join(evidence),[texts[i] for i in ids],language)
                    ids=plan.slides[index].claim_ids if index<len(plan.slides) else title_ids
                    revised=None
                    safe_topics=[]
                    if index<len(plan.slides):
                        # A common, already reviewed claim topic is preferred
                        # only when this slide's own citations support it.
                        topics=[claims[i].topic.strip() for i in ids]
                        for topic in dict.fromkeys(topics):
                            if len(topic.split())<2:continue
                            try:
                                proposal=SlideTitle(title=topic)
                                validate_title(proposal)
                            except ValueError:
                                continue
                            safe_topics.append(topic)
                        if len({normalized(topic) for topic in topics})==1 and safe_topics:
                            topic_review=llm.review_claims([dict(item_id=0,claim=safe_topics[0],
                                evidence=[texts[i] for i in ids]+evidence)],
                                'Check this existing noun topic against only this slide’s verified assertions and cited speech. No new scientific claim.')
                            if not topic_review.issues:revised=SlideTitle(title=safe_topics[0])
                    if revised is None:
                        location=f'Slide {index+2}' if index<len(plan.slides) else 'Cover'
                        prompt=('Correct ONLY this rejected heading. Write a complete noun topic label of at most '
                            '10 words and 70 characters. Prefer exact scientific terms from the cited speech; '
                            'do not replace a spoken verb with an unsupported operation noun or synonym. '
                            'A heading that cannot be supported by THIS slide’s cited speech must be rejected.\n'+
                            json.dumps(dict(rejected_heading=old,reason=issue.reason,
                                assertions=[texts[i] for i in ids],evidence=evidence,
                                citation_checked_topic_candidates=safe_topics),ensure_ascii=False))
                        try:
                            revised=llm.request_json(SlideTitle,prompt,validate_title,
                                system=llm.language_system(language),max_attempts=2)
                        except ValueError as exc:
                            raise ValueError(location+': heading repair failed: '+issue.reason+'; '+str(exc)) from exc
                    if index<len(plan.slides):plan.slides[index].title=revised.title
                    else:plan.lecture_title=revised.title
                validate(plan,allow_heading_repair=False)
                return
            details=[dict(slide_number=i.item_id+2 if i.item_id<len(plan.slides) else 1,
                          title=plan.slides[i.item_id].title if i.item_id<len(plan.slides) else plan.lecture_title,
                          claim_ids=plan.slides[i.item_id].claim_ids if i.item_id<len(plan.slides) else title_ids,
                          reason=i.reason) for i in review.issues]
            raise ValueError('Rewrite these headings to describe only the supplied assertions, without generalizing an example into a universal property: '+json.dumps(details,ensure_ascii=False))
    grammar=ClaimAssignments.model_json_schema()
    # Capacity is not a requested slide count. Restricting this to ceil(n/3)
    # forced unrelated topics into the same group on the real lecture.
    group_count=max(1,min(96,len(claims)))
    grammar['properties']['assignments']=dict(type='object',additionalProperties=False,
        required=[str(i) for i in claims],properties={str(i):dict(type='integer',enum=list(range(group_count))) for i in claims})
    grammar['properties']['headings']=dict(type='object',additionalProperties=False,
        properties={str(i):dict(type='string',minLength=3,maxLength=70) for i in range(group_count)})
    grammar['required']=['lecture_title','assignments','headings']
    def validate_assignments(value):
        if set(value.assignments)!={str(i) for i in claims}:
            raise ValueError('Use EVERY canonical claim ID exactly once, with no duplicates or omissions')
        from app.services.presentation_design import compact_plan,attach_isolated
        plan=compact_plan(value.to_plan(texts,sources),texts,sources)
        preflight=presentation_plan_preflight(plan,claims,texts,sources,transcript,language,
            content.review_dispositions,content.learning_units)
        save('presentation-plan-preflight.json',preflight)
        if preflight['anaphoric_claims_with_unreviewed_context']:
            raise ValueError('A referential claim depends on preceding source material still marked needs_review; '
                'review its antecedent before assigning a slide heading. claim_ids='
                +str([item['claim_id'] for item in preflight['anaphoric_claims_with_unreviewed_context']]))
        if preflight['unresolved_short_claim_ids']:
            raise ValueError('Claim assignment leaves isolated assertions that the required editorial gate will reject; '
                'regroup related claims before repairing headings. claim_ids='
                +str(preflight['unresolved_short_claim_ids']))
        validate(plan)
        # Only a plan that already passed every check may be regrouped; the
        # regrouped plan is validated again or the validated plan is kept.
        merged=attach_isolated(plan,texts,sources)
        if len(merged.slides)<len(plan.slides):
            try:validate(merged,allow_group_split=False);plan=merged
            except ValueError:validate(plan)
        # Preserve verified repairs of headings in the returned structured object.
        value.lecture_title=plan.lecture_title
        value.assignments={str(i):s.title for s in plan.slides for i in s.claim_ids}
    def request_plan(schema,prompt,validator,*,format_schema,system):
        if len(claims)<=24:
            return llm.request_json(schema,prompt,validator,format_schema=format_schema,system=system)
        # Group by immutable claim evidence first. The model no longer has to
        # invent one heading for every claim before the group is known.
        from app.services.presentation_design import group_claims_by_evidence
        groups=group_claims_by_evidence(claims,texts,sources)
        grouping=claim_group_preflight(groups,claims,texts,sources,content.review_dispositions,
            content.learning_units,transcript)
        save('presentation-grouping-preflight.json',grouping)
        if grouping['missing_claim_ids'] or grouping['duplicate_claim_ids'] or grouping['over_capacity_groups']:
            raise ValueError('Evidence grouping lost, duplicated or overfilled canonical claims')
        if grouping['anaphoric_claims_with_unreviewed_context'] or grouping['short_single_claim_ids']:
            raise ValueError('Evidence grouping needs review before headings: referential_claim_ids='
                +str([item['claim_id'] for item in grouping['anaphoric_claims_with_unreviewed_context']])+
                '; short_single_claim_ids='+str(grouping['short_single_claim_ids']))
        headings={str(index):next((claims[i].topic.strip() for i in group
            if claims[i].topic.strip() and len(claims[i].topic.strip())<=70
            and not heading_length_reason(claims[i].topic.strip())
            and not heading_fragment_reason(claims[i].topic.strip())),None)
            for index,group in enumerate(groups)}
        if any(title is None for title in headings.values()):
            raise ValueError('An evidence group has no complete saved topic; review its sources')
        representative=[texts[group[0]] for group in groups[:12]]
        def check_cover(value):
            evidence_guard(value.title,' '.join(q for claim in claims.values() for q in claim.source_quotes))
        cover=llm.request_json(SlideTitle,
            'Write one short lecture topic heading from these verified claims. Do not add facts, '
            'examples, mathematical operations or formulas.\n'+json.dumps(representative,ensure_ascii=False),
            check_cover,system=system,max_attempts=2)
        result=ClaimAssignments(lecture_title=cover.title,
            assignments={str(i):index for index,group in enumerate(groups) for i in group},
            headings=headings)
        validator(result)
        return result
    try:
        assignment=request_plan(ClaimAssignments,
            'Plan a coherent academic presentation. assignments maps EVERY claim_id to an INTEGER group_id. '
            'headings maps each group_id to one specific short noun heading. Related claims share a group_id. '
            f'The available group IDs are 0 through {group_count-1}; use only as many as needed and provide headings only for used groups. '
            'Aim for 2–3 related assertions in each group. At most FOUR claims may share a group_id. '
            'Separate definitions, notation, operations and particular examples when they explain different learning points. '
            'Do not write or rewrite bullets. '
            'Group related assertions, 1–4 per slide. Follow definitions, notation, dimensions, operations, examples in logical order. '
            'A short assertion under ten words must share a slide with a related assertion; never pad or rewrite verified text. '
            'Prefer 2–4 related assertions per slide when the evidence budget permits; avoid a separate slide for every short assertion. '
            'Keep an operation together with its particular result when they fit. '
            'A single supported claim is valid; never invent a second point. Use brief specific noun topic titles, not factual sentences or applications. '
            'The application adds a cover. All slide titles must be distinct and different from lecture_title. '
            'At most 8 distinct source_ids and 520 characters of claim text per slide.\n'+
            json.dumps([dict(claim_id=i,text=texts[i],kind=c.kind,source_ids=sources[i]) for i,c in claims.items()],ensure_ascii=False),
            validate_assignments,format_schema=grammar,system=llm.language_system(language))
        plan=assignment.to_plan(texts,sources)
    except ValueError as exc:
        raise StructureError('Claim plan could not be validated; verified assertions are preserved. '+str(exc)[:600]) from exc
    order_steps(plan,sources)
    from app.services.storyboard import source_storyboard
    storyboard=source_storyboard(plan,claims,texts,sources,transcript)
    save('source-storyboard.json',storyboard)
    subtitles={'kk':'Бейнедәріс негізіндегі академиялық презентация','ru':'Академическая презентация по видеолекции','en':'Academic presentation based on the video lecture'}
    example_labels={'kk':'Бейнедәрістегі нақты мысал','ru':'Частный пример из видеолекции','en':'A particular example from the video lecture'}
    slides=[]
    from app.services.presentation_design import claim_layout
    for index,item in enumerate(plan.slides):
        ids=slide_sources[index]
        instance=any(claims[i].kind=='example' or re.search(r'полученн|данной|этой матриц|берілген|осы матриц|obtained|this matrix',claims[i].text,re.I) for i in item.claim_ids)
        slides.append(Slide(title=item.title,summary=example_labels[language] if instance else '',bullets=[texts[i] for i in item.claim_ids],claim_ids=item.claim_ids,
            layout=storyboard['slides'][index]['layout'],source_timestamps=[transcript.segments[i].start for i in ids],
            speaker_notes='\n'.join(f'[{transcript.segments[i].start:.2f}] {transcript.segments[i].text}' for i in ids)[:1800]))
    cover=Slide(title=plan.lecture_title,summary=subtitles[language],layout='title',source_timestamps=slides[0].source_timestamps)
    deck=Deck(lecture_title=plan.lecture_title,language=language,keywords=[s.title for s in slides][:20],slides=[cover,*slides])
    if translation_report.get('excluded_claim_ids'):
        warnings={'kk':'Кейбір тұжырымдардың аудармасы расталмады және слайдтарға қосылмады. Түпнұсқа мен тексеру журналы сақталды.',
                  'ru':'Некоторые переводы утверждений не подтверждены и исключены из слайдов. Исходник и журнал проверки сохранены.',
                  'en':'Some claim translations could not be verified and were excluded. Original text and validation audit are preserved.'}
        deck.warning=warnings[language]
    if content.review_findings:
        notices={'kk':'Кейбір ұсынылған тұжырымдар тексеруден өтпеді. Себептері тексеру журналында сақталды.',
                 'ru':'Часть предложенных утверждений не прошла проверку. Причины сохранены в журнале.',
                 'en':'Some proposed claims did not pass validation. Reasons are preserved in the audit.'}
        deck.warning=' '.join(filter(None,[deck.warning,notices[language]]))
    structural_quality(deck,transcript)
    report=QualityReport(status='passed',issues=[],checks=['atomic_source_claims','source_vocabulary','immutable_bullet_text',
        'unique_claim_assignment','numeric_guards','temporal_coverage','separate_entailment_review','requested_output_language'],
        generator_model=settings.ollama_model,verifier_model=settings.verification_model,content_engine='atomic-v1',
        claim_report=dict(canonical_ids=list(claims),used_ids=[i for s in plan.slides for i in s.claim_ids],texts=texts,slide_sources=slide_sources,
                          translation_validation=translation_report))
    report.language_report=verify_deck_language(deck)
    save('presentation-plan.json',{**plan.model_dump(),'source_ids':slide_sources})
    save('presentation-claims.json',report.claim_report)
    return deck,report


def heading_length_reason(title):
    """Mirror the existing slide title limits before deck construction."""
    words=len(title.split());characters=len(title)
    if words>10 or characters>70:
        return f'Heading has {words} words (maximum 10) and {characters} characters (maximum 70)'
    return ''


def heading_fragment_reason(title):
    """Catch visibly unfinished connectors without rewriting source wording."""
    last=title.strip(' .,:;—–-').casefold().split()[-1:]
    if last and last[0] in {'и','или','в','на','по','для','при','с','из','от','к','and','or','of','with','for','to'}:
        return 'Heading ends with an unfinished connector'
    return ''


def heading_dimension_guard(title,source):
    """Check ordered matrix sizes written as 'N на M' in a heading.

    The generic numeric guard treats these as two independent quantities.
    Normalize only an explicitly matrix-related size for a second, ordered
    comparison; this does not change the source or any saved claim.
    """
    pattern=re.compile(r'(?<!\w)(\d+)\s+на\s+(\d+)(?!\w)',re.I)
    def explicit_size(text):
        def replace(match):
            prefix=text[max(0,match.start()-60):match.start()]
            prefix=re.split(r'[.;!?]',prefix)[-1]
            if re.search(r'\b(?:размер\w*|матриц\w*)\b',prefix,re.I):
                return match[1]+'×'+match[2]
            return match[0]
        return pattern.sub(replace,text)
    converted=explicit_size(title)
    if converted!=title:
        evidence_guard(converted,explicit_size(source))


def heading_vocabulary_with_verified_operations(title,source,assertions,language):
    """Allow only explicit Russian verb→noun operation pairs in slide headings.

    This is a lexical allowance, never an entailment verdict. The ordinary
    heading guard and the independent semantic critic still run afterward.
    """
    if language!='ru':
        heading_vocabulary_guard(title,source)
        return
    pairs=(
        (r'сложени\w*',r'(?:складыва\w*|сложи\w*)'),
        (r'умножени\w*',r'(?:умножа\w*|умножи\w*)'),
        (r'делени\w*',r'(?:дели\w*|раздели\w*)'),
        (r'вынесени\w*',r'(?:выноси\w*|вынести)'),
    )
    supported=[]
    for noun,verb in pairs:
        if not re.search(r'\b'+noun+r'\b',title,re.I):continue
        family=r'\b(?:'+noun+'|'+verb+r')\b'
        supporting=[claim for claim in assertions if re.search(family,claim,re.I)]
        if not re.search(family,source,re.I) or not supporting:
            raise ValueError('Heading operation is absent from this slide’s cited speech or verified claims')
        for claim in assertions:
            if any(re.search(r'\b(?:'+other_noun+'|'+other_verb+r')\b',claim,re.I)
                   for other_noun,other_verb in pairs if other_noun!=noun) and not re.search(family,claim,re.I):
                raise ValueError('Heading operation conflicts with a verified claim on this slide')
        supported.extend(re.findall(r'\b'+noun+r'\b',title,re.I))
        fragments=lambda value:re.split(r'(?<=[.;!?])\s+',value)
        def same_operation_and_objects(value):
            return any(re.search(family,part,re.I) and
                not missing_vocabulary(title,part+' '+HEADING_LABELS+' '+' '.join(supported))
                for part in fragments(value))
        if not any(same_operation_and_objects(claim) for claim in supporting) or not same_operation_and_objects(source):
            raise ValueError('Heading operation and objects are not supported by the same verified claim')
    heading_vocabulary_guard(title,source+' '+' '.join(supported))


def unresolved_referential_claims(texts,sources,review_dispositions,claims=None,learning_units=()):
    field=lambda item,name:item[name] if isinstance(item,dict) else getattr(item,name)
    reviewed={source for disposition in review_dispositions
        if field(disposition,'status')=='needs_review' for source in field(disposition,'source_ids')}
    # A disposition rejects one learning unit, not every independently
    # verified claim citing the same segment. Only context with no accepted
    # primary claim is unverified evidence for this preflight.
    verified_primary={source for claim in (claims or {}).values()
        for source in field(claim,'source_ids')}
    reviewed_only=reviewed-verified_primary
    result=[]
    for claim_id,text in texts.items():
        cited=sources[claim_id]
        context=set(field(claims[claim_id],'context_source_ids')) if claims is not None else set()
        for unit in learning_units:
            if set(field(unit,'source_ids'))&set(cited):
                context.update(field(unit,'context_source_ids'))
        if re.match(r'^\s*(?:То\s+же\s+самое|Аналогично)\b',text,re.I):
            context.update(i for i in reviewed_only if min(cited)-3<=i<min(cited))
        prior=sorted(context&reviewed_only)
        if prior:result.append(dict(claim_id=claim_id,source_ids=cited,
            preceding_needs_review_source_ids=prior,text=text))
    return result


def claim_group_preflight(groups,claims,texts,sources,review_dispositions=(),learning_units=(),transcript=None):
    """Account for every claim before selecting any slide heading."""
    used=[i for group in groups for i in group]
    counts={i:used.count(i) for i in set(used)}
    field=lambda item,name:item[name] if isinstance(item,dict) else getattr(item,name)
    from app.services.academic_writing import editorial_problems
    records=[]
    for index,group in enumerate(groups):
        cited=sorted({source for i in group for source in sources[i]})
        words=sum(len(texts[i].split()) for i in group)
        source_times=([transcript.segments[source].start for source in cited] if transcript is not None
            else sorted({time for i in group for time in field(claims[i],'source_timestamps')}))
        records.append(dict(group=index,claim_ids=group,source_ids=cited,
            source_timestamps=source_times,
            claim_source_timestamps=sorted({time for i in group for time in field(claims[i],'source_timestamps')}),
            claim_details=[dict(id=i,text=texts[i],topic=field(claims[i],'topic'),
                kind=field(claims[i],'kind'),source_ids=field(claims[i],'source_ids'),
                source_timestamps=field(claims[i],'source_timestamps')) for i in group],
            source_refs=[dict(id=source,start=transcript.segments[source].start,
                text=transcript.segments[source].text,
                needs_review=transcript.segments[source].needs_review) for source in cited]
                if transcript is not None else [],
            words=words,claim_count=len(group),
            saved_topics=list(dict.fromkeys(field(claims[i],'topic') for i in group)),
            claim_kinds=list(dict.fromkeys(field(claims[i],'kind') for i in group)),
            possible_sparse_text_slide=words<18,
            editorial_claim_issues={str(i):editorial_problems(texts[i]) for i in group
                if editorial_problems(texts[i])},
            over_capacity=len(group)>4 or len(cited)>8 or sum(len(texts[i]) for i in group)>520))
    referential=unresolved_referential_claims(texts,sources,review_dispositions,claims,learning_units)
    short_singles=[group[0] for group in groups
        if len(group)==1 and len(texts[group[0]].split())<10]
    return dict(groups=records,group_count=len(groups),canonical_claims=len(claims),
        missing_claim_ids=sorted(set(claims)-set(used)),
        duplicate_claim_ids=sorted(i for i,n in counts.items() if n>1),
        short_single_claim_ids=short_singles,
        blocked_claim_ids=sorted(set(short_singles)|{item['claim_id'] for item in referential}),
        possible_sparse_text_groups=[record['group'] for record in records if record['possible_sparse_text_slide']],
        over_capacity_groups=[record['group'] for record in records if record['over_capacity']],
        anaphoric_claims_with_unreviewed_context=referential,
        limitation='A proposal only: titles, semantic coherence and all slide gates remain to be checked.')


def presentation_plan_preflight(plan,claims,texts,sources,transcript,language,review_dispositions=(),
    learning_units=()):
    """Report deterministic plan defects before spending calls on titles.

    The optimistic attachment count is used only as a lower bound on an
    unavoidable editorial failure. Every actual regrouping still needs the
    ordinary source, semantic and quality reviews.
    """
    from app.services.presentation_design import attach_isolated
    from app.services.academic_writing import editorial_problems
    used=[i for slide in plan.slides for i in slide.claim_ids]
    counts={i:used.count(i) for i in set(used)}
    groups=[]
    for index,slide in enumerate(plan.slides,2):
        cited=sorted({source for claim_id in slide.claim_ids for source in sources[claim_id]})
        proof=' '.join(transcript.segments[i].text for i in cited)
        issues=list(filter(None,(heading_length_reason(slide.title),heading_fragment_reason(slide.title))))
        try:
            evidence_guard(slide.title,proof)
            heading_dimension_guard(slide.title,proof)
            if language==transcript.language:
                heading_vocabulary_with_verified_operations(
                    slide.title,proof,[texts[i] for i in slide.claim_ids],language)
        except ValueError as exc:issues.append(str(exc))
        groups.append(dict(slide=index,title=slide.title,claim_ids=slide.claim_ids,source_ids=cited,
            source_timestamps=[transcript.segments[i].start for i in cited],
            claim_count=len(slide.claim_ids),word_count=sum(len(texts[i].split()) for i in slide.claim_ids),
            issues=issues,editorial_claim_issues={str(i):editorial_problems(texts[i]) for i in slide.claim_ids
                if editorial_problems(texts[i])}))
    optimistic=attach_isolated(plan,texts,sources)
    isolated=[slide.claim_ids[0] for slide in optimistic.slides
        if len(slide.claim_ids)==1 and len(texts[slide.claim_ids[0]].split())<10]
    anaphoric=unresolved_referential_claims(texts,sources,review_dispositions,claims,learning_units)
    return dict(planned_slides=len(plan.slides),optimistic_attached_slides=len(optimistic.slides),
        canonical_claims=len(claims),assigned_claims=len(used),
        missing_claim_ids=sorted(set(claims)-set(used)),
        duplicate_claim_ids=sorted(i for i,n in counts.items() if n>1),
        single_claim_slides=sum(g['claim_count']==1 for g in groups),
        short_single_claim_slides=sum(g['claim_count']==1 and g['word_count']<10 for g in groups),
        unresolved_short_claim_ids=isolated,
        anaphoric_claims_with_unreviewed_context=anaphoric,
        heading_issue_slides=[g['slide'] for g in groups if g['issues']],groups=groups)

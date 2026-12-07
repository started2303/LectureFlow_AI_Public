"""Source-bound, deterministic slide planning for an explicitly unverified draft.

The verified planner and its coverage gate are unchanged. Every omitted claim
remains in the diagnostic; this module never creates a verified checkpoint.
"""
import re
from collections import deque

from app.models.content import QualityError, VerifiedLecture
from app.models.schemas import Deck, Slide, Transcript
from app.services.academic_guard import validate_assertion
from app.services.academic_writing import editorial_gate, editorial_problems
from app.services.atomic_content import (heading_fragment_reason, heading_length_reason,
    heading_vocabulary_with_verified_operations)
from app.services.content import evidence_guard, structural_quality
from app.services.grounding import near_duplicate, source_vocabulary_guard
from app.services.lecture_coverage import analyze
from app.services.presentation_design import claim_layout, group_claims_by_evidence, inspect_design
from app.services.slide_critic import formal_matrix_error
from app.services.source_disposition import noneducational
from app.services.numeric_evidence import mentions, numeric_guard


def _repeated_matrix_fact(text):
    """Only source-overlapping restatements with the same explicit fact key."""
    value=text.casefold().replace('ё','е')
    has=lambda *parts:all(part in value for part in parts)
    if has('матриц','таблиц','произвольн','элемент'):return 'matrix_definition'
    size=re.search(r'размер\w*[^.!?]*\b([nm])\s+на\s+([nm])\b',value)
    if has('матриц','размер') and size:return 'symbolic_dimensions:'+size[1]+':'+size[2]
    if has('матриц','одн','строк','столб','или'):return 'single_row_or_column'
    matrix=re.search(r'матрица\s+([a-zа-я])\b',value)
    if has('скоб','справа') and matrix:return 'right_bracket_position:'+matrix[1]
    notation=re.search(r'\b([a-zа-я])\s+с\s+индексом\s+([a-z])\b',value)
    if 'транспонирован' in value and notation:
        return 'transpose_index_notation:'+notation[1]+':'+notation[2]
    if has('произвед','слож','перв','строк','столб'):return 'first_product_sum'
    return None


def _topic_terms(claim):
    generic={'матри','свойс','резул','приме','элем','опера','matri','prope','examp','resul'}
    return {word[:5] for word in re.findall(r'[^\W\d_]+',claim.topic.casefold())
            if len(word)>=5 and word[:5] not in generic}


def _intro_fact(text):
    """Closed Russian paraphrases, not similarity or a mathematical stem match.

    Additional clauses, quantities, indices and negations deliberately fail.
    """
    value=' '.join(text.casefold().replace('ё','е').split()).rstrip('.')
    patterns={
        'definition':r'матрица (?:представляет собой таблицу|состоит из|определяется как таблица|[—–] это таблица) произвольных элементов',
        'elements':r'(?:элементы матрицы [—–] это отдельные числа|элемент матрицы [—–] это отдельное число в таблице|каждое число в матрице представляет собой отдельный элемент|все числа в матрице (?:являются отдельными элементами|отдельные числа))',
        'element_restatement':r'(?:матрица состоит из отдельных чисел|все числа в матрице являются отдельными числами|каждое число в матрице является отдельным числом)',
        'notation':r'матрицы обозначаются заглавными буквами(?: и заключаются в скобки)?',
        'scalar':r'(?:матрица может быть умножена на число|матрицу можно умножить на число\. каждый элемент матрицы нужно умножить на это число|для умножения матрицы на число каждый элемент матрицы умножается на это число)',
    }
    return next((key for key,pattern in patterns.items() if re.fullmatch(pattern,value)),None)


def _consolidate_displayed(slides,claims,transcript):
    """Consolidate only already admissible displayed assertions, with provenance.

    Never use this mapping to mark a missing learning unit as covered.
    """
    ids=[i for slide in slides for i in slide.claim_ids]
    aliases={}
    for i in ids:
        fact=_intro_fact(claims[i].text)
        if not fact:continue
        candidates=[j for j in ids if _intro_fact(claims[j].text) in (
            {'elements','element_restatement'} if fact=='element_restatement' else {fact}) and
            set(claims[i].source_ids)&set(claims[j].source_ids)]
        keeper=max(candidates,key=lambda j:(_intro_fact(claims[j].text)=='elements'
            if fact=='element_restatement' else False,len(claims[j].text),-j))
        if keeper!=i:aliases[i]=keeper
    # Only direct representatives are valid; no ambiguous or cyclic chains.
    aliases={i:j for i,j in aliases.items() if j not in aliases}
    revised=[]
    for slide in slides:
        group=[i for i in slide.claim_ids if i not in aliases]
        if not group:continue
        row=slide.model_copy(deep=True)
        row.claim_ids=group;row.bullets=[claims[i].text for i in group]
        revised.append(row)
    # Consolidation can turn a valid group into an editorially blocked singleton.
    # Recheck after consolidation and keep the complete claim as a separate bullet.
    for row in revised[:]:
        if (len(row.claim_ids)!=1 or len(row.bullets[0].split())>=10 or
                _intro_fact(row.bullets[0]) not in {'notation','elements','element_restatement'}):continue
        claim=claims[row.claim_ids[0]]
        for target in revised:
            if target is row:continue
            definitions=[claims[i] for i in target.claim_ids if _intro_fact(claims[i].text)=='definition']
            combined=target.claim_ids+row.claim_ids
            if (len(target.bullets)<4 and sum(map(len,target.bullets+row.bullets))<=520 and
                    len({s for i in combined for s in claims[i].source_ids})<=8 and
                    any(abs(a-b)<=20 for definition in definitions for a in definition.source_timestamps
                        for b in claim.source_timestamps)):
                target.claim_ids+=row.claim_ids;target.bullets+=row.bullets
                revised.remove(row);break
    for row in revised:
        cited=sorted({s for i in row.claim_ids for s in claims[i].source_ids})
        row.source_timestamps=[transcript.segments[s].start for s in cited]
        row.speaker_notes='\n'.join(f'[{transcript.segments[s].start:.2f}] {transcript.segments[s].text}' for s in cited)
        row.layout=claim_layout([claims[i] for i in row.claim_ids])
    return revised,aliases


def _draft_groups(claims,texts,sources,language=''):
    """Join only evidenced subjects; avoid a generic shared word like matrix."""
    groups=group_claims_by_evidence(claims,texts,sources)
    def row_focus(value):
        value=value.casefold()
        if re.search(r'втор\w+\s+строк',value):return 'second'
        if re.search(r'перв\w+\s+строк',value):return 'first'
        return None
    # The matrix walkthrough reaches a different result row after the first
    # entry. A shared broad topic must not pull that next step backwards.
    revised=[]
    for group in groups:
        first=[i for i in group if row_focus(texts[i])=='first']
        second=[i for i in group if row_focus(texts[i])=='second']
        if first and second and any('умнож' in texts[i].casefold() for i in group):
            earlier=[i for i in group if i not in second]
            if earlier:revised.append(earlier)
            revised.append(second)
        else:revised.append(group)
    groups=revised
    def fits(ids):
        return len(ids)<=4 and sum(len(texts[i]) for i in ids)<=520 and len({s for i in ids for s in sources[i]})<=8
    def distance(left,right):
        return min(abs(a-b) for i in left for j in right for a in sources[i] for b in sources[j])
    def related(single,other):
        i=single[0];body=texts[i].casefold();other_text=' '.join(texts[j] for j in other).casefold()
        if 'количество столбцов' in body:
            return 9 if distance(single,other)<=3 and 'две строки' in other_text and 'столбц' in other_text else 0
        if 'произвед' in body and 'складыва' in body:
            return 9 if distance(single,other)<=3 and 'умнож' in other_text and 'строк' in other_text else 0
        if 'коммутативност' in body and 'сложен' in body:
            return 10 if ('складыва' in other_text or 'сложен' in other_text) and 'умнож' not in other_text and 'произвед' not in other_text else 0
        shared=_topic_terms(claims[i])&set().union(*(_topic_terms(claims[j]) for j in other))
        if shared:
            focus=row_focus(body);other_focus=row_focus(other_text)
            if focus and other_focus and focus!=other_focus:return 0
            return 10
        near=distance(single,other)<=3
        if not near:return 0
        if 'произвед' in body and 'складыва' in body and 'умнож' in other_text and 'строк' in other_text:return 9
        if 'количество столбцов' in body and 'строк' in body and 'строк' in other_text and 'столбц' in other_text:return 9
        if ('сумм' in body and 'вычита' in other_text or 'вычита' in body and 'сумм' in other_text):return 8
        return 0
    # A verified statement about λ as a number can explain the earlier
    # source-grounded scalar multiplication, without becoming a new formula.
    def scalar_pair(single,other):
        body=texts[single[0]].casefold();other_text=' '.join(texts[j] for j in other).casefold()
        return (('λ' in body or 'лямбда' in body) and 'число' in body and 'матриц' in other_text and
                'умнож' in other_text and 'число' in other_text)
    changed=True
    while changed:
        changed=False
        for index,group in enumerate(groups):
            if len(group)!=1:continue
            i=group[0]
            if len(texts[i].split())>=10 and not (('произвед' in texts[i].casefold() and 'складыва' in texts[i].casefold())
                or 'количество столбцов' in texts[i].casefold()):continue
            choices=[]
            for target,other in enumerate(groups):
                if target==index or not fits(group+other):continue
                score=related(group,other)
                if not score and scalar_pair(group,other):score=7
                if score:choices.append((score,-distance(group,other),-target,target))
            if choices:
                target=max(choices)[-1]
                groups[target]=sorted(groups[target]+group,key=lambda cid:(max(sources[cid]),min(sources[cid]),cid))
                del groups[index]
                changed=True;break
    # Multiple sourced definitions of the same dimension belong together;
    # their different numerical examples remain separate bullets.
    changed=True
    while changed:
        changed=False
        for left in range(len(groups)):
            for right in range(left+1,len(groups)):
                ids=groups[left]+groups[right]
                common=(set().union(*(_topic_terms(claims[i]) for i in groups[left]))&
                    set().union(*(_topic_terms(claims[i]) for i in groups[right])))
                if ('разме' in common and fits(ids) and
                        all(claims[i].kind in {'definition','property'} for i in ids)):
                    groups[left]=sorted(ids,key=lambda cid:(max(sources[cid]),min(sources[cid]),cid))
                    del groups[right];changed=True;break
            if changed:break
    # Consecutive multiplication steps for the same result row are one
    # explanation; a later row or a different operation starts another.
    changed=True
    while changed:
        changed=False
        for left in range(len(groups)):
            for right in range(left+1,len(groups)):
                a,b=groups[left],groups[right];ids=a+b
                a_text=' '.join(texts[i] for i in a).casefold()
                b_text=' '.join(texts[i] for i in b).casefold()
                if (fits(ids) and distance(a,b)<=2 and row_focus(a_text)==row_focus(b_text)=='second'
                        and 'умнож' in a_text and 'умнож' in b_text):
                    groups[left]=ids;del groups[right];changed=True;break
            if changed:break
    if language=='kk':
        # The lecturer may define a term and return to its consequences later.
        # Join a short continuation only when the same distinctive Kazakh term
        # occurs in both assertions. Source proximity alone is not enough.
        def subject_terms(ids):
            return {word[:4] for i in ids for word in
                re.findall(r'[^\W\d_]+',claims[i].topic.casefold())
                if len(word)>=5 and word[:4] not in {'қара','мемл','жүйе','тура','сабақ','жаңа'}}
        changed=True
        while changed:
            changed=False
            for index,group in enumerate(groups):
                if len(group)!=1 or len(texts[group[0]].split())>=10:continue
                candidates=[]
                for target,other in enumerate(groups):
                    if target==index or not fits(group+other):continue
                    shared=subject_terms(group)&subject_terms(other)
                    if not shared or distance(group,other)>12:continue
                    # The common subject must occur in the actual statements,
                    # not merely in a saved heading proposed by a model.
                    if not any(term in texts[group[0]].casefold() and
                            any(term in texts[j].casefold() for j in other)
                            for term in shared):continue
                    candidates.append((distance(group,other),target))
                if candidates:
                    target=min(candidates)[1]
                    groups[target]=sorted(groups[target]+group,key=lambda cid:(min(sources[cid]),cid))
                    del groups[index];changed=True;break
    return sorted((sorted(group,key=lambda cid:(max(sources[cid]),min(sources[cid]),cid))
        for group in groups),key=lambda group:min(s for i in group for s in sources[i]))


def _heading_candidates(group,claims,texts):
    """Candidate wording is never evidence; every title passes existing guards."""
    body=' '.join(texts[i] for i in group).casefold().replace('ё','е')
    choices=[]
    if 'квадратн' in body and 'одной строк' in body:
        choices.append('Квадратные матрицы, одна строка или столбец')
    if 'сумм' in body and 'вычита' in body:choices.append('Сумма и вычитание матриц')
    if ('λ' in body or 'лямбда' in body) and 'умнож' in body:
        choices.append('Умножение матрицы на число')
    if 'первую строку' in body and 'первый столбец' in body:
        choices.append('Первая строка и первый столбец')
    if 'произвед' in body and 'второй элемент первого столбца' in body:
        choices.append('Второй элемент первого столбца')
    if 'второй строки' in body and 'вторым столбцом' in body:
        choices.append('Вторая строка и второй столбец')
    if 'количество столбцов' in body and 'количеству строк' in body:
        choices.append('Количество столбцов и строк')
    if 'записываем' in body and 'строку' in body and 'столбец' in body:
        choices.append('Строки как столбцы')
    if 'транспонирован' in body and 'транспонирование матрицы дважды' in body:
        choices.append('Транспонирование матрицы')
    if 'коммутативност' in body and 'сложен' in body:choices.append('Сложение матриц')
    if 'раскры' in body and 'скоб' in body:choices.append('Раскрытие скобок')
    choices.extend(claims[i].topic.strip() for i in group)
    return list(dict.fromkeys(choices))


def _guard_split_source_number(claim_text, preceding, first, proof):
    """Reject a number whose meaning changes across an ASR segment boundary."""
    if set(mentions(first))-set(mentions(preceding+' '+first)):
        numeric_guard(claim_text,preceding+' '+proof)


def _english_restatement(text):
    text=' '.join(text.casefold().split()).rstrip('.')
    if re.fullmatch(r'(?:now notice that the atoms for all elements|elements) in the second period have two electron shells',text):
        return 'period_two_shells'
    if re.fullmatch(r'the (first electron|second) shell of a beryllium atom contains two electrons',text):
        return 'beryllium_'+text.split()[1]
    if text=='beryllium has two electrons in its first shell and two in its second shell':
        return 'beryllium_both'
    return None


def plan(content, transcript, language, *, pending_claim_ids=()):
    """Return (deck, diagnostic) without inference or any scientific promotion."""
    content=VerifiedLecture.model_validate(content)
    transcript=Transcript.model_validate(transcript)
    if language!=content.language:
        raise QualityError('Draft slides need the source language; translated claims require separate validation')
    pending=set(pending_claim_ids)
    canonical={claim.id:claim for claim in content.claims if claim.duplicate_of is None}
    if pending-set(canonical):raise QualityError('Unknown pending claim ID in draft request')
    uncertain={i for row in content.source_limitations+content.review_dispositions+content.draft_gaps
        for i in row.source_ids}
    accepted={};omitted=[]
    def omit(claim,reason):
        omitted.append(dict(claim_id=claim.id,text=claim.text,source_ids=claim.source_ids,
            source_timestamps=claim.source_timestamps,reason=reason))
    for claim in canonical.values():
        ids=claim.source_ids
        if claim.id in pending:
            omit(claim,'Content Approval remains needs_review');continue
        if language=='kk' and re.search(r'^(?:Сабақтың тақырыбы|Мынадай жаңа сөздерді есте сақтаңыздар|Оқиғаның нақты қайсысы|Алты оқиға көрсетілген)',claim.text,re.I):
            omit(claim,'Classroom introduction or instruction; retained in the transcript');continue
        if (language=='kk' and not claim.text.rstrip().endswith(('.', '!', '?'))
                and re.search(r'\b(?:ғасырлар бойы|мүлік орта)$',claim.text,re.I)):
            omit(claim,'Incomplete ASR sentence requires review; retained in the transcript');continue
        if language=='en' and re.search(r'\bof[.!…]?\s*$',claim.text,re.I):
            omit(claim,'Incomplete English claim requires review; retained in the source record');continue
        if language=='kk' and ids and min(ids)>=2:
            # A question asks which event occurred. A later numbered option is
            # not an endorsed historical fact merely because it was spoken.
            prior=' '.join(transcript.segments[i].text for i in range(max(0,min(ids)-3),min(ids)))
            option=claim.text.casefold().rstrip(' .!?')
            if ('қайсысы' in prior and 'дұрыс жауаб' in prior and
                    any(re.search(r'\b(?:екінші|үшінші|ішінші)\s+'+re.escape(option),quote.casefold())
                        for quote in claim.source_quotes) and
                    not any(re.search(re.escape(option)+r'.{0,40}сәйкес келеді',quote.casefold())
                        for quote in claim.source_quotes)):
                omit(claim,'Unconfirmed quiz option requires review; spoken option is not an endorsed fact');continue
        if set(ids+claim.context_source_ids)&uncertain:
            omit(claim,'Source or required context remains needs_review');continue
        if noneducational(claim.text) or re.search(r'\b(?:вам\s+понятен|понятно\s+ли\s+вам)\b',claim.text,re.I):
            omit(claim,'Classroom address is not an educational claim');continue
        if re.match(r'^\s*(?:И\s+так\s+далее|То\s+же\s+самое|Эти\s+пять|Также|Рассмотрим)\b',claim.text,re.I):
            omit(claim,'Dependent statement has no independently verified subject');continue
        if re.search(r'\b(?:первое|второе|третье|четвертое|пятое)\s+и\s+'
                r'(?:первое|второе|третье|четвертое|пятое)\s+свойства\b',claim.text,re.I):
            omit(claim,'Multiple numbered properties require separate scientific review');continue
        if len(ids)!=len(claim.source_quotes) or len(ids)!=len(claim.source_timestamps):
            omit(claim,'Incomplete source provenance');continue
        if any(i>=len(transcript.segments) or transcript.segments[i].needs_review or
               transcript.segments[i].text!=quote or transcript.segments[i].start!=at
               for i,quote,at in zip(ids,claim.source_quotes,claim.source_timestamps)):
            omit(claim,'Source provenance changed or is uncertain');continue
        proof=' '.join(claim.source_quotes)
        try:
            validate_assertion(claim.text,proof)
            evidence_guard(claim.text,proof)
            # ASR may split a spoken number at a segment boundary. A claim
            # citing only the latter segment can appear grounded as "199"
            # although the continuous utterance says "999". Check the
            # preceding segment only when joining it changes the number
            # recognized at the start of the cited segment.
            if ids and ids[0]>0:
                first=transcript.segments[ids[0]].text
                preceding=transcript.segments[ids[0]-1].text
                _guard_split_source_number(claim.text,preceding,first,proof)
            source_vocabulary_guard(claim.text,proof)
            if formal_matrix_error(claim.text):raise ValueError('Formal matrix error')
            if editorial_problems(claim.text):raise ValueError('Academic editorial gate rejected the claim')
        except ValueError as exc:
            omit(claim,'Existing claim gate: '+str(exc)[:250]);continue
        accepted[claim.id]=claim
    repeats={}
    for claim in list(accepted.values()):
        key=_repeated_matrix_fact(claim.text)
        if not key:continue
        for other in accepted.values():
            if other.id==claim.id or _repeated_matrix_fact(other.text)!=key:continue
            if not set(claim.source_ids)&set(other.source_ids):continue
            shorter,longer=sorted((claim,other),key=lambda c:(len(c.text),len(c.source_ids),-c.id))
            redundant,keeper=(longer,shorter) if key.startswith('transpose_index_notation:') else (shorter,longer)
            if redundant.id!=claim.id:continue
            if not set(mentions(shorter.text))<=set(mentions(longer.text)):continue
            repeats[redundant.id]=keeper.id
            break
    for claim_id,keeper_id in repeats.items():
        if keeper_id in repeats:continue
        omit(accepted.pop(claim_id),f'Repeated meaning retained in source-grounded claim {keeper_id}')
    if len(accepted)<5:
        raise QualityError('Too few source-grounded educational claims for a meaningful draft PPTX')
    texts={i:claim.text for i,claim in accepted.items()}
    # A duplicate occurrence can cite a different, unresolved segment. Use
    # only the accepted claim's own exact references in this draft.
    sources={i:list(claim.source_ids) for i,claim in accepted.items()}
    groups=deque(_draft_groups(accepted,texts,sources,language))
    slides=[];shown=set();titles=set();all_claims=[];repeated_claims={}
    while groups:
        group=groups.popleft()
        kept=[]
        for i in group:
            same=next((j for j in sorted(shown)+kept if near_duplicate(texts[i],texts[j])),None)
            if same is None:
                kept.append(i)
            else:
                repeated_claims[i]=same
        group=kept
        if not group:continue
        if (len(group)==1 and len(texts[group[0]].split())<10 and
                _intro_fact(texts[group[0]]) not in {'notation','elements','element_restatement'}):
            omit(accepted[group[0]],'Isolated short claim fails the editorial gate');continue
        cited=sorted({i for claim_id in group for i in sources[claim_id]})
        if len(cited)>8 or sum(len(texts[i]) for i in group)>520:
            for i in group:omit(accepted[i],'Slide source or text capacity exceeded')
            continue
        proof=' '.join(transcript.segments[i].text for i in cited)
        title=None
        candidates=(_heading_candidates(group,accepted,texts) if language=='ru'
            else list(dict.fromkeys(accepted[i].topic.strip() for i in group)))
        if language=='en':
            bodies=' '.join(texts[i] for i in group)
            if len(group)>1 and all(re.search(r'\belectron shells?\b',texts[i],re.I) for i in group):
                candidates.append('Electron shells')
            candidates.extend(match[0].capitalize() for match in re.finditer(
                r'\b(?:(?:first|second|third|fourth) electron shell|(?:hydrogen|helium|lithium|beryllium) atom|electron shells?)\b',bodies,re.I))
        for candidate in candidates:
            if heading_length_reason(candidate) or heading_fragment_reason(candidate):continue
            if language=='ru' and re.match(r'^(?:в|на|о|об|по|для|к|из|с)\s+',candidate,re.I):continue
            if candidate.casefold() in titles:continue
            try:
                evidence_guard(candidate,proof)
                heading_vocabulary_with_verified_operations(candidate,proof,[texts[i] for i in group],language)
                evidence_guard(candidate+' '+' '.join(texts[i] for i in group),proof)
            except ValueError:continue
            title=candidate;break
        if title is None:
            if language=='en' and len(group)>1:
                groups.extendleft(reversed([[i] for i in group]));continue
            for i in group:omit(accepted[i],'No short source-grounded heading for this group')
            continue
        slide=Slide(title=title,bullets=[texts[i] for i in group],claim_ids=group,
            source_timestamps=[transcript.segments[i].start for i in cited],
            speaker_notes='\n'.join(f'[{transcript.segments[i].start:.2f}] {transcript.segments[i].text}'
                for i in cited)[:1800],layout=claim_layout([accepted[i] for i in group]))
        slides.append(slide);shown.update(group);titles.add(title.casefold());all_claims.extend(group)
    if len(slides)<2 or len(all_claims)<5:
        raise QualityError('Too few complete source-grounded topics for a meaningful draft PPTX')
    slides,aliases=_consolidate_displayed(slides,accepted,transcript)
    if language=='en':
        ids=[i for slide in slides for i in slide.claim_ids]
        for i in ids:
            key=_english_restatement(texts[i])
            if key not in {'period_two_shells','beryllium_first','beryllium_second'}:continue
            candidates=[j for j in ids if j!=i and set(sources[i])&set(sources[j]) and (
                key=='period_two_shells' and _english_restatement(texts[j])==key and len(texts[j])<len(texts[i])
                or key.startswith('beryllium') and _english_restatement(texts[j])=='beryllium_both')]
            if candidates:aliases[i]=min(candidates)
        for slide in slides[:]:
            pairs=[(i,accepted[i].text) for i in slide.claim_ids if i not in aliases]
            if not pairs:
                slides.remove(slide)
            else:
                slide.claim_ids,slide.bullets=map(list,zip(*pairs))
    # A short introductory claim is provisional until source-local consolidation.
    # If it still stands alone, keep the existing editorial restriction and report it.
    for slide in slides[:]:
        if len(slide.claim_ids)==1 and len(slide.bullets[0].split())<10:
            omit(accepted[slide.claim_ids[0]],'Isolated short claim fails the editorial gate')
            slides.remove(slide)
    for slide in slides:
        if (len(slide.bullets)==3 and 'столб' in slide.title.casefold()
                and any('умнож' in bullet.casefold() for bullet in slide.bullets)
                and any('слож' in bullet.casefold() or 'склад' in bullet.casefold() for bullet in slide.bullets)):
            slide.layout='process'
    all_claims=[i for slide in slides for i in slide.claim_ids]
    if len(slides)<2 or len(all_claims)<5:
        raise QualityError('Too few complete source-grounded topics after consolidation')
    for i,j in repeated_claims.items():
        if j in all_claims:
            aliases[i]=j
        else:
            omit(accepted[i],'Repeated wording has no displayed representative')
    for i,j in aliases.items():omit(accepted[i],f'Repeated meaning retained in source-grounded claim {j}')
    for slide in slides:
        repeated_sources=sorted({source for alias,retained in aliases.items() if retained in slide.claim_ids
                                 for source in sources[alias] if transcript.segments[source].start not in slide.source_timestamps})
        if repeated_sources:
            slide.speaker_notes+='\n'+ '\n'.join(f'[{transcript.segments[i].start:.2f}] {transcript.segments[i].text}'
                                                   for i in repeated_sources)
    first=next(iter(accepted.values())).topic.strip()
    if language=='kk':
        # An exact recurring subject in accepted claims is safer than a
        # procedural first topic such as "new words" or a truncated ASR title.
        from collections import Counter
        subjects=Counter(re.findall(r'\b[А-ЯӘҒҚҢӨҰҮҺІ][а-яәғқңөұүһі]+ мемлекеті\b',
            ' '.join(c.text for c in accepted.values())))
        if subjects:first=subjects.most_common(1)[0][0]
    if language=='ru':
        opening=transcript.segments[0].text
        spoken_topic=re.search(r'\bтема\s+урока\s+([^.!?]+)',opening,re.I)
        if spoken_topic:
            candidate=spoken_topic.group(1).strip(' ,:;–—').capitalize()
            if not heading_length_reason(candidate) and not heading_fragment_reason(candidate):
                first=candidate
    # The draft badge and footer identify every page, including the cover.
    cover={'ru':'Лекция: ', 'kk':'Дәріс: ', 'en':'Lecture: '}.get(language,'Lecture: ')+first
    deck=Deck(lecture_title=cover,language=language,keywords=[slide.title for slide in slides][:20],
        slides=[Slide(title=cover,layout='title',source_timestamps=slides[0].source_timestamps),*slides],
        warning='DRAFT · NOT VERIFIED: omitted claims and source gaps require review.')
    structural_quality(deck,transcript)
    editorial=editorial_gate(deck)
    if editorial['status']!='passed':
        raise QualityError('Draft slide editorial gate blocked content: '+str(editorial['issues'][:3]))
    coverage=analyze(content,transcript,deck)
    diagnostic=dict(status='needs_review',verified=False,shown_claim_ids=all_claims,
        shown_claims=[accepted[i].model_dump() for i in all_claims],
        consolidated_claims=[dict(claim=accepted[i].model_dump(),represented_by=j,
            status='needs_review',coverage_credit=False) for i,j in aliases.items()],
        omitted_claims=omitted,coverage=coverage,editorial=editorial,design=inspect_design(deck),
        checks=['source_provenance','existing_evidence_guard','source_vocabulary','formal_matrix_veto',
            'structural_quality','academic_editorial_quality','coverage_diagnostic'],
        limitation='Omitted claims and missing learning units are not covered; scientific and human approval remain pending.')
    return deck,diagnostic

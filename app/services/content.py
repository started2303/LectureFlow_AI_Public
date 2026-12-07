"""Verified concepts and semantic slide planning; no transcript-copy fallback."""
import json
import re
from difflib import SequenceMatcher
from app.config import settings
from app.models.schemas import Deck,Slide
from app.models.content import ConceptBatch,Concept,VerifiedLecture,SemanticDeck,SemanticSlide,SlideIdeas,SlideTitle,Review,QualityReport,QualityError,StructureError
from app.services.cleaning import transcript_gate,UNCERTAIN,KNOWN_CORRUPTION,batches_with_ids
from app.services.llm import request_json,numbers,validate_sources,review_claims,language_system
from app.services.numeric_evidence import numeric_guard,formula_guard
from app.services.grounding import near_duplicate


def normalized(text):
    return ' '.join(re.findall(r'\w+',text.casefold()))


def evidence_guard(text,source):
    numeric_guard(text,source)
    formula_guard(text,source)
    if UNCERTAIN in text or KNOWN_CORRUPTION.search(text):raise ValueError('Unclear ASR fragment cannot be used in presentation')


def extract_content(transcript,progress=lambda *_:None,audit=lambda _:None):
    usable=dict(transcript_gate(transcript));concepts=[];findings=[]
    batches=list(batches_with_ids(transcript,2000))
    for done,batch in enumerate(batches,1):
        progress(done-1,len(batches))
        source={i:s for i,s in batch if i in usable}
        if not source:continue
        data=[dict(source_id=i,text=s.text) for i,s in source.items()]
        def validate(value):
            for item in value.concepts:
                if any(i not in source for i in item.source_ids):raise ValueError('Use source_id values from this batch only')
        draft=request_json(ConceptBatch,'Түзетілген дәріс мәтінінен 2–6 маңызды ұғымды немесе мазмұнды тақырыпты анықта. '
            'Әр ұғым: қысқа академиялық name, түсінікті explanation, дәлел болатын source_ids. '
            'Кіріспе сәлемдесу, толтырма сөз, жеке сан немесе аяқталмаған сөйлемді ұғым етпе. '
            'Тек нақты айтылған мысалды example өрісіне жаз; болмаған жағдайда бос жол. '
            'Формула сенімді түрде мәтінде жазылғанда ғана formula толтыр, ауызша түсініксіз индекстерден теңдеу құрастырма. '
            'Бірдей анықтамаларды қайталама. Шығыс тілі: '+transcript.language+'\n'+json.dumps(data,ensure_ascii=False),validate,
            system=language_system(transcript.language))
        audit(dict(batch=done,stage='draft',source=data,concepts=draft.model_dump()))
        accepted=[]
        for item in draft.concepts:
            quote=' '.join(source[i].text for i in item.source_ids)
            try:
                evidence_guard(item.name+' '+item.explanation+' '+item.example,quote)
                if item.formula and re.sub(r'\s+','',item.formula) not in re.sub(r'\s+','',quote):raise ValueError('Only verbatim, reliably present formulas are permitted; preserve operators and letter case')
            except ValueError as exc:
                findings.append('Rejected concept '+item.name+': '+str(exc))
                audit(dict(batch=done,stage='evidence_rejection',concept=item.model_dump(),reason=str(exc)))
                continue
            accepted.append(item)
        draft=draft.model_copy(update={'concepts':accepted})
        if not accepted:continue
        review_data=[dict(item_id=i,claim=item.model_dump(),evidence=[source[s].text for s in item.source_ids]) for i,item in enumerate(draft.concepts)]
        review=review_claims(review_data,'Check definitions and terminology; reject misleading, incomprehensible or grammatically meaningless claims. Do not use external general knowledge to fill gaps.')
        audit(dict(batch=done,stage='review',candidates=review_data,review=review.model_dump()))
        if any(issue.item_id>=len(draft.concepts) for issue in review.issues):raise QualityError('Ұғымдарды тексеруші жарамсыз нөмір қайтарды.')
        rejected={issue.item_id for issue in review.issues}
        findings.extend(issue.reason for issue in review.issues)
        for index,item in enumerate(draft.concepts):
            if index in rejected:continue
            if any(SequenceMatcher(None,normalized(item.name),normalized(c.name)).ratio()>.88
                   and SequenceMatcher(None,normalized(item.explanation),normalized(c.explanation)).ratio()>.88
                   for c in concepts):continue
            concepts.append(Concept(**item.model_dump(),id=len(concepts),source_timestamps=[source[i].start for i in item.source_ids],source_quotes=[source[i].text for i in item.source_ids]))
        progress(done,len(batches))
    if len(concepts)<3:raise QualityError('Дәрістен жеткілікті сенімді ұғым табылмады. Түзетілген мәтінді тексеріңіз; нашар презентация жасалған жоқ.')
    return VerifiedLecture(language=transcript.language,concepts=concepts,excluded_segments=[i for i in range(len(transcript.segments)) if i not in usable],review_findings=findings)


def structural_quality(deck,transcript,education=None):
    from app.services.slides import body_font
    validate_sources(deck,transcript,education)
    previous=[];titles=[];duplicated_main_ideas=[]
    for slide in deck.slides:
        title=normalized(slide.title)
        if title in titles:raise ValueError('Duplicate normalized slide title')
        titles.append(title)
        if slide.layout=='title' and not slide.bullets:
            continue
        if slide.layout=='references' or slide.recap:continue
        if slide.origin=='supplement':
            body_font(slide,False)
            continue
        if len(slide.title.split())>10 or len(slide.title)>70:raise ValueError('Title is a sentence fragment or too long; write a short topic heading')
        if not (1 if slide.claim_ids else 2)<=len(slide.bullets)<=4:raise ValueError('Each slide needs substantive supported claims')
        evidence_guard(slide.title+' '+slide.summary+' '+' '.join(slide.bullets),' '.join(s.text for s in transcript.segments if s.start in slide.source_timestamps))
        for bullet in slide.bullets:
            if len(bullet)>170 or len(bullet.split())>28:raise ValueError('Bullet is too long; summarize one idea')
            key=normalized(bullet)
            if SequenceMatcher(None,key,normalized(slide.summary)).ratio()>.92:
                duplicated_main_ideas.append(dict(title=slide.title,main_idea=slide.summary,bullet=bullet))
            if any(near_duplicate(bullet,old) for old in previous):raise ValueError('Repeated or near-duplicate bullet across slides')
            previous.append(bullet)
        body_font(slide,slide.image_timestamp is not None)
    if duplicated_main_ideas:raise ValueError('These main_idea fields duplicate bullets. Rewrite ALL listed main_idea fields as broader takeaways; keep bullets as concrete supporting details: '+json.dumps(duplicated_main_ideas,ensure_ascii=False))


def repair_duplicate_ideas(plan,content,language):
    """Edit only repeated takeaways with local inference, then validate normally.

    A definition echoed as both takeaway and bullet caused three whole-deck
    retries on the real lecture. No facts, citations or bullets are substituted.
    """
    concepts={c.id:c for c in content.concepts}
    targets={i:s for i,s in enumerate(plan.slides) if any(
        SequenceMatcher(None,normalized(s.main_idea),normalized(b.text)).ratio()>.92 for b in s.bullets)}
    if not targets:return
    payload=[dict(slide_index=i,title=s.title,main_idea=s.main_idea,
                  bullets=[b.text for b in s.bullets],
                  evidence=[concepts[c].model_dump() for c in dict.fromkeys(c for b in s.bullets for c in b.concept_ids)])
             for i,s in targets.items()]
    # A batch of nine repairs repeatedly left the same two copied definitions
    # untouched in the real lecture. Give each wording edit its own small task.
    for record in payload:
        index=record['slide_index']
        grammar=SlideIdeas.model_json_schema()
        grammar['$defs']['SlideIdea']['properties']['slide_index']['enum']=[index]
        grammar['properties']['ideas'].update(minItems=1,maxItems=1)
        def validate_one(value):
            if [item.slide_index for item in value.ideas]!=[index]:
                raise ValueError('Return only the requested slide_index')
            if any(SequenceMatcher(None,normalized(value.ideas[0].main_idea),normalized(b.text)).ratio()>.92
                   for b in targets[index].bullets):
                raise ValueError('The takeaway still repeats a bullet. Rephrase the overall topic in your own words, without copying a definition.')
        revised=request_json(SlideIdeas,'Rewrite ONLY the main_idea of this ONE slide in your own words. '
            'Write one short overarching statement, at most 12 words, using only the cited evidence. '
            'The bullets remain visible separately: do not copy or closely echo any bullet. '
            'Do not add facts, numbers or examples. Language: '+language+'\n'+json.dumps([record],ensure_ascii=False),
            validate_one,format_schema=grammar,system=language_system(language))
        targets[index].main_idea=revised.ideas[0].main_idea


def evidence_groups(ids,concepts,limit=8):
    """Partition whole verified concepts; never truncate their evidence lists."""
    groups=[];group=[];sources=set()
    for concept_id in dict.fromkeys(ids):
        if concept_id not in concepts:raise ValueError('Unknown concept_id')
        required=set(concepts[concept_id].source_ids)
        if len(required)>limit:raise ValueError('A verified concept exceeds the evidence budget')
        if group and len(sources|required)>limit:
            groups.append(group);group=[];sources=set()
        group.append(concept_id);sources|=required
    if group:groups.append(group)
    return groups


def repair_duplicate_titles(plan,content,language):
    """Қайталанған тақырыпты ғана өзгертеді, тезистер мен дәлелдер сақталады."""
    concepts={c.id:c for c in content.concepts}
    used={normalized(plan.lecture_title)}
    for slide in plan.slides:
        if normalized(slide.title) not in used:
            used.add(normalized(slide.title));continue
        ids=list(dict.fromkeys(i for b in slide.bullets for i in b.concept_ids))
        evidence=[concepts[i] for i in ids]
        def validate(value):
            if normalized(value.title) in used or len(value.title.split())>10:
                raise ValueError('Use a short specific title different from every existing title')
            evidence_guard(value.title,' '.join(q for c in evidence for q in c.source_quotes))
        revised=request_json(SlideTitle,'Rewrite ONLY this duplicated slide title as a specific topic heading. '
            'Keep its actual subject and supported meaning. Do not add facts, numbers or formulas. '
            'The lecture title is reserved for the cover. Avoid all reserved titles. Output language: '+language+'.\n'+
            json.dumps(dict(slide=slide.model_dump(),verified_concepts=[dict(name=c.name,explanation=c.explanation) for c in evidence],
                            reserved_titles=sorted(used)),ensure_ascii=False),validate,system=language_system(language))
        slide.title=revised.title;used.add(normalized(slide.title))


def repair_evidence_budget(plan,content,language):
    concepts={c.id:c for c in content.concepts};revised=[]
    for slide in plan.slides:
        ids=list(dict.fromkeys(i for b in slide.bullets for i in b.concept_ids))
        groups=evidence_groups(ids,concepts)
        if len(groups)==1:
            revised.append(slide);continue
        for group in groups:
            grammar=SemanticSlide.model_json_schema()
            grammar['properties']['layout']['enum']=['definition','explanation','comparison','process','takeaways','conclusion']
            grammar['properties']['bullets'].update(minItems=2,maxItems=2)
            grammar['$defs']['BulletDraft']['properties']['concept_ids']['items']['enum']=group
            evidence=[concepts[i].model_dump() for i in group]
            def validate(value):
                if value.layout=='title':raise ValueError('Use a content layout, not a title layout')
                used=[i for b in value.bullets for i in b.concept_ids]
                if not used or any(i not in group for i in used):raise ValueError('Use only this split group')
                for bullet in value.bullets:
                    evidence_guard(bullet.text,' '.join(q for i in bullet.concept_ids for q in concepts[i].source_quotes))
                if any(SequenceMatcher(None,normalized(left.text),normalized(right.text)).ratio()>.88
                       for i,left in enumerate(value.bullets) for right in value.bullets[i+1:]):
                    raise ValueError('Use distinct supported points in this split slide; do not repeat the same claim')
            part=request_json(SemanticSlide,'Split an overloaded educational slide into a focused subtopic. '
                'Write only ONE slide for this evidence group: a short subject title, a broader takeaway, '
                '2–4 distinct concise bullets, and an appropriate layout. Do not copy a bullet as the takeaway. '
                'Derive the subject from the supplied group; the original topic may describe OTHER removed concepts. '
                'Use only facts stated in source_quotes. source_ids and source_timestamps are metadata, never educational facts. '
                'Do not invent examples or infer numerical values that were not spoken. '
                'Preserve facts and use only the supplied concept_ids. Language: '+language+
                '\nOriginal topic: '+slide.title+'\n'+json.dumps(evidence,ensure_ascii=False),validate,format_schema=grammar,
                system=language_system(language))
            revised.append(part)
    if len(revised)>24:raise ValueError('Evidence-safe storyboard exceeds 24 slides; narrow the topic or split the lecture')
    plan.slides=revised


def generate_deck(content,transcript,language):
    from app.services.languages import check_script,verify_deck_language
    language_report={}
    concepts={c.id:c for c in content.concepts}
    coverage=[]
    end=transcript.segments[-1].end
    reliable=[s for _,s in transcript_gate(transcript)]
    for index in range(3):
        start,stop=end*index/3,end*(index+1)/3
        eligible=[s for s in reliable if start<=s.start<stop]
        if sum(len(s.text) for s in eligible)<120:continue
        ids=[c.id for c in content.concepts if any(start<=t<stop for t in c.source_timestamps)]
        if not ids:
            raise QualityError(f'No verified concepts represent substantive lecture section {start:.0f}–{stop:.0f} seconds. Recheck concept extraction; do not invent missing material.')
        coverage.append(dict(start_seconds=round(start,2),end_seconds=round(stop,2),candidate_concept_ids=ids))
    def build(plan):
        slides=[]
        for item in plan.slides:
            if item.layout=='title':
                raise ValueError('The content plan must not include a title slide; the application adds it separately')
            used=[]
            for bullet in item.bullets:
                if any(i not in concepts for i in bullet.concept_ids):raise ValueError('Unknown concept_id')
                cited=[concepts[i] for i in bullet.concept_ids]
                evidence_guard(bullet.text,' '.join(q for c in cited for q in c.source_quotes))
                used.extend(cited)
            source_ids=list(dict.fromkeys(i for c in used for i in c.source_ids))
            if len(source_ids)>8:raise ValueError(f'Too many evidence segments in slide "{item.title}": concept_ids={list(dict.fromkeys(c.id for c in used))}, source_ids={source_ids}. Limit: 8 distinct source_ids. Use fewer concepts on this slide or split it; do not reuse concepts on other slides.')
            notes='\n'.join(f'[{transcript.segments[i].start:.2f}] {transcript.segments[i].text}' for i in source_ids)[:1800]
            formula=next((c.formula for c in used if c.formula),'')
            slides.append(Slide(title=item.title,summary=item.main_idea,bullets=[b.text for b in item.bullets],source_timestamps=[transcript.segments[i].start for i in source_ids],speaker_notes=notes,
                layout='formula' if formula else item.layout,formula=formula))
        subtitle={'kk':'Бейнедәріс негізіндегі академиялық презентация',
                  'ru':'Академическая презентация по видеолекции',
                  'en':'Academic presentation based on the video lecture'}[language]
        cover=Slide(title=plan.lecture_title,summary=subtitle,bullets=[],layout='title',
                    source_timestamps=slides[0].source_timestamps)
        return Deck(lecture_title=plan.lecture_title,language=language,keywords=list(dict.fromkeys(s.title for s in plan.slides))[:20],slides=[cover,*slides])
    def validate(plan):
        nonlocal language_report
        check_script(plan.lecture_title+' '+' '.join(s.title+' '+s.main_idea+' '+' '.join(b.text for b in s.bullets) for s in plan.slides),language)
        repair_evidence_budget(plan,content,language)
        repair_duplicate_titles(plan,content,language)
        # Validate references before requesting a narrowly scoped wording edit.
        build(plan)
        repair_duplicate_ideas(plan,content,language)
        deck=build(plan);structural_quality(deck,transcript)
        # Evaluate population from the transcript, not the accepted concepts:
        # otherwise dropping all concepts from the ending hides that omission.
        end=transcript.segments[-1].end
        reliable=[s for _,s in transcript_gate(transcript)]
        for index in range(3):
            eligible=[s for s in reliable if end*index/3<=s.start<end*(index+1)/3]
            if sum(len(s.text) for s in eligible)>=120 and not any(end*index/3<=t<end*(index+1)/3 for slide in deck.slides for t in slide.source_timestamps):raise ValueError('The deck omits a substantive temporal section of the lecture')
        validate_semantics(plan,content,language)
        language_report=verify_deck_language(deck)
    from app.services.languages import language_name
    prompt='''Create a substantive academic presentation from the verified concepts below.
Summarize their meaning, do not copy transcript fragments. Each slide needs one overarching main_idea,
a short topic title and two distinct concise bullets. Each bullet must cite exactly one supporting concept_id.
The main_idea describes the broader topic and must not copy or closely repeat any bullet.
Do not invent facts, examples, formulas or conclusions. Do not turn incomplete words into titles.
Choose 2–19 content slides according to actual content. Do not pad the presentation or repeat definitions.
The application adds a separate title slide from lecture_title. Do NOT generate a cover, title layout, or an introductory slide that repeats a later definition.
Use specific content slide titles that differ from lecture_title.
Choose different appropriate content layouts: definition, explanation, comparison, process, takeaways or conclusion.
Revisit a concept only to explain a genuinely different aspect; do not repeat a claim across slides.
Each slide may cite at most 8 distinct source_ids across its concepts.
source_ids and source_timestamps are provenance metadata, not lecture facts: do not copy them into slide text. Choose fewer concepts when their combined sources exceed the limit.
Cover EVERY required temporal section using at least one of its candidate_concept_ids. Preserve later sections, not only introductory definitions.
Preserve the logical relation between definitions, operations and supported examples. Do not guess unclear indices.
Write the lecture_title, every slide title, main_idea and bullet in '''+language_name(language)+' ('+language+').\nRequired coverage: '+json.dumps(coverage,ensure_ascii=False)+'\nVerified concepts: '+json.dumps([c.model_dump(include={'id','name','explanation','example','formula','source_ids','source_timestamps'}) for c in content.concepts],ensure_ascii=False)
    # Keep each generated slide focused for the local model: two concise
    # points, each grounded in one verified concept. Manual slides still accept
    # the existing 2–4 bullets. The ordinary source/coverage/review gates apply.
    grammar=SemanticDeck.model_json_schema()
    grammar['properties']['slides'].update(maxItems=19)
    grammar['$defs']['SemanticSlide']['properties']['layout']['enum']=['definition','explanation','comparison','process','takeaways','conclusion']
    grammar['$defs']['SemanticSlide']['properties']['bullets'].update(minItems=2,maxItems=2)
    grammar['$defs']['BulletDraft']['properties']['concept_ids'].update(maxItems=1)
    try:
        plan=request_json(SemanticDeck,prompt,validate,format_schema=grammar,system=language_system(language))
        deck=build(plan)
    except QualityError:
        raise
    except (ValueError,KeyError) as exc:
        raise StructureError('Презентация құрылымын автоматты түзету аяқталмады. Мәтін сақталған; слайдтарды қайта жасаңыз. '+str(exc)[:350]) from exc
    report=QualityReport(status='passed',issues=[],checks=['source_ids','numbers_and_formulas','unclear_text_exclusion','unique_titles','cross_slide_duplicates','readable_layout','temporal_coverage','independent_semantic_review'],generator_model=settings.ollama_model,verifier_model=settings.verification_model)
    report.language_report=language_report
    report.checks.append('requested_output_language')
    return deck,report


def validate_semantics(plan,content,language=None):
    concepts={c.id:c for c in content.concepts}
    payload=[]
    for index,slide in enumerate(plan.slides):
        ids=list(dict.fromkeys(i for b in slide.bullets for i in b.concept_ids))
        payload.append(dict(item_id=index,claim=slide.model_dump(),evidence=[concepts[i].model_dump() for i in ids]))
    payload.append(dict(item_id=len(plan.slides),claim={'lecture_title':plan.lecture_title},
        evidence=[c.name+': '+c.explanation for c in content.concepts[:12]]))
    review=review_claims(payload,'Evaluate slide quality too: title must match its text, main idea and bullets must be clear, distinct, natural academic language ('+(language or content.language)+'). Reject incomplete sentences, meaningless wording, unsupported definitions, conclusions or formulas.')
    if review.issues:raise QualityError('; '.join(f'Слайд {i.item_id+1}: {i.reason}' for i in review.issues))

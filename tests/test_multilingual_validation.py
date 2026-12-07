"""Fixtures exercise validation, not real ASR or model accuracy."""
import json
import httpx
import pytest
from pydantic import ValidationError
from app.models.claims import ClaimBatch,ClaimTranslations,ClaimDraft,AtomicClaim,ClaimAssignments,DuplicateClaims
from app.models.content import Review,VerifiedLecture
from app.models.schemas import Transcript,Segment
from app.services import llm,atomic_content as engine
from app.services.content import evidence_guard
from app.services.numeric_evidence import mentions,unsupported_mentions
from app.services.structured_output import parse_model_json
from app.services.claim_translation import translate_claims

RU='Первое число – это количество строк, второе число – количество столбцов.'
KK='Бірінші сан - бұл қатарлар саны, екінші сан - бұл бағаналар саны.'


def test_extraction_generation_schema_uses_final_draft_budgets(monkeypatch):
    monkeypatch.setattr('app.services.slide_critic.inspect_claims',lambda *a,**k:dict(findings=[]))
    transcript,claims,_=registry()
    calls=[]
    def request(schema,prompt,validator=lambda _:None,**kwargs):
        if schema==DuplicateClaims:return schema(groups=[])
        grammar=kwargs['format_schema']
        properties=grammar['$defs']['ClaimCandidate']['properties']
        assert (properties['text']['minLength'],properties['text']['maxLength'])==(12,170)
        unit_title=grammar['$defs']['LearningUnit']['properties']['title']
        assert (unit_title['minLength'],unit_title['maxLength'])==(3,65)
        assert set(properties)=={'unit_id','text','source_ids'}
        assert properties['source_ids']['items']['enum']==list(range(len(transcript.segments)))
        calls.append(grammar)
        value=schema(units=[dict(title=c.topic,kind=c.kind,source_ids=c.source_ids) for c in claims.values()],
                     claims=[dict(unit_id=i,text=c.text,source_ids=c.source_ids) for i,c in enumerate(claims.values())])
        validator(value)
        return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**kw:Review(issues=[]))
    result=engine.extract_content(transcript)
    assert calls and len(result.claims)>=3


@pytest.mark.parametrize('source,claim',[
    (RU,KK),(KK,RU),
    ('Первое число','Бірінші сан'),('Второе число','Екінші сан'),
    ('Бірінші элемент','Первый элемент'),('First element','Бірінші элемент'),
    ('second number','Второе число'),('Второй элемент','2nd element'),
    ('1-я строка','Бірінші жол'),('row 2','Вторая строка'),
    ('Матрица содержит две строки.','Матрицада екі жол бар.'),
    ('Матрицада үш баған бар.','Матрица содержит три столбца.'),
    ('Probability is 2.5 percent.','Вероятность 2,50%.'),
    ('Дата 27.10.2026','Date 2026-10-27'),
    ('The value is minus three.','Значение равно −3.'),
    ('Twenty first element','Жиырма бірінші элемент'),('Размер 2x3','Өлшем 2х3'),
    ('Третье число','Үшінші сан'),('Четвёртый элемент','Төртінші элемент')])
def test_equivalent_multilingual_numeric_mentions(source,claim):
    evidence_guard(claim,source)


@pytest.mark.parametrize('source,claim',[
    ('Матрица содержит 2 строки.','Матрица содержит 3 строки.'),
    ('Матрица — таблица чисел.','Матрица содержит 999 элементов.'),
    ('First element','Two elements'),('Екінші сан','Два числа'),
    ('Two elements','Second element'),('Второй столбец','Second row'),
    ('Вероятность 2%.','Вероятность 2.'),('Value 2','Value 2%'),
    ('Date 2026-10-27','Date 2026-10-28'),
    ('Матрица содержит 12 элементов.','Элемент a_12.'),
    ('Элемент a_12.','Элемент a_21.'),
    ('Value -3','Value 3'),('A+B=C','A-B=C'),('A=B','a=B'),
    ('A=B','A=C'),('x<y','x>y'),('A+B','A-B'),
    ('a_12','b_12'),('a_12','A_12'),('A²','A³'),('A²','B²'),
    ('2 rows and 3 columns','3 rows and 2 columns'),('Размер 2x3','Өлшем 3х2')])
def test_invented_values_roles_dates_percentages_and_formulas_blocked(source,claim):
    with pytest.raises(ValueError):evidence_guard(claim,source)


def test_deterministic_comparison_cache_is_keyed_by_both_texts():
    unsupported_mentions.cache_clear()
    evidence_guard(KK,RU);evidence_guard(KK,RU)
    assert unsupported_mentions.cache_info().hits==1
    with pytest.raises(ValueError):evidence_guard(KK,'Нет числовых обозначений.')
    assert unsupported_mentions.cache_info().misses==2
    assert all(m.role=='ordinal' for m in mentions(KK))


def draft(**changes):
    return dict(text='Матрица представляет таблицу чисел.',topic='Матрица',kind='definition',source_ids=[0],**changes)


def test_partial_structured_claims_preserve_valid_neighbours_and_unicode():
    good=draft();bad={**good};bad.pop('source_ids')
    value=ClaimBatch.model_validate({'claims':[good,bad,{**good,'source_ids':[True]},
        {**good,'source_ids':[0,0]},{**good,'source_ids':[0,1,2,3,4]}]})
    assert len(value.claims)==2 and len(value._rejections)==3
    assert value.claims[1].source_ids==[0]
    assert 'rejections' not in value.model_dump_json()
    assert 'ClaimCandidate' in value.model_json_schema()['$defs']
    value=ClaimTranslations.model_validate({'claims':[{'claim_id':0,'text':KK},{'claim_id':1}]})
    assert value.claims[0].text==KK and len(value._rejections)==1


@pytest.mark.parametrize('ids',[[True],['0'],[-1],[],[0,1,2,3,4]])
def test_ids_are_strict_bounded_and_never_fabricated(ids):
    with pytest.raises(ValidationError):ClaimDraft(**{**draft(),'source_ids':ids})


def test_four_adjacent_citations_are_retained_for_a_context_bound_algorithm():
    assert ClaimDraft(**{**draft(),'source_ids':[0,1,2,3]}).source_ids==[0,1,2,3]


@pytest.mark.parametrize('text',[
    '{"claims": [', '{"claims":[],"claims":[]}', '{"claims":NaN}',
    'Here is JSON: {"claims":[]}', '{"claims":[{"text":"unfinished}]}'])
def test_ambiguous_or_incomplete_json_is_not_reconstructed(text):
    with pytest.raises(ValueError):parse_model_json(text)


def test_only_lossless_fence_bom_transport_cleanup():
    content='\ufeff```json\n'+json.dumps({'claims':[dict(claim_id=0,text=KK)]},ensure_ascii=False)+'\n```'
    assert ClaimTranslations.model_validate(parse_model_json(content)).claims[0].text==KK


def test_json_transport_missing_fields_retry_is_bounded(monkeypatch):
    calls=[]
    def post(self,path,**kwargs):
        calls.append(kwargs['json'])
        body={'done_reason':'length','message':{'content':'{"claims":['}} if len(calls)==1 else {}
        return httpx.Response(200,json=body,request=httpx.Request('POST','http://127.0.0.1:11434'+path))
    monkeypatch.setattr(httpx.Client,'post',post)
    with pytest.raises(ValueError,match='missing message'):
        llm.request_json(ClaimTranslations,'fixture',max_attempts=2)
    assert len(calls)==2


def registry():
    pairs=[(RU,KK),('Матрица представляет таблицу чисел.','Матрица сандар кестесі болып табылады.'),
        ('Матрица содержит строки и столбцы.','Матрицада жолдар мен бағандар бар.'),
        ('Матрицы обозначают заглавными буквами.','Матрицалар бас әріптермен белгіленеді.')]
    transcript=Transcript(language='ru',device='fixture',model='fixture',segments=[Segment(start=i*10,end=i*10+8,text=s) for i,(s,_) in enumerate(pairs)])
    claims={i:AtomicClaim(id=i,text=s,topic='Матрицы',kind='definition',source_ids=[i],source_timestamps=[i*10],source_quotes=[s]) for i,(s,_) in enumerate(pairs)}
    return transcript,claims,{i:t for i,(_,t) in enumerate(pairs)}


@pytest.mark.parametrize('repair_success',[True,False])
def test_one_bad_translation_is_repaired_once_or_excluded_others_survive(monkeypatch,repair_success):
    _,claims,texts=registry();requests=[]
    def request(schema,prompt,validator,**kwargs):
        ids=[v['claim_id'] for v in json.loads(prompt.split('\n')[1])]
        requests.append(ids)
        assert schema==ClaimTranslations
        assert ids==([0,1,2,3] if len(requests)==1 else [3])
        values={i:texts[i] for i in ids}
        if len(requests)==1 or not repair_success:values[3]='Матрицада 999 элемент бар.'
        result=schema(claims=[dict(claim_id=i,text=t) for i,t in values.items()]);validator(result);return result
    monkeypatch.setattr(llm,'request_json',request)
    def review(items,*a,**kw):
        assert all('999' not in item['claim'] for item in items)
        assert kw['scientific'] is True
        return Review(issues=[])
    monkeypatch.setattr(llm,'review_claims',review)
    accepted,report=translate_claims(claims,'kk')
    assert requests==[[0,1,2,3],[3]] and accepted[0]==KK
    assert set(accepted)==({0,1,2,3} if repair_success else {0,1,2})
    assert report['excluded_claim_ids']==([] if repair_success else [3])
    assert claims[3].source_ids==[3] and claims[3].text.startswith('Матрицы')


def test_semantic_role_swap_cannot_be_accepted_by_numeric_equivalence(monkeypatch):
    _,claims,texts=registry()
    claims={0:claims[0]};swapped='Бірінші сан бағандар саны, екінші сан жолдар саны.'
    monkeypatch.setattr(llm,'request_json',lambda schema,*a,**kw:schema(claims=[dict(claim_id=0,text=swapped)]))
    reviews=[]
    def review(items,*a,**kw):
        reviews.extend(items)
        return Review(issues=[dict(item_id=0,reason='Row/column roles swapped')])
    monkeypatch.setattr(llm,'review_claims',review)
    accepted,report=translate_claims(claims,'kk')
    assert accepted=={} and report['excluded_claim_ids']==[0] and len(reviews)==2


def test_failed_translation_does_not_abort_other_slides(monkeypatch):
    monkeypatch.setattr('app.services.slide_critic.inspect_claims',lambda *a,**k:dict(findings=[]))
    transcript,claims,texts=registry();calls=[]
    def request(schema,prompt,validator,**kwargs):
        if schema==ClaimTranslations:
            ids=[v['claim_id'] for v in json.loads(prompt.split('\n')[1])];calls.append(ids)
            value=schema(claims=[dict(claim_id=i,text=texts[i] if i!=3 else 'Матрицада 999 элемент бар.') for i in ids])
        else:
            assert schema==ClaimAssignments
            value=schema(lecture_title='Матрицалар',assignments={'0':0,'1':0,'2':1},headings={'0':'Матрицаның анықтамасы','1':'Матрицаның құрылымы'})
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**kw:Review(issues=[]))
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='kk'))
    content=VerifiedLecture(language='ru',concepts=[],claims=list(claims.values()),excluded_segments=[])
    deck,quality=engine.generate_deck(content,transcript,'kk')
    # Claim 2 (one short assertion) may be attached to the adjacent validated
    # same-subject slide; the excluded translation still never appears.
    assert KK in deck.slides[1].bullets and len(deck.slides) in {2,3}
    assert all('999' not in b for s in deck.slides for b in s.bullets)
    assert quality.claim_report['used_ids']==[0,1,2]
    assert quality.claim_report['translation_validation']['excluded_claim_ids']==[3]
    assert deck.warning
    assert calls==[[0,1,2,3],[3]] and len(content.claims)==4


def test_unknown_source_id_isolated_before_context_or_review(monkeypatch):
    from app.services import slide_critic
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**kw:dict(findings=[],reviewed_ids=[]))
    texts=['A matrix contains numbers.','A matrix contains rows.','A matrix contains columns.']
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[Segment(start=i*10,end=i*10+8,text=t+' '+t) for i,t in enumerate(texts)])
    def request(schema,prompt,validator=lambda _:None,**kwargs):
        if schema==DuplicateClaims:return schema(groups=[])
        value=ClaimBatch(claims=[{**draft(),'text':t,'topic':'Matrix','source_ids':[i]} for i,t in enumerate(texts)]+
            [{**draft(),'source_ids':[999]}])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**kw:Review(issues=[]))
    result=engine.extract_content(transcript)
    assert len(result.claims)==3 and all(999 not in c.source_ids for c in result.claims)
    assert any('source_id' in f for f in result.review_findings)


def test_existing_id_with_fabricated_quote_cannot_reach_planning():
    transcript,claims,_=registry()
    claims[0].source_quotes=['Invented evidence']
    content=VerifiedLecture(language='ru',concepts=[],claims=list(claims.values()),excluded_segments=[])
    with pytest.raises(ValueError,match='immutable source'):engine.generate_deck(content,transcript,'kk')


def test_semantic_cache_does_not_reuse_different_evidence_or_policy(monkeypatch):
    calls=[]
    monkeypatch.setattr(llm,'_review_claims',lambda *a,**kw:(calls.append((a,kw)) or Review(issues=[])))
    data=[dict(item_id=0,claim='The first number gives the row count.',evidence=['Первое число определяет число строк.'])]
    with llm.model_session():
        llm.review_claims(data,scientific=True);llm.review_claims(data,scientific=True)
        llm.review_claims(data,scientific=False)
        llm.review_claims([{**data[0],'evidence':['Второе число определяет число столбцов.']}],scientific=True)
    assert len(calls)==3


def test_closed_label_equivalence_never_authorizes_a_full_assertion(monkeypatch):
    calls=[]
    monkeypatch.setattr(llm,'_review_claims',lambda *a,**kw:(calls.append(a) or Review(issues=[])))
    llm.review_claims([dict(item_id=0,claim='Бірінші сан',evidence=['Первое число'])],'faithful translation')
    assert calls==[]
    llm.review_claims([dict(item_id=0,claim=KK,evidence=[RU])],'faithful translation')
    llm.review_claims([dict(item_id=0,claim='Бірінші сан',evidence=['Второе число'])],'faithful translation')
    llm.review_claims([dict(item_id=0,claim='Бірінші сан',evidence=['Первое число'])],'Is this a complete scientific assertion?',scientific=True)
    assert len(calls)==3


def test_partial_reviewer_json_marks_missing_item_not_entire_batch(monkeypatch):
    from app.models.content import GroundedDecisions
    def request(schema,prompt,validator,**kwargs):
        assert schema==GroundedDecisions
        result=schema.model_validate({'decisions':[
            dict(item_id=0,verdict='supported',reason='Source matches',evidence_ids=[0]),
            dict(item_id=1,verdict='supported',reason='Source matches',evidence_ids=[1]),
            dict(item_id=2,verdict='supported',reason='Invalid boolean ID',evidence_ids=[True]),
            dict(item_id=999,verdict='supported',reason='Unknown item',evidence_ids=[2])]})
        validator(result);return result
    monkeypatch.setattr(llm,'request_json',request)
    result=llm.review_claims([dict(item_id=i,claim='A matrix contains numbers.',evidence=['A matrix contains numbers.']) for i in range(3)])
    assert [issue.item_id for issue in result.issues]==[2]


def test_ordinal_and_quantity_cannot_be_merged_as_duplicate_claims():
    assert not engine.same_claim('The first element is zero.','The one element is zero.')


def test_one_invalid_heading_repairs_only_that_slide(monkeypatch):
    from app.models.content import SlideTitle
    transcript,claims,_=registry();calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(schema)
        if schema==ClaimAssignments:
            value=schema(lecture_title='Матрицы',assignments={'0':0,'1':0,'2':1,'3':1},headings={'0':'Понятие 999','1':'Обозначение матрицы'})
        else:
            assert schema==SlideTitle and kwargs['max_attempts']==2
            value=SlideTitle(title='Понятие матрицы')
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    def review(items,*a,**kw):
        assert all('999' not in item['claim'] for item in items)
        return Review(issues=[])
    monkeypatch.setattr(llm,'review_claims',review)
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='ru'))
    content=VerifiedLecture(language='ru',concepts=[],claims=list(claims.values()),excluded_segments=[])
    deck,report=engine.generate_deck(content,transcript,'ru')
    assert calls==[ClaimAssignments,SlideTitle]
    assert [s.title for s in deck.slides[1:]]==['Понятие матрицы','Обозначение матрицы']
    assert [b for s in deck.slides for b in s.bullets]==[c.text for c in claims.values()]


def test_changing_one_claim_does_not_repeat_review_of_unchanged_neighbour(monkeypatch):
    calls=[]
    monkeypatch.setattr(llm,'_review_claims',lambda items,*a,**kw:(calls.append([i['item_id'] for i in items]) or Review(issues=[])))
    data=[dict(item_id=i,claim='A matrix contains numbers.',evidence=['A matrix contains numbers.']) for i in range(2)]
    with llm.model_session():
        llm.review_claims(data,'semantic facts')
        llm.review_claims([data[0],{**data[1],'claim':'A matrix contains rows.'}],'semantic facts')
    assert calls==[[0,1],[1]]


@pytest.mark.parametrize('source,translation',[
    ('Матрицей называется таблица произвольных элементов.','Матрица - бұл таңбасыз элементтердің кестесі.'),
    ('Матрицы будем брать в скобки и обозначать заглавными буквами.','Матрицаларды жанынан жазып, үлкен әріптермен белгілейміз.')])
def test_actual_artifact_mistranslations_are_independently_rejected(source,translation):
    from app.services.grounding import translation_term_guard
    with pytest.raises(ValueError,match='terminology'):translation_term_guard(translation,source)


@pytest.mark.parametrize('source,translation',[
    ('Матрицей называется таблица произвольных элементов.','Матрица — кез келген элементтерден тұратын кесте.'),
    ('Матрицы будем брать в скобки и обозначать заглавными буквами.','Матрицаларды жақшаға алып, бас әріптермен белгілейміз.'),
    ('This code has one line.','Бұл кодта бір жол бар.')])
def test_reviewed_term_translations_and_nonmathematical_polysemy(source,translation):
    from app.services.grounding import translation_term_guard
    translation_term_guard(translation,source)


def test_source_conflation_cannot_be_repaired_by_guessing_one_property():
    from app.services.academic_guard import validate_assertion
    source='Второе свойство операции над матрицами — это ассоциативность или распределительный закон.'
    with pytest.raises(ValueError,match='distinct properties'):validate_assertion(source,source)
    with pytest.raises(ValueError,match='distinct properties'):validate_assertion('Операция обладает ассоциативностью.',source)
    validate_assertion('Ассоциативность и дистрибутивность — разные свойства.','Ассоциативность и дистрибутивность — разные свойства.')


@pytest.mark.parametrize('left,right',[
    ('Матрица элементінің бірінші индексі матрица қатарының нөмірін білдіреді.','Матрица элементінің екінші индексі матрица бағанының нөмірін білдіреді.'),
    ('Матрица имеет n строк.','Матрица имеет m строк.'),
    ('A matrix in this example contains 2 rows.','A matrix in this example contains 2 columns.'),
    ('This matrix in the example is upper triangular.','This matrix in the example is lower triangular.')])
def test_similar_sentences_with_distinct_indices_symbols_or_properties_are_not_duplicates(left,right):
    from app.services.grounding import near_duplicate
    assert not near_duplicate(left,right)
    assert near_duplicate(left,left)


@pytest.mark.parametrize('source,bad,good',[
    ('Матрицей называется таблица произвольных элементов.','Матрица - бұл таңбасыз элементтердің кестесі.','Матрица — кез келген элементтерден тұратын кесте.'),
    ('Матрицы будем брать в скобки и обозначать заглавными буквами.','Матрицаларды жанынан жазып, үлкен әріптермен белгілейміз.','Матрицаларды жақшаға алып, бас әріптермен белгілейміз.')])
def test_actual_terminology_error_gets_one_source_bound_repair(monkeypatch,source,bad,good):
    original=AtomicClaim(id=0,text=source,topic='Матрица',kind='definition',source_ids=[7],source_timestamps=[35.66],source_quotes=[source])
    drafts=iter([bad,good]);calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(kwargs['max_attempts'])
        return schema(claims=[dict(claim_id=0,text=next(drafts))])
    monkeypatch.setattr(llm,'request_json',request)
    def review(items,*a,**kw):
        assert all(i['claim']==good for i in items)
        return Review(issues=[])
    monkeypatch.setattr(llm,'review_claims',review)
    texts,report=translate_claims({0:original},'kk')
    assert texts=={0:good} and report['excluded_claim_ids']==[]
    assert calls==[2,1] and original.source_ids==[7]


def test_ambiguous_property_is_excluded_without_discarding_other_source_claims(monkeypatch):
    monkeypatch.setattr('app.services.slide_critic.inspect_claims',lambda *a,**k:dict(findings=[]))
    transcript,claims,_=registry()
    bad='Второе свойство операции над матрицами — это ассоциативность или распределительный закон.'
    transcript.segments[3].text=bad
    texts=[c.text for c in list(claims.values())[:3]]+[bad]
    def request(schema,prompt,validator=lambda _:None,**kwargs):
        if schema==DuplicateClaims:return schema(groups=[])
        result=schema(claims=[dict(text=t,topic='Матрицы',kind='property',source_ids=[i]) for i,t in enumerate(texts)])
        validator(result);return result
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**kw:Review(issues=[]))
    result=engine.extract_content(transcript)
    assert len(result.claims)==3 and all(3 not in c.source_ids for c in result.claims)
    assert any('distinct properties' in finding for finding in result.review_findings)


@pytest.mark.parametrize('source,claim',[
    ('Транспонированная матрица обозначается индексом t.','Транспонирленген матрица индекспен белгіленеді.'),
    ('При транспонировании матрицы можно выносить число λ за скобки.','Матрицаны транспондау кезінде санды жақшадан тыс шығаруға болады.')])
def test_translation_cannot_silently_omit_named_index_or_scalar(source,claim):
    from app.services.grounding import translation_term_guard
    with pytest.raises(ValueError,match='variables/indices'):translation_term_guard(claim,source)


def test_translated_named_scalar_and_brackets_are_retained():
    from app.services.grounding import translation_term_guard
    translation_term_guard('Матрицаны транспондау кезінде λ санын жақшадан шығаруға болады.',
        'При транспонировании матрицы можно выносить число λ за скобки.')


def test_copy_of_original_language_is_not_a_successful_translation(monkeypatch):
    _,claims,_=registry();drafts=iter([RU,KK]);calls=[]
    def request(schema,*a,**kwargs):
        calls.append('translate')
        return schema(claims=[dict(claim_id=0,text=next(drafts))])
    monkeypatch.setattr(llm,'request_json',request)
    def review(items,*a,**kw):
        assert [i['claim'] for i in items]==[KK]
        return Review(issues=[])
    monkeypatch.setattr(llm,'review_claims',review)
    accepted,audit=translate_claims({0:claims[0]},'kk')
    assert accepted=={0:KK} and len(calls)==2 and audit['excluded_claim_ids']==[]


def test_overfull_model_group_is_paginated_without_losing_claims_or_limits():
    value=ClaimAssignments(lecture_title='Matrices',assignments={str(i):0 for i in range(9)},headings={'0':'Matrix properties'})
    plan=value.to_plan()
    assert [len(s.claim_ids) for s in plan.slides]==[4,4,1]
    assert [i for s in plan.slides for i in s.claim_ids]==list(range(9))
    assert len({s.title for s in plan.slides})==3
    assert plan.slides[1].title=='Matrix properties · II'


def test_distinct_integer_groups_with_same_heading_do_not_accidentally_merge():
    value=ClaimAssignments(lecture_title='Matrices',assignments={'0':0,'1':1},headings={'0':'Matrix properties','1':'Matrix properties'})
    assert [s.claim_ids for s in value.to_plan().slides]==[[0],[1]]


def test_pagination_preserves_text_and_source_budgets():
    value=ClaimAssignments(lecture_title='Matrices',assignments={str(i):0 for i in range(5)},headings={'0':'Matrix properties'})
    texts={i:'x'*170 for i in range(5)};sources={i:[i*3,i*3+1,i*3+2] for i in range(5)}
    plan=value.to_plan(texts,sources)
    assert [len(s.claim_ids) for s in plan.slides]==[2,2,1]
    assert all(sum(len(texts[i]) for i in s.claim_ids)<=520 for s in plan.slides)
    assert all(len({j for i in s.claim_ids for j in sources[i]})<=8 for s in plan.slides)


def test_translation_cannot_silently_drop_a_stated_quantity(monkeypatch):
    source='Матрицу можно умножить на число 5.'
    original=AtomicClaim(id=0,text=source,topic='Матрица',kind='operation',source_ids=[0],source_timestamps=[0],source_quotes=[source])
    drafts=iter(['Матрицаны санға көбейтуге болады.','Матрицаны 5 санына көбейтуге болады.'])
    monkeypatch.setattr(llm,'request_json',lambda schema,*a,**kw:schema(claims=[dict(claim_id=0,text=next(drafts))]))
    reviewed=[]
    monkeypatch.setattr(llm,'review_claims',lambda items,*a,**kw:(reviewed.extend(items) or Review(issues=[])))
    texts,audit=translate_claims({0:original},'kk')
    assert '5' in texts[0] and len(reviewed)==1 and '5' in reviewed[0]['claim']


def test_matrix_notation_cannot_be_translated_into_the_index_of_a_number():
    from app.services.grounding import translation_term_guard
    source='Транспонированная матрица матрицы А обозначается как а с индексом t.'
    bad='А матрицасының транспонирленген матрицасы а санының индексі t-ке тең жазылады.'
    with pytest.raises(ValueError,match='terminology'):translation_term_guard(bad,source)


def test_a_topic_transition_cannot_reassign_the_following_property_to_previous_subject():
    from app.services.academic_guard import validate_assertion
    proof='Это означает транспонированную матрицу матрицы а и последнее рассмотрим свойства операции над матрицами первое свойство это коммутативность относительно сложения.'
    with pytest.raises(ValueError,match='Source switches'):
        validate_assertion('Операция транспонирования матрицы имеет свойства, такие как коммутативность относительно сложения.',proof)
    validate_assertion('Транспонирование коммутирует со сложением.','Транспонирование коммутирует со сложением.')


@pytest.mark.parametrize('original,changed',[
    ('Вторая матрица находится справа.','Две матрицы находятся справа.'),
    ('В источнике формула A+B=C.','В источнике формула A-B=C.')])
def test_cleaning_cannot_hide_a_numeric_role_or_formula_change(monkeypatch,original,changed):
    from app.services import cleaning
    from app.models.content import CleanBatch
    raw=Transcript(language='ru',device='fixture',model='fixture',segments=[Segment(start=0,end=3,text=original)])
    def request(schema,prompt,validator,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text=changed,uncertain=False,reason='fixture')]);validator(value);return value
    monkeypatch.setattr(cleaning,'request_json',request)
    with pytest.raises(ValueError):cleaning.clean_transcript(raw)
    assert raw.segments[0].text==original

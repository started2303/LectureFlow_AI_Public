"""Контроли происхождения утверждений. Фикстуры не являются ASR."""
import pytest
from pydantic import ValidationError
from app.models.claims import AtomicClaim,ClaimPlan,ClaimAssignments
from app.models.content import VerifiedLecture,Review
from app.models.content import SlideTitle,StructureError
from app.models.schemas import Transcript,Segment
from app.services import atomic_content as engine


@pytest.mark.parametrize(('claim','proof','allowed'),[
    ('Матрица - это таблица произвольных элементов, которая в данном случае состоит из чисел.',
     'Матрицей называется таблица произвольных элементов. В нашем случае это таблица чисел.',True),
    ('Матрица применяется в линейной алгебре и вычислительной технике.',
     'Матрицей называется таблица произвольных элементов.',False),
    ('Знание размера матрицы важно для выполнения операций сложения и умножения.',
     'Первое число это количество строк, второе число количество столбцов.',False),
    ('Умножение матрицы на число осуществляется путем умножения каждого элемента матрицы на это число.',
     'Матрицу можно умножить на число. Для этого каждый элемент матрицы нужно умножить на это число.',True),
    ('Эта операция упрощает вычисления в различных задачах.',
     'Матрицу можно умножить на число.',False),
])
def test_source_vocabulary_blocks_observed_unbacked_applications(claim,proof,allowed):
    if allowed:engine.source_vocabulary_guard(claim,proof)
    else:
        with pytest.raises(ValueError,match='ungrounded words'):engine.source_vocabulary_guard(claim,proof)


def fixture():
    texts=['A matrix arranges numbers in rows and columns.',
           'Dimensions state the number of rows and columns.',
           'Scalar multiplication multiplies each matrix entry by a number.']
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[Segment(start=i*10,end=i*10+8,text=t) for i,t in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=t,topic=['Matrix','Dimensions','Scalar multiplication'][i],kind='definition' if i<2 else 'operation',
        source_ids=[i],source_timestamps=[i*10],source_quotes=[t]) for i,t in enumerate(texts)]
    return transcript,VerifiedLecture(language='en',concepts=[],claims=claims,excluded_segments=[])


def test_planner_can_select_claim_ids_but_cannot_write_new_bullets():
    with pytest.raises(ValidationError):ClaimPlan(lecture_title='Matrices',slides=[dict(title='Dimensions',claim_ids=[0],bullets=['Invented application'])])


def test_assignments_encode_each_claim_once_and_group_matching_headings():
    value=ClaimAssignments(lecture_title='Matrices',assignments={'0':'Matrix dimensions','1':'Matrix dimensions','2':'Scalar multiplication'})
    assert [s.claim_ids for s in value.to_plan().slides]==[[0,1],[2]]


def test_deck_bullets_are_immutable_verified_claim_texts(monkeypatch):
    transcript,content=fixture()
    plan=ClaimPlan(lecture_title='Matrices',slides=[dict(title='Matrix dimensions',claim_ids=[0,1]),dict(title='Scalar multiplication',claim_ids=[2])])
    def request(schema,prompt,validator,**kw):
        assert schema==ClaimAssignments
        # Available IDs must not force unrelated topics into ceil(n/3) pages.
        groups=kw['format_schema']['properties']['assignments']['properties']['0']['enum']
        assert len(groups)>=len(content.claims)
        assert not kw['format_schema']['properties']['headings'].get('required')
        value=ClaimAssignments(lecture_title=plan.lecture_title,assignments={str(i):s.title for s in plan.slides for i in s.claim_ids})
        validator(value);return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='en'))
    deck,report=engine.generate_deck(content,transcript,'en')
    assert [b for s in deck.slides for b in s.bullets]==[c.text for c in content.claims]
    assert deck.slides[0].layout=='title' and not deck.slides[0].bullets
    assert report.claim_report['used_ids']==[0,1,2] and report.content_engine=='atomic-v1'


@pytest.mark.parametrize('title,reason',[
    ('Matrix dimensions',False),
    ('Matrix '+'a'*65,True),
    ('A matrix has rows and columns and each entry has indices',True),
])
def test_heading_limits_before_deck_construction(title,reason):
    assert bool(engine.heading_length_reason(title.strip())) is reason


def test_dangling_topic_connector_is_not_a_safe_heading():
    assert engine.heading_fragment_reason('Матрицы бывают квадратными или')
    assert not engine.heading_fragment_reason('Размер матрицы')


def test_long_heading_is_repaired_before_deck_and_preserves_claims(monkeypatch):
    transcript,content=fixture()
    long='A matrix has rows and columns and each entry has indices'
    def request(schema,prompt,validator,**kw):
        if schema==SlideTitle:
            assert 'at most 10 words and 70 characters' in prompt
            with pytest.raises(ValueError,match='11 words'):
                validator(SlideTitle(title=long))
            value=SlideTitle(title='Matrix dimensions')
        else:
            value=ClaimAssignments(lecture_title='Matrices',assignments={
                '0':long,'1':long,'2':'Scalar multiplication'})
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='en'))
    deck,_=engine.generate_deck(content,transcript,'en')
    assert deck.slides[1].title=='Matrix dimensions'
    assert all(not engine.heading_length_reason(s.title) for s in deck.slides[1:])
    assert [b for s in deck.slides for b in s.bullets]==[c.text for c in content.claims]
    assert {at for s in deck.slides for at in s.source_timestamps}=={0,10,20}


def test_unrepairable_heading_reports_slide_number(monkeypatch):
    transcript,content=fixture()
    for claim in content.claims:claim.topic='Unsupported heading'
    long='A matrix has rows and columns and each entry has indices'
    def request(schema,prompt,validator,**kw):
        if schema==SlideTitle:raise ValueError('No supported short heading')
        value=ClaimAssignments(lecture_title='Matrices',assignments={
            '0':long,'1':long,'2':'Scalar multiplication'})
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    with pytest.raises(StructureError,match='Slide 2: heading repair failed'):
        engine.generate_deck(content,transcript,'en')


def test_editorial_preflight_stops_unfixable_grouping_before_title_calls(monkeypatch):
    transcript,content=fixture()
    # No source-nearby claim can absorb this short assertion. A different
    # title cannot resolve the later editorial failure.
    content.claims[2].text='Scalar multiplication applies.'
    content.claims[2].source_quotes=[transcript.segments[2].text]
    requested=[]
    def request(schema,prompt,validator,**kwargs):
        requested.append(schema.__name__)
        assert schema==ClaimAssignments
        value=ClaimAssignments(lecture_title='Matrices',assignments={
            '0':'Matrix arrangement','1':'Matrix dimensions','2':'Scalar multiplication'})
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:pytest.fail('Semantic calls must wait for grouping preflight'))
    with pytest.raises(StructureError,match='isolated assertions'):
        engine.generate_deck(content,transcript,'en')
    assert requested==['ClaimAssignments']
    assert [claim.source_ids for claim in content.claims]==[[0],[1],[2]]


def test_existing_russian_operation_topic_avoids_repeated_title_calls(monkeypatch):
    texts=['Матрица состоит из строк и столбцов.',
        'Берем первую строку в двух матрицах и первый элемент первой строки в первой матрице складываем с первым элементом первой строки второй матрицы.',
        'Размер матрицы определяется количеством строк и столбцов.']
    transcript=Transcript(language='ru',device='fixture',model='fixture',segments=[
        Segment(start=i*10,end=i*10+8,text=text) for i,text in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=text,topic=['Строки и столбцы матрицы','сложения матриц','Размер матрицы'][i],
        kind='definition' if i!=1 else 'operation',source_ids=[i],source_timestamps=[i*10],source_quotes=[text])
        for i,text in enumerate(texts)]
    content=VerifiedLecture(language='ru',concepts=[],claims=claims,excluded_segments=[])
    long='Берем первую строку в двух матрицах и первый элемент первой строки в'
    calls=[]
    def request(schema,prompt,validator,**kwargs):
        if schema==SlideTitle:
            calls.append('SlideTitle')
            raise AssertionError('A citation-checked common topic should be considered first')
        else:
            value=ClaimAssignments(lecture_title='Матрицы и размеры',assignments={
                '0':'Строки и столбцы матрицы','1':long,'2':'Размер матрицы'})
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='ru'))
    deck,_=engine.generate_deck(content,transcript,'ru')
    assert calls==[]
    assert any(s.title=='сложения матриц' for s in deck.slides)
    assert [b for s in deck.slides for b in s.bullets]==texts
    assert {at for s in deck.slides for at in s.source_timestamps}=={0,10,20}


def test_russian_operation_morphology_is_explicit_and_source_bound():
    check=engine.heading_vocabulary_with_verified_operations
    addition='Первый элемент первой строки складываем с первым элементом второй матрицы.'
    check('Сложение первых элементов',addition,[addition],'ru')
    multiply='Элементы матриц умножаем и складываем.'
    check('Умножение элементов матриц',multiply,[multiply],'ru')
    with pytest.raises(ValueError,match='operation is absent'):
        check('Умножение первых элементов',addition,[addition],'ru')
    with pytest.raises(ValueError,match='operation is absent'):
        check('Сложение матриц','Сложность матриц обсуждается.',['Сложность матриц обсуждается.'],'ru')
    with pytest.raises(ValueError,match='operation conflicts'):
        check('Сложение матриц',addition,[addition,'Матрицы умножаем.'],'ru')
    with pytest.raises(ValueError,match='ungrounded words'):
        check('Коммутативность матриц',addition,[addition],'ru')
    mixed='Матрицы складываем. Столбцы матрицы обозначаем отдельно.'
    with pytest.raises(ValueError,match='operation and objects'):
        check('Сложение столбцов',mixed,['Матрицы складываем.','Столбцы матрицы обозначаем отдельно.'],'ru')
    with pytest.raises(ValueError,match='operation and objects'):
        check('Сложение столбцов',mixed,[mixed],'ru')


def test_property_heading_does_not_invent_an_operation():
    check=engine.heading_vocabulary_with_verified_operations
    claim='При раскрытии скобок матрица А остается справа от скобок.'
    check('Матрица А справа от скобок',claim,[claim],'ru')
    with pytest.raises(ValueError,match='operation is absent'):
        check('Умножение матрицы А справа',claim,[claim],'ru')


def test_math_wrong_heading_is_still_blocked_by_numeric_evidence():
    source='Матрица имеет 2 строки и 3 столбца.'
    # The ordinary number guard sees two separate quantities in "3 на 3".
    # A matrix-size heading additionally needs an ordered dimension check.
    with pytest.raises(ValueError,match='Unsupported matrix dimensions'):
        engine.heading_dimension_guard('Размер матрицы 3 на 3',source)
    engine.heading_dimension_guard('Размер матрицы 2 на 3',source)
    with pytest.raises(ValueError,match='unsupported numbers'):
        engine.evidence_guard('Размер матрицы 4 на 4',source)
    with pytest.raises(ValueError,match='unsupported numbers'):
        engine.evidence_guard('Элемент a_24','Элемент a_23')


def test_russian_morphology_is_not_applied_to_kazakh_or_english():
    check=engine.heading_vocabulary_with_verified_operations
    check('Матрицаның өлшемі','Матрицаның өлшемі жолдар мен бағандарға байланысты.',
        ['Матрицаның өлшемі жолдар мен бағандарға байланысты.'],'kk')
    check('Matrix dimensions','Matrix dimensions count rows and columns.',
        ['Matrix dimensions count rows and columns.'],'en')
    with pytest.raises(ValueError,match='ungrounded words'):
        check('Сложение элементов','Первый элемент складываем.',['Первый элемент складываем.'],'kk')
    with pytest.raises(ValueError,match='ungrounded words'):
        check('Сложение элементов','Первый элемент складываем.',['Первый элемент складываем.'],'en')


def test_overlong_existing_topic_is_not_used_as_fallback(monkeypatch):
    transcript,content=fixture()
    content.claims[0].topic='Matrix '+'dimensions '*12
    long='A matrix has rows and columns and each entry has indices'
    calls=[]
    def request(schema,prompt,validator,**kwargs):
        if schema==SlideTitle:
            calls.append('SlideTitle')
            value=SlideTitle(title='Matrix structure')
        else:
            value=ClaimAssignments(lecture_title='Matrices',assignments={
                '0':long,'1':'Dimensions','2':'Scalar multiplication'})
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='en'))
    deck,_=engine.generate_deck(content,transcript,'en')
    assert calls==['SlideTitle']
    assert all(not engine.heading_length_reason(s.title) for s in deck.slides[1:])
    assert [b for s in deck.slides for b in s.bullets]==[c.text for c in content.claims]


def test_failed_heading_repair_uses_verified_topic_and_rechecks_plan(monkeypatch):
    transcript,content=fixture()
    content.claims[0].topic='Matrix structure'
    calls=[]
    def request(schema,prompt,validator,**kw):
        if schema.__name__=='SlideTitle':
            raise ValueError('ungrounded words: invented')
        value=ClaimAssignments(lecture_title='Matrices',assignments={'0':'Invented subject','1':'Dimensions','2':'Scalar multiplication'})
        validator(value)
        return value
    def review(items,*args,**kwargs):
        calls.append(items)
        return Review(issues=[])
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',review)
    monkeypatch.setattr(engine,'verify_deck_language',lambda d:dict(status='passed',requested='en'))
    deck,report=engine.generate_deck(content,transcript,'en')
    # The invented heading is repaired to the verified topic and re-reviewed.
    assert any(item['claim']=='Matrix structure' for items in calls for item in items)
    assert all(item['claim']!='Invented subject' for items in calls[1:] for item in items)
    # Only after that validated plan exists is the short lone assertion
    # attached to the adjacent same-subject slide, then validated again.
    # (All three fixture assertions are short and adjacent; the mocked heading
    # review accepts the regrouped plan, a real review may reject it.)
    assert [b for s in deck.slides[1:] for b in s.bullets]==[c.text for c in content.claims]
    assert len([s for s in deck.slides if s.origin=='lecture' and s.layout not in {'title','references'}])==1
    assert len(calls)>=3 and report.status=='passed'


def test_planner_cannot_repeat_one_claim_and_drop_another(monkeypatch):
    transcript,content=fixture()
    plan=ClaimPlan(lecture_title='Matrices',slides=[dict(title='Dimensions',claim_ids=[0,0,2])])
    def request(schema,prompt,validator,**kw):
        value=ClaimAssignments(lecture_title=plan.lecture_title,assignments={str(i):s.title for s in plan.slides for i in s.claim_ids})
        validator(value);return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    with pytest.raises(ValueError,match='EVERY canonical'):engine.generate_deck(content,transcript,'en')


def test_particular_example_cannot_gain_a_universal_heading(monkeypatch):
    transcript,content=fixture()
    content.claims[2].kind='example'
    value=ClaimAssignments(lecture_title='Matrices',assignments={'0':'Matrix dimensions','1':'Matrix dimensions','2':'All matrix elements'})
    def request(schema,prompt,validator,**kwargs):
        assert set(kwargs['format_schema']['properties']['assignments']['required'])=={'0','1','2'}
        validator(value);return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    with pytest.raises(ValueError,match='particular example'):engine.generate_deck(content,transcript,'en')


def test_repeated_fact_preserves_ending_provenance_and_full_occurrences():
    transcript,content=fixture()
    last=content.claims[0].model_copy(update=dict(id=3,duplicate_of=0,source_ids=[2],source_timestamps=[20]))
    content.claims.append(last)
    assert engine.presentation_sources(content.claims[0],content.claims)==[0,2]
    assert len(content.claims)==4


def test_distinct_quantities_are_not_removed_as_repeated_facts():
    assert not engine.same_claim('Матрица содержит 2 строки.','Матрица содержит 3 строки.')
    assert not engine.same_claim('A matrix is invertible.','A matrix is not invertible.')


def test_unsafe_duplicate_group_retains_verified_claims_instead_of_aborting(monkeypatch):
    from app.models.claims import DuplicateClaims
    _,content=fixture()
    content.claims[0].text='The matrix contains 2 rows.'
    content.claims[1].text='The matrix contains 3 rows.'
    def request(schema,prompt,validator,**kwargs):
        value=DuplicateClaims(groups=[[0,1]])
        validator(value)
        return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    engine.deduplicate(content.claims)
    assert all(c.duplicate_of is None for c in content.claims)


def test_missing_section_recovery_requests_only_original_missing_source_ids(monkeypatch):
    from app.services import slide_critic
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**kw:dict(findings=[],reviewed_ids=[]))
    from app.models.claims import ClaimBatch,DuplicateClaims
    transcript=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=0,end=10,text=('Numbers fill a rectangular matrix. A matrix uses uppercase notation. '*3)),
        Segment(start=10,end=20,text=('Dimensions specify row and column counts. '*4)),
        Segment(start=20,end=30,text=('Scalar multiplication multiplies every entry by a scalar. '*3))])
    requested=[]
    def request(schema,prompt,validator=lambda _:None,**kwargs):
        if schema==DuplicateClaims:return DuplicateClaims(groups=[])
        assert schema==ClaimBatch
        ids=kwargs['format_schema']['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']
        requested.append(ids)
        pairs=[('Dimensions specify row and column counts.',1)] if ids==[1] else [
            ('Numbers fill a rectangular matrix.',0),('A matrix uses uppercase notation.',0),
            ('Scalar multiplication multiplies every entry by a scalar.',2)]
        value=ClaimBatch(claims=[dict(text=text,topic='Matrix structure',kind='property',source_ids=[index]) for text,index in pairs])
        validator(value);return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    monkeypatch.setattr(engine.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    content=engine.extract_content(transcript)
    assert requested==[[0,1,2],[1]]
    assert not engine.coverage_gaps(content,transcript)
    recovered=next(c for c in content.claims if c.text.startswith('Dimensions'))
    assert recovered.source_ids==[1] and recovered.source_timestamps==[10]
    assert [min(c.source_timestamps) for c in content.claims]==sorted(min(c.source_timestamps) for c in content.claims)


def test_singletons_and_shared_topic_are_not_evidence_of_duplicate_meaning(monkeypatch):
    from app.models.claims import DuplicateClaims
    _,content=fixture()
    monkeypatch.setattr(engine.llm,'request_json',lambda *a,**k:DuplicateClaims(groups=[[0],[0,1],[100,2]]))
    engine.deduplicate(content.claims)
    assert all(c.duplicate_of is None for c in content.claims)


def test_anaphoric_context_is_explicitly_cited_and_cannot_come_from_far_away():
    from app.models.claims import ClaimDraft
    sources={1:Segment(start=0,end=2,text='Матрицей называется таблица произвольных элементов.'),
             2:Segment(start=2,end=4,text='В нашем случае это таблица чисел.'),
             20:Segment(start=100,end=102,text='Приложение в вычислительной технике.')}
    claim=ClaimDraft(text='В данном случае матрица состоит из чисел.',topic='Матрица',kind='definition',source_ids=[2])
    resolved=engine.resolve_context(claim,sources)
    assert resolved.source_ids==[1,2]
    engine.source_vocabulary_guard(resolved.text,' '.join(sources[i].text for i in resolved.source_ids))
    bad=claim.model_copy(update={'text':'Матрица применяется в вычислительной технике.'})
    resolved=engine.resolve_context(bad,sources)
    assert 20 not in resolved.source_ids
    with pytest.raises(ValueError):engine.source_vocabulary_guard(resolved.text,' '.join(sources[i].text for i in resolved.source_ids))


def test_short_kazakh_roots_keep_case_endings_without_admitting_new_terms():
    engine.source_vocabulary_guard('Матрицаның жолдарында сандар берілген.','Матрица жол және баған түрінде сандардан тұрады.')


def test_heading_context_is_recorded_as_real_nearby_evidence():
    sources={23:Segment(start=106,end=108,text='Умножаем все элементы матрицы.'),
             24:Segment(start=109,end=111,text='Мы получим такую матрицу.'),
             25:Segment(start=113,end=115,text='Все числа в этой матрице делятся на 3.')}
    ids=engine.resolve_ids('Результат умножения',[25],sources,limit=8,labels=engine.HEADING_LABELS)
    assert ids==[23,25]
    engine.heading_vocabulary_guard('Результат умножения',' '.join(sources[i].text for i in ids))


def test_context_resolution_cannot_walk_across_the_lecture():
    sources={0:Segment(start=0,end=2,text='Матрица.'),2:Segment(start=4,end=6,text='Вычислительная техника.'),
             4:Segment(start=8,end=10,text='Линейная алгебра.')}
    ids=engine.resolve_ids('Матрица вычислительной техники линейной алгебры.',[0],sources)
    assert 4 not in ids


def test_long_lecture_cannot_skip_middle_five_minute_sections():
    segments=[Segment(start=i*300,end=i*300+290,
        text='A matrix arranges numbers in rows and columns. '*4) for i in range(12)]
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=segments)
    claims=[AtomicClaim(id=j,text='A matrix arranges numbers in rows and columns.',topic='Matrix',
        kind='definition',source_ids=[i],source_timestamps=[segments[i].start],source_quotes=[segments[i].text])
        for j,i in enumerate([0,4,8])]
    content=VerifiedLecture(language='en',concepts=[],claims=claims,excluded_segments=[])
    assert engine.coverage_gaps(content,transcript)==[1,2,3,5,6,7,9,10,11]


def test_long_plan_groups_before_headings_without_losing_claims():
    texts=[f'Matrix property number {i} holds for the values.' for i in range(30)]
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[
        Segment(start=i*10,end=i*10+8,text=t) for i,t in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=t,topic='Matrix properties',kind='property',source_ids=[i],
        source_timestamps=[i*10],source_quotes=[t]) for i,t in enumerate(texts)]
    from app.services.presentation_design import group_claims_by_evidence
    canonical={claim.id:claim for claim in claims}
    groups=group_claims_by_evidence(canonical,{i:t for i,t in enumerate(texts)},
        {i:[i] for i in range(30)})
    preflight=engine.claim_group_preflight(groups,canonical,{i:t for i,t in enumerate(texts)},
        {i:[i] for i in range(30)})
    assert sorted(i for group in groups for i in group)==list(range(30))
    assert not preflight['missing_claim_ids'] and not preflight['duplicate_claim_ids']
    assert not preflight['over_capacity_groups']
    assert {at for group in preflight['groups'] for at in group['source_timestamps']}=={i*10 for i in range(30)}
    assert all(len(group)<=4 for group in groups)


@pytest.mark.parametrize('text',[
    'Тема урока — матрицы и операции с ними.',
    'Сабақтың темасы матрицалар және олармен қарапайым операциялар.',
    'The topic of the lecture is matrix operations.'
])
def test_lesson_announcement_does_not_replace_explanation(text):
    from app.services.academic_guard import validate_assertion
    with pytest.raises(ValueError,match='lesson-topic'):
        validate_assertion(text,text)


def test_lone_short_assertion_is_attached_only_to_a_nearby_same_subject_slide():
    from app.services.presentation_design import attach_isolated
    texts={0:'Матрица — это таблица произвольных элементов.',1:'В нашем случае матрица является таблицей чисел.',
           2:'Матрицы обозначаются заглавными буквами и заключаются в скобки.',3:'Лямбда является числом.'}
    sources={0:[1],1:[1,2],2:[4],3:[84]}
    plan=ClaimPlan(lecture_title='Матрицы',slides=[dict(title='Матрица как таблица',claim_ids=[0,1]),
        dict(title='Обозначение матрицы',claim_ids=[2]),dict(title='Число лямбда',claim_ids=[3])])
    merged=attach_isolated(plan,texts,sources)
    assert [s.claim_ids for s in merged.slides]==[[0,1,2],[3]]
    # Far away (segment 84) and without a shared subject term: never attached.
    assert [s.claim_ids for s in plan.slides]==[[0,1],[2],[3]]  # input plan untouched

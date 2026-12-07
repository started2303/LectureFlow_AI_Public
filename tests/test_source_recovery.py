"""Source recovery contracts; fixture responses are not ASR/model acceptance."""
from app.models.claims import ClaimDraft,LearningUnit
from app.models.schemas import Segment
from app.services import atomic_content as engine
from app.services.lecture_coverage import analyze
from test_atomic_content import fixture
from app.services.slide_critic import matrix_product_term
import json
import pytest


def test_worded_shapes_preserve_order_and_the_matrix_subject():
    from app.services.content import evidence_guard
    source='В первой матрице у нас две строки и два столбца. Во второй матрице две строки и три столбца.'
    evidence_guard('Первая матрица имеет размер 2×2.',source)
    evidence_guard('Вторая матрица имеет размер 2×3.',source)
    for claim in ['Первая матрица имеет размер 2×3.','Вторая матрица имеет размер 3×2.',
                  'Вторая матрица имеет размер 2×4.','Результат равен 2×3.']:
        with pytest.raises(ValueError):evidence_guard(claim,source)
    with pytest.raises(ValueError):
        evidence_guard('Первая матрица имеет размер 3×4.',
            'В первой матрице две строки, а во второй матрице три строки и четыре столбца.')


def test_matrix_number_is_not_a_row_or_column_index_witness():
    from app.services.numeric_evidence import numeric_guard
    with pytest.raises(ValueError):
        numeric_guard('Второй столбец содержит элементы.','Во второй матрице содержатся элементы.')


def test_dimension_order_uses_declared_roles_instead_of_conventional_letter_names():
    from app.services.slide_critic import matrix_dimension_order
    text='В этой матрице n строк и m столбцов. Размер данной матрицы n на m.'
    assert matrix_dimension_order(text)['dimension_order']==['n','m']
    assert matrix_dimension_order(text.replace('n на m','m на n')) is None
    assert matrix_dimension_order(text+' Поэтому матрицы любых размеров можно умножать.') is None
    swapped=text.translate(str.maketrans({'n':'m','m':'n'}))
    assert matrix_dimension_order(swapped)['dimension_order']==['m','n']


def test_partial_product_sum_requires_all_four_consistent_source_clauses():
    from app.services.slide_critic import source_product_sum
    evidence=[
        'В первой матрице выберем первую строку, во второй матрице выберем первый столбец.',
        'И умножим первый элемент в первой матрице на первый элемент во второй матрице.',
        'Затем второй элемент в первой строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.',
        'И эти два произведения сложим.']
    proof=source_product_sum(evidence)
    assert proof and proof['summation_indices']==[1,2]
    assert 'В данном случае' in proof['text']
    assert source_product_sum(evidence[1:]) is None
    assert source_product_sum([*evidence[:2],evidence[2].replace('на второй','на третий'),evidence[3]]) is None
    assert source_product_sum([evidence[0].replace('первую строку','вторую строку'),*evidence[1:]]) is None
    assert source_product_sum([*evidence[:3],'И получим первый элемент матрицы.']) is None


def test_heading_context_is_explicit_and_does_not_cover_the_primary_unit():
    transcript,content=fixture()
    source=dict(enumerate(transcript.segments))
    ids=engine.resolve_ids('Matrix dimensions',[1],source,labels=engine.HEADING_LABELS,
        neighbor_distance=4,context_seconds=30)
    assert ids==[0,1]
    unit=LearningUnit(title='Matrix dimensions',kind='definition',source_ids=[1],context_source_ids=[0])
    engine.heading_vocabulary_guard(unit.title,' '.join(source[i].text for i in ids))
    content.learning_units=[unit];content.claims=content.claims[:1]
    report=analyze(content,transcript)
    assert report['missing_source_ids']==[1]
    assert report['units'][0]['accepted_claim_ids']==[]


def test_source_cache_rechecks_semantic_units_even_when_time_windows_are_covered(tmp_path):
    from app.services import pipeline_cache
    transcript,content=fixture()
    content.learning_units=[LearningUnit(title='Matrix multiplication',kind='algorithm',source_ids=[0])]
    pipeline_cache.write(tmp_path,'signature',content)
    assert pipeline_cache.read(tmp_path,'signature',transcript) is None


def test_lexical_repair_keeps_all_evidence_guards_and_numeric_information(monkeypatch):
    source={0:Segment(start=0,end=2,text='Матрица может быть одной строкой или одним столбцом.'),
            1:Segment(start=2,end=4,text='Такие матрицы называются векторами.'),
            2:Segment(start=4,end=6,text='В данной матрице 42 числа.')}
    items=[ClaimDraft(text='Матрица, состоящая из одной строки или одного столбца, называется вектором.',
        topic='Вектор',kind='definition',source_ids=[0,1]),
        ClaimDraft(text='Матрица может быть представлена одной строкой.',topic='Матрица',kind='definition',source_ids=[0]),
        ClaimDraft(text='В данной матрице 42 числа.',topic='Матрица',kind='example',source_ids=[2])]
    def request(schema,prompt,validator,**kw):
        value=schema(claims=[
            dict(claim_id=0,text='Матрица из одной строки или одного столбца называется вектором.',source_ids=[0,1]),
            dict(claim_id=1,text='Матрица применяется в вычислительной технике.',source_ids=[0]),
            dict(claim_id=2,text='В данной матрице есть числа.',source_ids=[2])])
        validator(value);return value
    monkeypatch.setattr(engine.llm,'request_json',request)
    events=[];accepted=engine.repair_vocabulary(items,source,events.append)
    assert len(accepted)==1 and accepted[0].source_ids==[0,1]
    assert 'состоящая' not in accepted[0].text
    assert sum(e['stage']=='lexical_repair_rejection' for e in events)==2
    assert items[2].text=='В данной матрице 42 числа.'


def test_product_term_proof_is_limited_to_matching_contraction_indices():
    text='Второй элемент первой строки первой матрицы умножается на второй элемент первого столбца второй матрицы.'
    assert matrix_product_term(text)['summation_index']==2
    assert matrix_product_term(text)['row']==matrix_product_term(text)['column']==1
    assert matrix_product_term(text.replace('на второй','на третий')) is None
    assert matrix_product_term(text.replace('второй матрицы','первой матрицы')) is None
    assert matrix_product_term(text+' Размеры матриц не важны.') is None
    assert matrix_product_term('Матрицы всегда умножаются поэлементно.') is None


def test_source_ambiguity_is_explicit_and_cannot_cover_other_material():
    from app.services.source_disposition import limitations,note_sections
    from app.models.content import VerifiedLecture
    from app.models.schemas import Transcript
    t=Transcript(language='ru',model='fixture',device='fixture',segments=[
        Segment(start=0,end=3,text='Второе ассоциативность или распределительный закон.'),
        Segment(start=4,end=7,text='Первая строка становится первым столбцом.')])
    c=VerifiedLecture(language='ru',concepts=[],claims=[],excluded_segments=[],source_limitations=limitations(t),
        learning_units=[LearningUnit(title='Ассоциативность',kind='property',source_ids=[0]),
                        LearningUnit(title='Транспонирование',kind='definition',source_ids=[1])])
    report=analyze(c,t)
    assert report['missing_source_ids']==[1] and report['covered_units']==0
    assert report['source_ambiguity_units']==1 and report['units'][0]['status']=='source_ambiguity'
    section=note_sections(c,t)[0]
    assert section['origin']=='source_note' and section['paragraph_source_ids']==[[0]]
    assert t.segments[0].text in section['text'][0]


def test_failed_recovery_preserves_all_accepted_parent_claims_in_separate_artifacts(monkeypatch,tmp_path):
    from app.models.claims import ClaimBatch
    from app.models.content import Review,StructureError
    from app.models.schemas import Transcript
    from app.services import llm,slide_critic
    t=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=0,end=9,text='A matrix arranges numbers in rows and columns. A matrix uses uppercase notation. '*3),
        Segment(start=10,end=19,text='Choose a row and a column for the multiplication step. '*4),
        Segment(start=20,end=29,text='Scalar multiplication multiplies every entry by a number. '*3)])
    def request(schema,prompt,validator,**kw):
        assert schema is ClaimBatch
        ids=kw['format_schema']['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']
        if ids==[1]:
            value=ClaimBatch(claims=[dict(text='Choose a row and a column for the multiplication step.',topic='Multiplication step',kind='property',source_ids=[1])])
        else:
            value=ClaimBatch(units=[dict(title='Multiplication step',kind='algorithm',source_ids=[1])],claims=[
                dict(text='A matrix arranges numbers in rows and columns.',topic='Matrix',kind='definition',source_ids=[0]),
                dict(text='A matrix uses uppercase notation.',topic='Matrix notation',kind='definition',source_ids=[0]),
                dict(text='Scalar multiplication multiplies every entry by a number.',topic='Scalar multiplication',kind='operation',source_ids=[2])])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    token=llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        with pytest.raises(StructureError):engine.extract_content(t)
    finally:llm.AUDIT_DIRECTORY.reset(token)
    parent=json.loads((tmp_path/'atomic-claims.json').read_text(encoding='utf8'))
    child=json.loads((tmp_path/'source-recovery'/'atomic-claims.json').read_text(encoding='utf8'))
    assert len(parent)==4 and len(child)==1
    assert {i for c in parent for i in c['source_ids']}=={0,1,2}
    coverage=json.loads((tmp_path/'source-coverage.json').read_text(encoding='utf8'))
    assert coverage['missing_source_ids']==[1] and coverage['phase']=='after_recovery_gate_stopped'


def test_units_collapse_only_on_exactly_the_same_source_segments():
    from app.models.claims import LearningUnit
    from app.services.atomic_content import merge_units
    unit=lambda title,kind='definition',ids=(96,):LearningUnit(title=title,kind=kind,source_ids=list(ids))
    events=[]
    units=merge_units([unit('Свойства транспонирования')],[unit('Свойства транспонирования.'),unit('Другой заголовок'),
        unit('Свойства транспонирования',kind='property'),unit('Свойства транспонирования',ids=(96,97)),
        unit('Запись второй строки как столбца',kind='algorithm',ids=(72,))],events.append)
    # Same segment set -> one unit (any title/kind); another set is kept.
    assert [u.source_ids for u in units]==[[96],[96,97],[72]] and len(events)==3
    assert all(e['kept_unit_index']==0 for e in events)
    # Only non-strict kinds: the first kind is kept.
    assert units[0].kind=='definition'


def test_strict_kind_collapse_keeps_coverage_but_relaxes_the_kind_and_audits_all_kinds():
    from app.models.claims import LearningUnit
    from app.services.atomic_content import merge_units
    events=[]
    # Pass 9: eight units of every kind for segment 27.
    kinds=['definition','example','operation','property','algorithm','formula','explanation','conclusion']
    units=merge_units([],[LearningUnit(title='элементов матрицы на 3',kind=k,source_ids=[27]) for k in kinds],events.append)
    assert len(units)==1 and units[0].kind=='explanation' and units[0].source_ids==[27]
    assert [e['kept_kinds'][1] for e in events]==kinds[1:]
    # A single strict unit alone is never relaxed.
    assert merge_units([],[LearningUnit(title='Пример',kind='example',source_ids=[34])])[0].kind=='example'


@pytest.mark.parametrize('cited,accepted',[([81],True),([81,82,83],False)])
def test_lexical_repair_rechecks_same_text_with_its_own_proposal_citations(monkeypatch,cited,accepted):
    from app.models.claims import ClaimDraft,ClaimRepairs
    from app.models.schemas import Segment
    from app.services import atomic_content,llm
    texts={80:'И последнее рассмотрим свойства операций над матрицами.',81:'Первое свойство это коммутативность относительно сложения.',
           82:'Второе ассоциативность или распределительный закон.',83:'Третье это дистрибутивность.'}
    source={i:Segment(start=400+i,end=401+i,text=t) for i,t in texts.items()}
    draft=ClaimDraft(text='Свойства операций над матрицами включают коммутативность относительно сложения.',source_ids=[80,81],
        topic='Свойства операций над матрицами',kind='property')
    text='Коммутативность относительно сложения является свойством операций над матрицами.'
    monkeypatch.setattr(llm,'request_json',lambda schema,*a,**k:ClaimRepairs.model_validate(
        {'claims':[{'claim_id':0,'text':text,'source_ids':cited}]}))
    events=[]
    result=atomic_content.repair_vocabulary([draft],source,events.append)
    if accepted:
        # The proposal's own citation of segment 80 grounds "операций над матрицами".
        assert [(c.text,c.source_ids) for c in result]==[(text,[80,81])]
        assert any(e['stage']=='lexical_repair_citation_union' for e in events)
    else:
        # A union of four citations exceeds the bound and is never formed.
        assert result==[]


def test_one_selected_segment_cannot_certify_a_long_uncovered_stretch():
    from types import SimpleNamespace
    from app.models.schemas import Transcript,Segment
    from app.services import atomic_content
    # 60 s of lecture, 3 windows of 20 s: one claim per window hides 50 s of speech.
    segs=[Segment(start=i*5,end=i*5+5,text=f'Матрицу умножаем на число {i}, каждый элемент умножается на это число.') for i in range(12)]
    t=Transcript(language='ru',model='fixture',device='fixture',segments=segs)
    claim=lambda i:SimpleNamespace(source_ids=[i],duplicate_of=None,id=i,source_quotes=[segs[i].text],source_timestamps=[segs[i].start])
    content=SimpleNamespace(claims=[claim(0),claim(4),claim(8)],source_limitations=[])
    import pytest
    mp=pytest.MonkeyPatch();mp.setattr(atomic_content,'presentation_sources',lambda c,all_claims:c.source_ids)
    try:
        # Uncovered stretches of 15 s are below the 30 s threshold.
        assert atomic_content.coverage_gaps(content,t)==[]
        content.claims=[claim(0)]
        assert atomic_content.coverage_gaps(content,t)==list(range(1,12))
        content.claims=[claim(i) for i in range(0,12,2)]
        assert atomic_content.coverage_gaps(content,t)==[]
    finally:mp.undo()

"""Deterministic controls, not evidence of ASR or university-level acceptance."""
import json
import pytest
from pptx import Presentation
from app.models.schemas import Deck,Slide
from app.models.content import EducationalContent
from app.services import knowledge,llm
from app.services.education import matrix_dimensions_example,append_to_deck
from app.services.slide_layouts import create_academic_pptx,inspect_geometry
from app.services.academic_guard import validate_assertion


@pytest.mark.parametrize('language',['kk','ru','en'])
@pytest.mark.parametrize('theme',['academic','scientific','premium','dark'])
def test_dimension_example_has_editable_correct_matrix_and_index(tmp_path,language,theme):
    citation=knowledge.load_evidence('matrices')
    if citation is None:pytest.skip('Pinned source snapshot not installed')
    example=matrix_dimensions_example([0],citation,language)
    assert example.matrix==[[1,2,3],[4,5,6]] and not example.result_matrix
    assert '2 × 3' in example.formula and 'a₂₃ = 6' in example.formula
    deck=Deck(lecture_title='Matrices',language=language,keywords=['matrix'],theme=theme,
        slides=[Slide(title='Matrices',layout='title',source_timestamps=[0]),
                Slide(title='Source concept',bullets=['A matrix arranges entries in rows and columns.'],source_timestamps=[1])])
    append_to_deck(deck,EducationalContent(language=language,additions=[example]))
    path=tmp_path/'dimensions.pptx';create_academic_pptx(deck,path)
    presentation=Presentation(path)
    tables=[s.table for s in presentation.slides[-1].shapes if s.has_table]
    assert len(tables)==1 and len(tables[0].rows)==2 and len(tables[0].columns)==3
    assert tables[0].cell(1,2).text=='6'
    values=' '.join(s.text for s in presentation.slides[-1].shapes if s.has_text_frame)
    assert 'a₂₃ = 6' in values and 'm × n = 2 × 3' in values
    assert inspect_geometry(presentation)['content_overlap']=='passed'


@pytest.mark.parametrize('text',[
    'ол бізде алты осылайша біз матрицада кезінген элементтерді белгілеп шыға аламыз',
    'жалпы түрде а иг деп белгіленеді түсінікте шығар имиджи дің орнау маусым байланысты',
    'екінші жол бірінші баған ол үш сол сияқты мысалы'])
def test_actual_observed_asr_fragments_cannot_become_academic_claims(text):
    with pytest.raises(ValueError):validate_assertion(text,text)


def test_language_rejection_preserves_actual_text_and_verdict(tmp_path,monkeypatch):
    from app.services.languages import verify_deck_language
    deck=Deck(lecture_title='Matrix operations',language='en',keywords=['matrix'],slides=[
        Slide(title='Matrix operations',layout='title',source_timestamps=[0]),
        Slide(title='Entry positions',bullets=['Rows and columns locate each entry.'],source_timestamps=[1])])
    def request(schema,prompt,validator,**kwargs):
        value=schema(slides=[dict(slide_index=0,language='en'),dict(slide_index=1,language='ru')])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    token=llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        with pytest.raises(ValueError,match='Slides'):verify_deck_language(deck)
    finally:llm.AUDIT_DIRECTORY.reset(token)
    report=json.loads((tmp_path/'language-report.json').read_text(encoding='utf-8'))
    assert report['status']=='needs_review' and report['slides'][1]['language']=='ru'
    assert 'Rows and columns locate each entry.' in report['records'][1]['text']


def test_geometry_rejects_intersecting_text_blocks():
    from pptx.util import Inches
    presentation=Presentation();slide=presentation.slides.add_slide(presentation.slide_layouts[6])
    for x in (1,2):slide.shapes.add_textbox(Inches(x),Inches(1),Inches(3),Inches(1)).text='Overlapping content'
    with pytest.raises(ValueError,match='Overlapping content'):inspect_geometry(presentation)


def test_analysis_cache_changes_for_guards_but_not_slide_planning():
    from app.services.pipeline_cache import extraction_code
    original='import json\nPOLICY=1\ndef extract_content():\n return POLICY\ndef generate_deck():\n return 1\n'
    assert extraction_code(original)==extraction_code(original.replace('return 1','return 2'))
    assert extraction_code(original)!=extraction_code(original.replace('POLICY=1','POLICY=2'))
    assert extraction_code(original)!=extraction_code(original.replace('return POLICY','return POLICY + 1'))


def test_sparse_continuations_combine_without_new_facts_or_broken_budgets():
    from app.models.claims import ClaimPlan
    from app.services.presentation_design import compact_plan
    plan=ClaimPlan(lecture_title='Matrices',slides=[dict(title='Matrix dimensions',claim_ids=[0]),
        dict(title='Matrix dimensions · II',claim_ids=[1]),dict(title='Matrix operations',claim_ids=[2])])
    texts={0:'The first count gives rows.',1:'The second count gives columns.',2:'Multiply each entry by the scalar.'}
    sources={0:[0,1],1:[2,3],2:[4]}
    compact=compact_plan(plan,texts,sources)
    assert [(s.title,s.claim_ids) for s in compact.slides]==[('Matrix dimensions',[0,1]),('Matrix operations',[2])]
    assert plan.slides[0].claim_ids==[0]
    sources[1]=list(range(2,10))
    assert len(compact_plan(plan,texts,sources).slides)==3


def test_cited_example_composes_with_lecture_without_rewriting_or_misattribution(tmp_path):
    from app.models.schemas import Transcript,Segment
    from app.services import study
    citation=knowledge.load_evidence('matrices')
    if citation is None:pytest.skip('Pinned source snapshot not installed')
    original='Dimensions count rows and columns.'
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[Segment(start=1,end=3,text=original)])
    deck=Deck(lecture_title='Matrices',language='en',keywords=['matrix'],slides=[
        Slide(title='Matrices',layout='title',source_timestamps=[1]),
        Slide(title='Matrix dimensions',bullets=[original],claim_ids=[0],source_timestamps=[1])])
    additions=EducationalContent(language='en',additions=[matrix_dimensions_example([0],citation,'en')])
    append_to_deck(deck,additions)
    assert len(deck.slides)==2 and deck.slides[1].bullets==[original]
    panel=deck.slides[1].teaching
    assert panel and panel.educational_id=='matrices-dimensions' and panel.citations==[citation.url]
    llm.validate_sources(deck,transcript,additions)
    path=tmp_path/'composed.pptx';create_academic_pptx(deck,path)
    slide=Presentation(path).slides[1]
    assert sum(s.has_table for s in slide.shapes)==1
    text=' '.join(s.text for s in slide.shapes if s.has_text_frame)
    assert original in text and 'Additional teaching example' in text
    value=study.build(dict(deck=deck.model_dump()))
    assert [s['origin'] for s in value['sections']]==['lecture','supplement']
    assert value['sections'][1]['source_timestamps']==[]
    panel.matrix[1][2]=999
    with pytest.raises(ValueError,match='Teaching panel differs'):llm.validate_sources(deck,transcript,additions)


@pytest.mark.parametrize('theme',['academic','scientific','premium','dark','mathematical','technology','swiss','university'])
def test_long_lecture_assertions_get_separate_example_without_overflow(tmp_path,theme):
    citation=knowledge.load_evidence('matrices')
    if citation is None:pytest.skip('Pinned source snapshot not installed')
    # These three real ASR-derived assertions reproduced the V15 export failure.
    # This is a layout regression, not scientific acceptance of their wording.
    bullets=['Матрицы можно умножать только если количество столбцов первой матрицы равно количеству строк второй матрицы.',
             'Для транспонирования матрицы ее строки записывают как столбцы.',
             'Сумму транспонированных матриц можно сложить после транспонирования']
    deck=Deck(lecture_title='Матрицы',language='ru',theme=theme,keywords=['матрица'],slides=[
        Slide(title='Матрицы',layout='title',source_timestamps=[0]),
        Slide(title='Операции',bullets=bullets,claim_ids=[0,1,2],source_timestamps=[1])])
    append_to_deck(deck,EducationalContent(language='ru',additions=[matrix_dimensions_example([0],citation,'ru')]))
    assert deck.slides[1].teaching is None and deck.slides[1].bullets==bullets
    assert len(deck.slides)==3 and deck.slides[2].origin=='supplement'
    path=tmp_path/'separate-example.pptx';create_academic_pptx(deck,path)
    assert len(Presentation(path).slides)==3


def test_transposition_tautology_is_rejected_without_blocking_the_actual_identity():
    from app.services.academic_guard import validate_assertion
    bad='Сумму транспонированных матриц можно сложить после транспонирования'
    with pytest.raises(ValueError,match='Tautological'):
        validate_assertion(bad,bad)
    good='Транспонированная сумма матриц равна сумме транспонированных матриц.'
    validate_assertion(good,good)
    partial='Сумма произведений дает первый элемент искомой матрицы'
    with pytest.raises(ValueError,match='paired row and column'):
        validate_assertion(partial,partial)
    scoped='Элемент произведения матриц равен сумме произведений соответствующих элементов строки первой матрицы и столбца второй.'
    validate_assertion(scoped,scoped)


def test_inference_profile_uses_only_current_run_actual_timings(tmp_path):
    from app.services.performance import inference_profile
    import os
    audit=tmp_path/'llm-audit';audit.mkdir()
    value=dict(schema='GroundedDecisions',response=dict(total_duration=2_000_000_000,eval_duration=1_500_000_000,
        prompt_eval_duration=300_000_000,load_duration=200_000_000,prompt_eval_count=100,eval_count=40))
    for name in ('old','new'):(audit/f'{name}.json').write_text(json.dumps(value),encoding='utf-8')
    os.utime(audit/'old.json',(1,1))
    profile=inference_profile(tmp_path,started_at=2)
    assert profile['totals']['calls']==1 and profile['totals']['model_seconds']==2
    assert profile['totals']['generation_seconds']==1.5 and profile['totals']['output_tokens']==40


def test_new_matrix_example_cannot_look_like_the_lecturers_different_matrix():
    citation=knowledge.load_evidence('matrices')
    if citation is None:pytest.skip('Pinned source snapshot not installed')
    deck=Deck(lecture_title='Matrices',language='en',keywords=['matrix'],slides=[
        Slide(title='Matrices',layout='title',source_timestamps=[0]),
        Slide(title='The lecture matrix',summary='A particular example from the video lecture',
              bullets=['This matrix has dimensions 3 × 3.'],claim_ids=[0],source_timestamps=[1])])
    append_to_deck(deck,EducationalContent(language='en',additions=[matrix_dimensions_example([0],citation,'en')]))
    assert deck.slides[1].teaching is None
    assert len(deck.slides)==3 and deck.slides[2].origin=='supplement'


def test_spoken_numbers_also_keep_the_lecture_example_separate():
    citation=knowledge.load_evidence('matrices')
    if citation is None:pytest.skip('Pinned source snapshot not installed')
    original='Во второй матрице в столбце только два элемента'
    deck=Deck(lecture_title='Матрицы',language='ru',keywords=['матрица'],slides=[
        Slide(title='Матрицы',layout='title',source_timestamps=[0]),
        Slide(title='Умножение матриц',bullets=[original],claim_ids=[0],source_timestamps=[1])])
    append_to_deck(deck,EducationalContent(language='ru',additions=[matrix_dimensions_example([0],citation,'ru')]))
    assert deck.slides[1].teaching is None and deck.slides[1].bullets==[original]
    assert len(deck.slides)==3 and deck.slides[2].origin=='supplement'


def test_review_cache_reindexes_findings_and_never_reuses_changed_evidence(monkeypatch):
    from app.models.content import Review,Finding
    calls=[]
    def review(items,*a,**kw):
        calls.append(items)
        return Review(issues=[Finding(item_id=item['item_id'],reason='Unsupported fixture claim') for item in items])
    monkeypatch.setattr(llm,'_review_claims',review)
    original=dict(item_id=5,claim='A matrix is always invertible.',evidence=['A matrix contains entries.'])
    with llm.model_session():
        llm.review_claims([original],'facts',scientific=True)
        reused=llm.review_claims([{**original,'item_id':87}],'facts',scientific=True)
        assert reused.issues[0].item_id==87 and len(calls)==1
        llm.review_claims([{**original,'evidence':['This particular matrix is invertible.']}],'facts',scientific=True)
        llm.review_claims([original],'headings',scientific=True)
        llm.review_claims([original],'facts',scientific=False)
    assert len(calls)==4


def test_language_check_includes_separately_cited_teaching_prose(monkeypatch):
    from app.models.schemas import TeachingPanel
    from app.services.languages import verify_deck_language,LanguageQualityError
    deck=Deck(lecture_title='Матрицалар',language='kk',keywords=['матрица'],slides=[
        Slide(title='Матрицалар',layout='title',source_timestamps=[0]),
        Slide(title='Матрицаның өлшемі',bullets=['Матрицаның өлшемі жолдар мен бағандар санына байланысты.'],source_timestamps=[1],
              teaching=TeachingPanel(educational_id='fixture',title='Размер матрицы',bullets=['Матрица содержит строки и столбцы.'],
                  citations=['https://example.org/source'],matrix=[[1,2]]))])
    def request(schema,prompt,validator,**kwargs):
        assert 'Матрица содержит строки и столбцы.' in prompt
        value=schema(slides=[dict(slide_index=0,language='kk'),dict(slide_index=1,language='mixed')]);validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    with pytest.raises(LanguageQualityError):verify_deck_language(deck)


def test_optional_duplicate_classifier_failure_preserves_verified_distinct_claims(monkeypatch):
    from app.models.claims import AtomicClaim
    from app.services.atomic_content import deduplicate
    texts=['Rows run horizontally through a matrix.','A scalar multiplies each entry of the matrix.']
    claims=[AtomicClaim(id=i,text=text,topic='Matrix structure',kind='definition',source_ids=[i],
        source_timestamps=[i],source_quotes=[text]) for i,text in enumerate(texts)]
    def invalid(*a,**kw):raise ValueError('Malformed optional classifier response after bounded retries')
    monkeypatch.setattr(llm,'request_json',invalid)
    deduplicate(claims)
    assert [c.text for c in claims]==texts and [c.duplicate_of for c in claims]==[None,None]


@pytest.mark.parametrize('text',[
    'Қатар мен баған саны бірдей элементтер бас диагональ болып табылады',
    'Вектор баған қатарда берілген',
    'А н н элементтері матрица элементтері болып табылады',
    'Қарама-қарсы элементтер жанама диагональ болып табылады',
    'жерде не байқалады бұл жерде бізде а бір бір қосу азайту б бір бір',
    'болады элементтер бойынша қосамыз бірге нольды қосамыз бір болады',
    'Бірде сегіз алатын болсақ ғой бізде минус жеті деген осындай'])
def test_fresh_kk_model_acceptance_does_not_override_clarity_veto(text):
    with pytest.raises(ValueError):validate_assertion(text,text)


def test_diagonal_index_definition_remains_valid():
    text='Жол және баған индекстері бірдей элементтер бас диагональда орналасады.'
    validate_assertion(text,text)
def test_pdf_formula_check_preserves_indices_and_operators():
    from app.services.slide_rendering import formula_visible
    assert formula_visible('a₁₂ + b₂₁ = c₁₂', 'a\n₁₂ + b\n₂₁ = c\n₁₂')
    assert formula_visible('a₁₂ + b₂₁ = c₁₂', 'a₁₂ + b₂₁ = c₁₂')
    assert not formula_visible('a₁₂ + b₂₁ = c₁₂', 'a₁₂ - b₂₁ = c₁₂')
    assert not formula_visible('a₁₂ + b₂₁ = c₁₂', 'a₁₃ + b₂₁ = c₁₂')
    dimensions = 'm × n = 2 × 3; a₂₃ = 6'
    rendered = 'm × n = 2 × 3\nEntry position\na₂₃ = 6'
    assert formula_visible(dimensions, rendered, separate_fields=True)
    assert not formula_visible(dimensions, rendered)
    assert not formula_visible(dimensions, rendered.replace('= 6', '= 5'), separate_fields=True)

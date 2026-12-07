"""Draft claims remain source-bound; a fixture is not an ASR result."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pptx import Presentation

from app.models.content import QualityError, VerifiedLecture
from app.models.claims import AtomicClaim, LearningUnit
from app.models.schemas import Segment, Transcript
from app.services import draft_presentation
from app.services.atomic_content import generate_deck
from app.services.draft_slide_planning import _repeated_matrix_fact, _intro_fact, _guard_split_source_number, plan


def source_fixture():
    rows=[
        ('Matrix rows arrange the entries horizontally in a rectangular table of numbers.','Matrix rows'),
        ('Matrix rows contain entries placed across each horizontal line of the table.','Matrix rows'),
        ('Matrix rows can be counted to describe the height of the table.','Matrix rows'),
        ('Matrix columns arrange the entries vertically in a rectangular table of numbers.','Matrix columns'),
        ('Matrix columns contain entries placed down each vertical line of the table.','Matrix columns'),
        ('Matrix columns can be counted to describe the width of the table.','Matrix columns'),
        ('The matrix product is commutative for every pair of matrices.','Matrix product'),
    ]
    segments=[Segment(start=i*10,end=i*10+9,text=text) for i,(text,_) in enumerate(rows)]
    segments.extend(Segment(start=i*10,end=i*10+9,text='The teacher discusses an unfinished numerical example and its matrix entries in the video.')
        for i in range(7,11))
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=segments)
    claims=[AtomicClaim(id=i,text=text,topic=topic,kind='definition',source_ids=[i],
        source_quotes=[text],source_timestamps=[i*10]) for i,(text,topic) in enumerate(rows)]
    units=[LearningUnit(title='Matrix product example',kind='example',source_ids=[6])]
    content=VerifiedLecture(language='en',concepts=[],excluded_segments=[],claims=claims,learning_units=units)
    return content,transcript


def test_draft_plan_keeps_gaps_and_excludes_pending_without_mutating_sources():
    content,transcript=source_fixture()
    before=sha256(json.dumps([content.model_dump(),transcript.model_dump()],sort_keys=True).encode()).hexdigest()
    deck,diagnostic=plan(content,transcript,'en',pending_claim_ids=[6])
    after=sha256(json.dumps([content.model_dump(),transcript.model_dump()],sort_keys=True).encode()).hexdigest()
    assert before==after
    assert {i for slide in deck.slides for i in slide.claim_ids}==set(range(6))
    assert all('commutative' not in bullet for slide in deck.slides for bullet in slide.bullets)
    assert diagnostic['status']=='needs_review' and diagnostic['verified'] is False
    assert diagnostic['coverage']['missing_units']>=1
    assert any(item['claim_id']==6 for item in diagnostic['omitted_claims'])
    assert transcript.segments[6].text.startswith('The matrix product')


def test_draft_records_an_unfinished_english_claim_without_displaying_it():
    content, transcript = source_fixture()
    text = 'Deuterium has twice the atomic weight of'
    transcript.segments[7].text = text
    content.claims.append(AtomicClaim(id=7, text=text, topic='Atomic weight', kind='property',
        source_ids=[7], source_quotes=[text], source_timestamps=[70]))

    deck, diagnostic = plan(content, transcript, 'en', pending_claim_ids=[6])

    assert all(7 not in slide.claim_ids for slide in deck.slides)
    omitted = next(row for row in diagnostic['omitted_claims'] if row['claim_id'] == 7)
    assert omitted['text'] == text and omitted['source_ids'] == [7] and omitted['source_timestamps'] == [70]
    assert 'Incomplete English claim' in omitted['reason']


def test_verified_planner_still_rejects_the_same_source_gap():
    content,transcript=source_fixture()
    with pytest.raises(QualityError,match='do not cover a substantive lecture section'):
        generate_deck(content,transcript,'en')


def test_real_draft_pptx_is_marked_and_separate(tmp_path,monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings,'render_previews',False)
    content,transcript=source_fixture()
    deck,diagnostic=plan(content,transcript,'en',pending_claim_ids=[6])
    result={'transcript':transcript.model_dump(),'notes':{'notes_quality':'needs_review'},
        'coverage_report':diagnostic['coverage'],
        'draft_mode':{'enabled':True,'unverified_places':diagnostic['omitted_claims']}}
    record=draft_presentation.build(tmp_path,deck,SimpleNamespace(checks=diagnostic['checks']),
        'Coverage needs review',result,'')
    path=tmp_path/'draft'/'presentation-draft.pptx'
    presentation=Presentation(path)
    assert record['status']=='draft_needs_review' and record['verified'] is False
    assert record['unresolved_coverage_units']==diagnostic['coverage']['missing_units']
    assert len(presentation.slides)==len(deck.slides)>=3
    assert all(any(shape.name==draft_presentation.MARKER_NAME for shape in slide.shapes)
        for slide in presentation.slides)
    assert not (tmp_path/'presentation.pptx').exists()


def test_draft_rejects_too_little_supported_content():
    content,transcript=source_fixture()
    with pytest.raises(QualityError,match='Too few source-grounded'):
        plan(content,transcript,'en',pending_claim_ids=[1,2,3,4,5,6])


def test_saved_matrix_review_claims_are_not_silently_presented():
    source=Path(__file__).resolve().parents[1]/'data/quality/v163-draft-pptx-resume-20261107-v5/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8/result.json'
    if not source.is_file():pytest.skip('Saved local matrix lecture is unavailable')
    saved=json.loads(source.read_text(encoding='utf-8'))
    _,diagnostic=plan(saved['notes_source_content'],saved['transcript'],'ru')
    assert not set(diagnostic['shown_claim_ids']) & {24,27,28,57,58}
    assert {24,27,28,57,58}<={row['claim_id'] for row in diagnostic['omitted_claims']}
    assert diagnostic['coverage']['missing_units']>0


def test_short_e2e_cover_uses_spoken_topic_not_fragmentary_claim_topic():
    source=Path(__file__).resolve().parents[1]/'data/quality/v163-short-e2e-20261113/data/jobs/2627b816-dcf0-4b2e-b043-eac7f7f874c8/result.json'
    if not source.is_file():pytest.skip('Saved short E2E lecture is unavailable')
    saved=json.loads(source.read_text(encoding='utf-8'))
    deck,diagnostic=plan(saved['notes_source_content'],saved['transcript'],'ru')
    assert deck.lecture_title=='Лекция: Матрицы и простейшие операции с ними'
    assert deck.slides[0].title==deck.lecture_title
    assert deck.slides[1].title=='Матрица'
    assert diagnostic['verified'] is False


def test_short_e2e_consolidation_keeps_unique_facts_and_exact_provenance():
    source=Path(__file__).resolve().parents[1]/'data/quality/v163-short-e2e-draft-improved-20261116-v2/result.json'
    if not source.is_file():pytest.skip('Saved short E2E lecture is unavailable')
    before=source.read_bytes();saved=json.loads(before)
    old={i for s in saved['draft_presentation']['deck']['slides'] for i in s['claim_ids']}
    deck,diagnostic=plan(saved['notes_source_content'],saved['transcript'],'ru')
    shown=set(diagnostic['shown_claim_ids'])
    aliases={x['claim']['id']:x for x in diagnostic['consolidated_claims']}
    assert shown|set(aliases)==old and shown.isdisjoint(aliases)
    assert shown=={8,7,10,2,5,6,20}
    originals={c['id']:c for c in saved['notes_source_content']['claims']}
    assert all(x==originals[x['id']] for x in diagnostic['shown_claims'])
    for i,x in aliases.items():
        assert x['claim']==originals[i] and x['represented_by'] in shown
        assert x['coverage_credit'] is False and x['status']=='needs_review'
        assert set(originals[i]['source_ids'])&set(originals[x['represented_by']]['source_ids'])
    assert any('заключаются в скобки' in b for s in deck.slides for b in s.bullets)
    assert {3,4,17}.isdisjoint(shown)  # Previously excluded dimensions cannot reappear.
    assert diagnostic['coverage']['missing_units']==saved['coverage_report']['missing_units']==4
    assert all(s.bullets for s in deck.slides[1:])
    assert diagnostic['editorial']['status']=='passed'
    assert source.read_bytes()==before and diagnostic['verified'] is False


@pytest.mark.parametrize('text',[
    'Размер матрицы определяется количеством строк и столбцов.',
    'Матрицы обозначаются строчными буквами.',
    'Матрицы не обозначаются заглавными буквами.',
    'Матрицы обозначаются заглавными буквами. Размер равен 3 на 2.',
    'Матрица состоит из двух строк и трех столбцов.',
    'Первый индекс элемента матрицы указывает на номер строки.',
    'Матрицу можно умножить на 3.',
    'Matrix entries are numbers.', 'Матрица элементтері сандар.',
])
def test_closed_paraphrases_do_not_absorb_dimensions_indices_or_other_languages(text):
    assert _intro_fact(text) is None


def test_saved_matrix_draft_groups_restore_supported_steps_without_mixing_properties():
    root=Path(__file__).resolve().parents[1]
    source=root/'data/quality/v163-draft-pptx-resume-20261107-v5/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8/result.json'
    prior=root/'data/quality/v163-draft-pptx-visual-20261111-v2/draft-slide-plan.json'
    if not source.is_file() or not prior.is_file():pytest.skip('Saved local matrix lecture is unavailable')
    before=sha256(source.read_bytes()).hexdigest()
    saved=json.loads(source.read_text(encoding='utf-8'))
    old=json.loads(prior.read_text(encoding='utf-8'))
    deck,diagnostic=plan(saved['notes_source_content'],saved['transcript'],'ru')
    shown=diagnostic['shown_claim_ids'];omitted={row['claim_id'] for row in diagnostic['omitted_claims']}
    canonical={row['id']:row for row in saved['notes_source_content']['claims'] if row.get('duplicate_of') is None}
    assert set(shown).isdisjoint(omitted) and len(shown)==len(set(shown))
    assert set(shown)|omitted==set(canonical)
    assert {row['id']:row for row in diagnostic['shown_claims']}=={i:canonical[i] for i in shown}
    assert {24,27,28,57,58}<=omitted
    assert {10,11,13,14,15,16,21,43,46,47,49,53,56}<=set(shown)
    assert old['coverage']['missing_units']==25 and diagnostic['coverage']['missing_units']==9
    groups=[set(slide.claim_ids) for slide in deck.slides]
    assert all(slide.layout=='process' for slide in deck.slides if set(slide.claim_ids) in ({10,11,13},{14,15,43}))
    assert {10,11,13} in groups and {14,15,43} in groups and {46,47,49} in groups
    assert any(53 in group and 16 not in group and 49 not in group for group in groups)
    assert any(56 in group and 53 not in group for group in groups)
    assert all(slide.bullets==[canonical[i]['text'] for i in slide.claim_ids] for slide in deck.slides)
    for slide in deck.slides:
        if not slide.claim_ids:continue  # Cover cites the first teaching slide.
        ids={source_id for claim_id in slide.claim_ids for source_id in canonical[claim_id]['source_ids']}
        assert slide.source_timestamps==[saved['transcript']['segments'][i]['start'] for i in sorted(ids)]
    for redundant,keeper in [(0,22),(23,8),(41,40),(12,13),(19,17),(55,54)]:
        assert redundant in omitted and keeper in shown
        assert any(row['claim_id']==redundant and str(keeper) in row['reason']
            for row in diagnostic['omitted_claims'])
    assert sha256(source.read_bytes()).hexdigest()==before
    assert diagnostic['status']=='needs_review' and diagnostic['verified'] is False


def test_draft_repetition_key_keeps_distinct_matrix_facts():
    assert _repeated_matrix_fact('Матрица имеет размер n на m.')!=_repeated_matrix_fact('Матрица имеет размер m на n.')
    assert _repeated_matrix_fact('Матрица А остаётся справа при раскрытии скобок.')!=_repeated_matrix_fact('Матрица В остаётся справа при раскрытии скобок.')
    assert _repeated_matrix_fact('Матрица состоит из одной строки или одного столбца.')!=_repeated_matrix_fact('Матрица состоит из одной строки и одного столбца.')
    assert _repeated_matrix_fact('Транспонированная матрица обозначается как A с индексом t.')!=_repeated_matrix_fact('Транспонированная матрица обозначается как B с индексом t.')


@pytest.fixture
def saved_retest():
    path = Path(__file__).resolve().parents[1]/(
        'data/quality/v163-quick-draft-retest-20261122/data/jobs/a28e8dec-50c9-4bbf-abcb-4f8544a05944/result.json')
    if not path.is_file():
        pytest.skip('Saved Quick Draft retest is unavailable')
    return json.loads(path.read_bytes())


def test_live_retest_notation_survives_consolidation_on_definition_slide(saved_retest):
    raw = saved_retest['notes_source_content']
    deck, report = plan(raw, saved_retest['transcript'], 'ru')
    claim = next(c for c in raw['claims'] if c['id'] == 2)
    slide = next(slide for slide in deck.slides if claim['id'] in slide.claim_ids)
    assert slide.title == 'Матрица' and len(slide.bullets) == 4
    assert claim['text'] in slide.bullets and 'заключаются в скобки' in claim['text']
    assert 13.88 in slide.source_timestamps and claim['source_quotes'][0] in slide.speaker_notes
    assert claim in report['shown_claims'] and report['editorial']['status'] == 'passed'
    assert {4, 5, 6, 7} <= set(report['shown_claim_ids'])
    assert report['verified'] is False


def test_retest_draft_notes_consolidate_only_complete_equivalent_definitions(saved_retest):
    from app.models.content import EducationalContent
    from app.services.notes_structure import format_quick_draft_notes
    from app.services.study import from_verified

    content = VerifiedLecture.model_validate(saved_retest['notes_source_content'])
    transcript = Transcript.model_validate(saved_retest['transcript'])
    original = from_verified(content, transcript, EducationalContent(language='ru'), 'Матрицы')
    before = deepcopy(original)
    notes = format_quick_draft_notes(original, content, transcript)
    assert original == before
    assert all(section['title'] != 'в матрицы' for section in notes['sections'])
    definition = next(section for section in notes['sections'] if 0 in section.get('claim_ids', []))
    assert definition['title'] == 'Матрица' and definition['paragraph_source_ids'][0] == [0, 1]
    assert [0.0, 4.42] == definition['paragraph_source_timestamps'][0]
    assert {row['claim']['id']: row['represented_by'] for row in notes['consolidated_claims']}[9] == 0
    kept = {i for section in notes['sections'] for i in section.get('claim_ids', [])}
    assert {2, 4, 5, 6, 7, 8} <= kept
    assert notes['coverage'] == original['coverage']


def test_single_malformed_heading_is_corrected_from_its_definition(saved_retest):
    from app.models.content import EducationalContent
    from app.services.notes_structure import format_quick_draft_notes
    from app.services.study import from_verified

    content = VerifiedLecture.model_validate(saved_retest['notes_source_content'])
    lone = next(c for c in content.claims if c.id == 9)
    content = content.model_copy(update={'claims': [lone]})
    transcript = Transcript.model_validate(saved_retest['transcript'])
    original = from_verified(content, transcript, EducationalContent(language='ru'), 'Матрицы')
    notes = format_quick_draft_notes(original, content, transcript)
    section = next(section for section in notes['sections'] if section.get('claim_ids') == [9])
    assert section['title'] == 'Матрица'
    assert section['paragraph_source_ids'] == [lone.source_ids]
    assert section['text'] == [lone.text]


def test_live_quick_draft_element_paraphrases_do_not_hide_notation():
    source = Path(__file__).resolve().parents[1] / (
        'data/quality/v163-quick-draft-live-20261122-v2/data/jobs/'
        '27e2b0d2-c431-44c3-af6c-adf6c0a10cb2/result.json')
    if not source.is_file():
        pytest.skip('Saved live Quick Draft result is unavailable')
    before = source.read_bytes()
    saved = json.loads(before)
    deck, report = plan(saved['notes_source_content'], saved['transcript'], 'ru')
    assert len(deck.slides) == 4
    assert report['shown_claim_ids'] == [8, 7, 1, 2, 6, 3, 12, 4, 5]
    assert {item['claim']['id']: item['represented_by'] for item in report['consolidated_claims']} == {
        9: 1, 10: 1, 11: 1}
    assert report['editorial']['status'] == 'passed' and report['verified'] is False
    assert report['coverage']['draft_gap_source_ids'] == [10, 11, 12, 13, 14, 15, 17, 18, 23]
    introduction = deck.slides[1]
    assert introduction.title == 'Матрица'
    assert len(introduction.bullets) == 4
    assert saved['notes_source_content']['claims'][7]['text'] in introduction.bullets
    assert 13.88 in introduction.source_timestamps
    assert 'Матрицы будем брать в скобки и обозначать заглавными буквами.' in introduction.speaker_notes
    assert source.read_bytes() == before


def test_live_quick_draft_notes_deduplicate_exact_element_paraphrases():
    source = Path(__file__).resolve().parents[1] / (
        'data/quality/v163-quick-draft-live-20261122-v2/data/jobs/'
        '27e2b0d2-c431-44c3-af6c-adf6c0a10cb2/result.json')
    if not source.is_file():
        pytest.skip('Saved live Quick Draft result is unavailable')
    from app.models.content import EducationalContent
    from app.services.notes_structure import format_quick_draft_notes
    from app.services.study import from_verified

    saved = json.loads(source.read_bytes())
    content = VerifiedLecture.model_validate(saved['notes_source_content'])
    transcript = Transcript.model_validate(saved['transcript'])
    raw = from_verified(content, transcript, EducationalContent(language='ru'), 'Матрицы')
    notes = format_quick_draft_notes(raw, content, transcript)
    assert len(notes['sections']) == 12
    aliases = {item['claim']['id']: item['represented_by'] for item in notes['consolidated_claims']}
    assert all(aliases[i] == 1 for i in (9, 10, 11))
    assert all(section['title'] != 'в матрицы' for section in notes['sections'])
    assert notes['coverage'] == raw['coverage']
    assert any(2 in section.get('claim_ids', []) for section in notes['sections'])


def test_saved_karakhan_failed_six_claims_are_explicitly_accounted_for(monkeypatch):
    from app.services import llm
    source=Path(__file__).resolve().parents[1]/'data/quality/frontend-review-20261123/data/jobs/e89357e1-56aa-4e5a-8371-aa3e84d81f60/result.json'
    if not source.exists():pytest.skip('Saved Kazakh lecture unavailable')
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Offline recovery invoked inference'))
    before=source.read_bytes();value=json.loads(before)
    deck,diagnostic=plan(value['notes_source_content'],value['transcript'],'kk')
    shown=set(diagnostic['shown_claim_ids']); omitted={r['claim_id']:r for r in diagnostic['omitted_claims']}
    assert 17 in shown
    assert {0,6,22,35,36}<=set(omitted)
    assert 'Incomplete ASR' in omitted[6]['reason']
    assert all('quiz option' in omitted[i]['reason'] for i in (35,36))
    canonical={c['id']:c for c in value['notes_source_content']['claims'] if c['duplicate_of'] is None}
    assert shown|set(omitted)==set(canonical) and shown.isdisjoint(omitted)
    assert all(c==canonical[c['id']] for c in diagnostic['shown_claims'])
    assert any(set(s.claim_ids)=={17,8} for s in deck.slides)
    assert diagnostic['editorial']['status']=='passed' and not diagnostic['verified']
    assert source.read_bytes()==before


def test_kazakh_short_unrelated_subjects_are_not_combined():
    from app.services.draft_slide_planning import _draft_groups
    claims={i:AtomicClaim(id=i,text=text,topic=topic,kind='definition',source_ids=[i],source_quotes=[text],source_timestamps=[float(i)])
        for i,(text,topic) in enumerate([('History describes states.','History'),('Chemistry describes atoms.','Chemistry')])}
    assert _draft_groups(claims,{i:c.text for i,c in claims.items()},{i:c.source_ids for i,c in claims.items()},'kk')==[[0],[1]]


def test_saved_kazakh_split_ordinal_is_omitted_before_slide_validation():
    source=(Path(__file__).resolve().parents[1]/'data/quality/v17-automatic-karakhan-acceptance-20261126'
        /'data/jobs/99fcd389-07d0-4e50-88c5-a2d46c044f7c/result.json')
    if not source.is_file():pytest.skip('Saved automatic Kazakh lecture is unavailable')
    before=sha256(source.read_bytes()).hexdigest()
    saved=json.loads(source.read_text(encoding='utf-8'))
    deck,diagnostic=plan(saved['verified_content'],saved['transcript'],'kk')
    omitted={row['claim_id']:row for row in diagnostic['omitted_claims']}
    assert 34 in omitted and 'unsupported numbers' in omitted[34]['reason']
    assert 34 not in diagnostic['shown_claim_ids']
    assert diagnostic['status']=='needs_review' and diagnostic['verified'] is False
    assert all('DRAFT' in deck.warning for _ in deck.slides)
    assert sha256(source.read_bytes()).hexdigest()==before


def test_split_kazakh_year_cannot_be_presented_as_a_different_year():
    previous='қарахан атауымен байланысты тоғыз'
    current='жүз тоқсан тоғызыншы жылы қарахандықтар самани мемлекетін талқандады.'
    with pytest.raises(ValueError,match="unsupported numbers.*199"):
        _guard_split_source_number(current,previous,current,current)
    # A complete number within one segment is unchanged by unrelated context.
    _guard_split_source_number(current,'деректер бойынша',current,current)

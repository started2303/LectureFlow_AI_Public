"""Segment 92 of pass 7: a confirmed lecturer inaccuracy is recorded, never verified."""
from types import SimpleNamespace

import pytest

from app.models.claims import LearningUnit
from app.models.schemas import Segment, Transcript
from app.services.lecture_coverage import analyze
from app.services.slide_critic import formal_matrix_error, inspect_claims
from app.services.source_disposition import limitations, note_sections, source_inaccuracies

# Real segments 87-92.
REAL = ['Теперь рассмотрим дистрибутивность',
        'Пожалуйста, заметьте, если матрица А стоит слева от скобки',
        'То когда мы раскрываем скобки, матрица А также остается слева',
        'То же самое, если матрица А стоит справа от скобок',
        'То когда мы раскрываем скобки, матрица А остается также справа',
        'Эти два свойства следуют из того, что у нас не работает коммутативность относительно умножения для матриц.']


def lecture(texts):
    return Transcript(language='ru', model='f', device='f',
                      segments=[Segment(start=i * 4.0, end=i * 4.0 + 3, text=t) for i, t in enumerate(texts)])


def test_real_inaccuracy_is_a_distinct_limitation_with_quote_link_and_correction():
    t = lecture(REAL)
    found = [l for l in limitations(t) if l.kind == 'source_inaccuracy']
    assert len(found) == 1 and found[0].source_ids == [5] and found[0].source_quotes == [REAL[5]]
    assert found[0].source_timestamps == [20.0]
    assert 'самостоятельные свойства' in found[0].correction and 'не выводятся' in found[0].correction
    note = note_sections(SimpleNamespace(source_limitations=found), t)[0]
    assert note['title'] == 'Неточность в формулировке лектора'
    assert 'не принимается как верное' in note['text'][0] and '«' + REAL[5] + '»' in note['text'][0]
    assert note['paragraph_source_ids'] == [[5]]


@pytest.mark.parametrize('texts', [
    # Same wording without the distributivity context: an ordinary gap.
    ['Рассмотрим ассоциативность.', 'Эти два свойства следуют из того, что у нас не работает коммутативность относительно умножения для матриц.'],
    # Correct statements are never inaccuracies.
    REAL[:5] + ['Поэтому левую и правую дистрибутивность записывают отдельно.'],
    REAL[:5] + ['Эти два свойства записывают отдельно, потому что умножение матриц не коммутативно.'],
    # Other causal claims are not swept in.
    REAL[:5] + ['Эти два свойства следуют из определения сложения матриц.'],
])
def test_narrow_detector_does_not_absorb_other_statements(texts):
    assert source_inaccuracies(lecture(texts)) == []


def test_unit_gets_source_inaccuracy_status_not_covered():
    t = lecture(REAL)
    content = SimpleNamespace(claims=[], source_limitations=limitations(t),
        learning_units=[LearningUnit(title='Дистрибутивность', kind='property', source_ids=[5])])
    report = analyze(content, t)
    assert report['units'][0]['status'] == 'source_inaccuracy' and report['source_inaccuracy_units'] == 1
    assert report['missing_units'] == 0 and report['covered_units'] == 0


@pytest.mark.parametrize('claim', [
    'Два свойства дистрибутивности следуют из того, что не работает коммутативность относительно умножения для матриц.',
    'Дистрибутивность умножения матриц вытекает из отсутствия коммутативности.',
    'Левая и правая дистрибутивность получаются из некоммутативности умножения.',
])
def test_restating_the_inaccuracy_is_a_proven_error_without_a_model(claim, monkeypatch):
    assert formal_matrix_error(claim)['rule'] == 'distributivity_from_noncommutativity'
    monkeypatch.setattr('app.services.slide_critic.review_scientific', lambda *a, **k: pytest.fail('no model needed'))
    finding = inspect_claims([dict(item_id=0, claim=claim, evidence=[REAL[5]])], 'fixture')['findings'][0]
    assert finding['verdict'] == 'incorrect' and finding['method'] == 'formal_matrix_error'


@pytest.mark.parametrize('claim', [
    'Левая и правая дистрибутивность записываются отдельно, потому что умножение матриц не коммутативно.',
    'При раскрытии скобок матрица остаётся слева или справа, так как умножение матриц не коммутативно.',
    'Умножение матриц дистрибутивно относительно сложения.',
])
def test_correct_distributivity_statements_are_not_flagged(claim):
    assert formal_matrix_error(claim) is None


def test_inaccuracy_blocks_verified_export_but_not_the_draft():
    from pathlib import Path
    source = Path(__file__).resolve().parents[1].joinpath('app', 'services', 'jobs.py').read_text(encoding='utf-8')
    assert "if l.kind in {'source_inaccuracy','requires_visual_context'}" in source
    assert 'if notes_review or unverified_limits:' in source

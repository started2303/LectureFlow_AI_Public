"""Completeness of recovery: small source-based requests, bounded saturation
split, context never counted as coverage, independent completeness report.

Segment texts 26-66 are copied verbatim from the real lecture (pass 8 data)."""
import json
from types import SimpleNamespace

import pytest

from app.models.claims import AtomicClaim, ClaimBatch, LearningUnit
from app.models.content import Review
from app.models.schemas import Segment, Transcript
from app.services import atomic_content, llm, slide_critic

REAL = {
    26: "поэтому мы можем вынести тройку как множитель.",
    27: "Каждый элемент в матрице делим на 3.",
    28: "Первый элемент в первой строке делим на 3. Это будет 1. Также второй элемент в первой строке",
    29: "делим на 3. Это будет минус 2. И так далее. Для всех элементов матрицы мы получим вот такую",
    30: "матрицу. Теперь давайте сложим две матрицы. Матрицы складываются по соответствующим элементам. И",
    31: "И складываются матрицы только одинаковых размеров.",
    32: "В данном случае у нас матрицы имеют по три строки и два столбца.",
    33: "Берем первую строку в двух матрицах и первый элемент первой строки в первой матрице складываем с первым элементом первой строки второй матрицы.",
    34: "3 плюс минус 4 это минус 1.",
    35: "Теперь вторые элементы в первых строчках складываем.",
    36: "1 плюс 3 это 4.",
    37: "Ну и так далее для всех элементов двух матриц.",
    38: "Мы получим матрицу, равную сумме двух матриц.",
    39: "Точно так же мы можем вычесть из одной матрицы другую матрицу.",
    40: "Также вычитать будем поэлементно.",
    41: "3 минус минус 4 это 7.",
    42: "дальше 1, минус 3, минус 2, ну и так далее, надеюсь, принцип вам понятен.",
    43: "Как вы видите, матрицы не только бывают квадратные, а матрица может быть любых размеров.",
    47: "В первой матрице выберем первую строку, во второй матрице выберем первый столбец.",
    48: "И умножим первый элемент в первой матрице на первый элемент во второй матрице.",
    49: "Затем второй элемент в первой строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.",
    50: "И эти два произведения сложим.",
    51: "Это будет первый элемент в искомой матрице.",
    52: "Дальше в первой матрице выбираем вторую строку и умножаем первый элемент во второй строке на первый элемент в первом столбце второй матрицы.",
    53: "Дальше второй элемент во второй строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.",
    54: "И снова эти произведения складываем.",
    55: "Это будет второй элемент первого столбца искомой матрицы.",
    56: "Затем берем второй столбец во второй матрице, умножаем соответствующие два элемента и также умножаем следующие соответствующие два элемента.",
    57: "И произведение снова складываем. Это будет второй элемент первой строки искомой матрицы.",
    58: "Затем берем вторую строку в первой матрице и также ее элементы умножаем и складываем со вторым столбцом во второй матрице.",
    59: "Это будет второй элемент второго столбца искомой матрицы.",
    60: "И так далее.",
    61: "И мы получим матрицу произведения двух исходных матриц.",
    62: "Я вычислил для вас все значения.",
    63: "И давайте рассмотрим размеры матрицы.",
    64: "В первой матрице у нас две строки и два столбца.",
    65: "Во второй матрице две строки и три столбца.",
    66: "Умножить можно только те матрицы между собой,",
}

# Segment 60 is the whole utterance "И так далее." between 59 ("Это будет второй
# элемент второго столбца искомой матрицы.") and 61 ("И мы получим матрицу
# произведения двух исходных матриц."). It has no subject, operation, position or
# value, so no claim can be entailed by it alone; the result it leads to is
# stated in 61, which stays a target. The pass 8 expectations below counted 60
# as a recovery target and a coverage gap - that was wrong: like a topic
# announcement it is context-only (pass 10 follow-up b).
NO_ASSERTION = {60}

FILLER ='Матрица — это прямоугольная таблица, в строках и столбцах которой записаны числа.'


def lecture():
    """Real texts at their real indices; neutral educational filler elsewhere."""
    return Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=REAL.get(i, FILLER)) for i in range(104)])


def test_only_the_bare_transition_is_noneducational_among_real_segments():
    # Guards the expectations below: any broader classifier change fails here.
    from app.services.source_disposition import noneducational
    assert {i for i, text in REAL.items() if noneducational(text)} == NO_ASSERTION


def test_recovery_runs_become_small_separate_requests():
    t = lecture(); usable = dict(enumerate(t.segments))
    focus = set(range(30, 43)) | set(range(51, 63))
    batches = atomic_content.recovery_batches(focus, usable, limited={29})
    flat = [i for b in batches for i in b]
    # Every target exactly once; 60 is not a target (see NO_ASSERTION).
    assert sorted(flat) == sorted(focus - NO_ASSERTION) and len(flat) == len(set(flat))
    assert not set(flat) & NO_ASSERTION
    assert all(len(b) <= 5 and sum(len(usable[i].text) for i in b) <= 700 for b in batches)
    # The two uncovered runs of pass 8 never share a request.
    assert not any(set(b) & set(range(35, 43)) and set(b) & set(range(51, 63)) for b in batches)
    # The bare result "1 плюс 3 это 4." (36) stays with its operation (35).
    assert not any(b[0] == 36 for b in batches)


def test_limited_and_announcement_segments_are_never_targets():
    t = lecture(); usable = dict(enumerate(t.segments))
    usable[50] = Segment(start=200, end=203, text='Теперь рассмотрим транспонирование.')
    assert atomic_content.recovery_batches({29, 50, 51}, usable, limited={29}) == [[51]]


def _recording_model(cap, requests):
    def model(schema, prompt, validator, **kwargs):
        if schema is not ClaimBatch:
            raise ValueError('only extraction is simulated')
        records = json.loads(prompt.rsplit('\n', 1)[-1])
        primary = [r['source_id'] for r in records if not r.get('context_only')]
        requests.append(dict(primary=primary, context=[r['source_id'] for r in records if r.get('context_only')]))
        chosen = primary[:cap]  # the real model fills its unit cap chronologically
        return ClaimBatch.model_validate(dict(
            units=[dict(title='Матрица', kind='explanation', source_ids=[i]) for i in chosen],
            claims=[dict(unit_id=k, text='Матрица складывается поэлементно с матрицей того же размера.', source_ids=[i])
                    for k, i in enumerate(chosen)]))
    return model


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(llm, 'review_claims', lambda *a, **k: Review(issues=[]))
    monkeypatch.setattr(slide_critic, 'inspect_claims', lambda items, model: dict(findings=[], reviewed_ids=[], scope='fixture'))
    monkeypatch.setattr(atomic_content, 'save', lambda *a, **k: None)


def _run(t, events, **kwargs):
    try:
        atomic_content._extract_content(t, audit=events.append, progress=lambda *a: None, **kwargs)
    except Exception:
        pass  # downstream validation of placeholder claims is not under test here


def test_real_pass8_runs_are_primary_targets_with_context_and_are_analysed(monkeypatch, offline):
    t = lecture(); requests = []
    monkeypatch.setattr(llm, 'request_json', _recording_model(8, requests))
    focus = set(range(35, 43)) | set(range(51, 63))
    _run(t, [], focus_ids=focus)
    analysed = {i for r in requests for i in r['primary'][:8]}
    assert focus - NO_ASSERTION <= analysed   # 60 is not a target (see NO_ASSERTION)
    assert not any(set(r['primary']) & NO_ASSERTION for r in requests)
    assert not any(set(r['primary']) & set(range(35, 43)) and set(r['primary']) & set(range(51, 63)) for r in requests)
    # Neighbours are supplied only as read-only context.
    first = next(r for r in requests if 35 in r['primary'])
    assert {33, 34} <= set(first['context']) and not set(first['context']) & set(first['primary'])


def test_saturated_batch_is_split_until_every_segment_is_analysed(monkeypatch, offline):
    t = Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=f'Свойство номер {i} матрицы описывает её строки и столбцы.') for i in range(20)])
    monkeypatch.setattr(atomic_content.settings, 'analysis_window_chars', 3200)
    requests = []; events = []
    monkeypatch.setattr(llm, 'request_json', _recording_model(8, requests))
    _run(t, events)
    assert {i for r in requests for i in r['primary'][:8]} == set(range(20))
    split = [e for e in events if e.get('stage') == 'saturated_batch_split']
    assert split and split[0]['untouched'] == list(range(8, 20))
    assert all(len(r['primary']) <= 8 for r in requests[1:])


def test_saturation_splits_are_bounded(monkeypatch, offline):
    t = Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=f'Свойство номер {i} матрицы описывает её строки и столбцы.') for i in range(40)])
    monkeypatch.setattr(atomic_content.settings, 'analysis_window_chars', 3200)
    requests = []; events = []

    def stubborn(schema, prompt, validator, **kwargs):
        # Always fills the unit cap with ONE segment: the rest is never covered.
        if schema is not ClaimBatch:
            raise ValueError('only extraction is simulated')
        primary = [r['source_id'] for r in json.loads(prompt.rsplit('\n', 1)[-1]) if not r.get('context_only')]
        requests.append(primary)
        return ClaimBatch.model_validate(dict(
            units=[dict(title=f'Матрица {k}', kind='explanation', source_ids=[primary[0]]) for k in range(8)],
            claims=[dict(unit_id=0, text='Матрица складывается поэлементно с матрицей того же размера.', source_ids=[primary[0]])]))
    monkeypatch.setattr(llm, 'request_json', stubborn)
    _run(t, events)
    assert len(requests) - 1 <= atomic_content.SPLIT_BUDGET
    assert any(e.get('stage') == 'saturated_batch_split_exhausted' for e in events)


def test_every_original_batch_has_its_own_split_budget_and_strict_groups(monkeypatch, offline):
    # Pass 9: the first batch consumed a global budget; batches 2 and 3 could not split.
    t = Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=f'Свойство номер {i} матрицы описывает её строки и столбцы.') for i in range(54)])
    monkeypatch.setattr(atomic_content.settings, 'analysis_window_chars', 1100)
    requests = []; events = []
    monkeypatch.setattr(llm, 'request_json', _recording_model(8, requests))
    _run(t, events)
    split = [e for e in events if e.get('stage') == 'saturated_batch_split']
    assert len({e['origin'] for e in split}) >= 3
    groups = [g for e in split for g in e['requeued']]
    assert all(len(g) <= 5 and sum(len(t.segments[i].text) for i in g) <= 700 for g in groups)
    per_origin = {}
    for e in split:
        per_origin[e['origin']] = per_origin.get(e['origin'], 0) + len(e['requeued'])
    assert all(n <= atomic_content.SPLIT_BUDGET for n in per_origin.values())
    assert {i for r in requests for i in r['primary'][:8]} == set(range(54))


def _claim(i, ids, context=()):
    return AtomicClaim(id=i, text='Матрица складывается поэлементно.', topic='Сложение', kind='explanation', source_ids=list(ids),
                       source_timestamps=[float(j) * 4 for j in ids], source_quotes=['q'] * len(ids), context_source_ids=list(context))


def test_context_citations_never_count_as_covered():
    t = lecture()
    every = [_claim(k, [k]) for k in range(104) if k not in range(51, 63)]
    content = SimpleNamespace(claims=every + [_claim(200, [50, 51], context=[51])], source_limitations=[])
    gaps = set(atomic_content.coverage_gaps(content, t))
    assert set(range(51, 63)) - NO_ASSERTION <= gaps  # 51 only as context: still a gap
    assert not gaps & NO_ASSERTION                     # 60 has nothing to cover (see NO_ASSERTION)
    assert 51 not in atomic_content.covered_sources(content)
    content.claims[-1] = _claim(200, [50, 51])  # 51 cited as proof
    assert 51 in atomic_content.covered_sources(content)


def test_coverage_report_cannot_say_complete_with_uncovered_speech():
    from app.services.lecture_coverage import analyze
    t = lecture()
    content = SimpleNamespace(claims=[_claim(k, [k]) for k in range(104) if k not in range(35, 43)], source_limitations=[],
                              learning_units=[LearningUnit(title='Сложение', kind='explanation', source_ids=[33])])
    report = analyze(content, t)
    assert report['missing_units'] == 0 and report['covered_units'] == 1
    assert report['status'] == 'needs_review' and [35, 42] in report['uncovered_runs']
    assert set(range(35, 43)) <= set(report['missing_source_ids']) and report['completeness_check'] == 'checked'

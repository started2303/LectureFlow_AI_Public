"""Regressions on the real pass 4 transcript (segment texts copied verbatim).

Separates three causes: source limitations (visual context, transcript
ambiguity), model extraction gaps (bounded recovery fallback) and plan order.
"""
import pytest

from app.models.claims import ClaimPlan, LearningUnit
from app.models.schemas import Segment, Transcript
from app.services import atomic_content
from app.services.source_disposition import context_only, limitations, note_sections

REAL = {
    16: 'Теперь разберем простейшие операции с матрицами.',
    17: 'Матрицу можно умножить на число.',
    18: 'Для этого каждый элемент матрицы нужно умножить на это число.',
    19: 'Умножаем в первой строке первый элемент на 2.',
    20: 'Это будет 6.',
    21: 'Также второй элемент в первой строке умножаем на 2.',
    22: 'Это будет минус 12.',
    23: 'Ну и так далее умножаем все элементы матрицы.',
    24: 'Мы получим вот такую матрицу.',
    25: 'Давайте заметим, что в этой матрице все числа делятся на 3,',
    26: 'поэтому мы можем вынести тройку как множитель.',
    27: 'Каждый элемент в матрице делим на 3.',
    28: 'Первый элемент в первой строке делим на 3. Это будет 1. Также второй элемент в первой строке',
    29: 'делим на 3. Это будет минус 2. И так далее. Для всех элементов матрицы мы получим вот такую',
    30: 'матрицу. Теперь давайте сложим две матрицы. Матрицы складываются по соответствующим элементам. И',
    31: 'И складываются матрицы только одинаковых размеров.',
    32: 'В данном случае у нас матрицы имеют по три строки и два столбца.',
    33: 'Берем первую строку в двух матрицах и первый элемент первой строки в первой матрице складываем с первым элементом первой строки второй матрицы.',
    34: '3 плюс минус 4 это минус 1.',
    66: 'Умножить можно только те матрицы между собой,',
    67: 'где количество столбцов в первой матрице равно количеству строк во второй матрице и получившаяся',
    68: 'матрица у нас будет иметь размеры количество строк количество столбцов теперь рассмотрим',
    80: 'И последнее рассмотрим свойства операций над матрицами.',
    81: 'Первое свойство это коммутативность относительно сложения.',
    85: 'Четвертое и пятое свойства это ассоциативность относительно умножения',
    86: 'Эти пять свойств такие же, как и для обычных чисел',
    87: 'Теперь рассмотрим дистрибутивность',
    88: 'Пожалуйста, заметьте, если матрица А стоит слева от скобки',
    92: 'Эти два свойства следуют из того, что у нас не работает коммутативность относительно умножения для матриц.',
}


def transcript(ids):
    """Real texts at their indices; unrelated filler elsewhere keeps indices exact."""
    last = max(ids)
    return Transcript(language='ru', model='fixture', device='fixture', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=REAL.get(i, 'Здравствуйте.') if i in ids else 'Здравствуйте.')
        for i in range(last + 1)])


def test_visual_context_ambiguity_and_conflation_are_distinct_source_dispositions():
    t = transcript(list(range(16, 35)) + [66, 67, 68])
    found = {(item.kind, tuple(item.source_ids), item.evidence_needed) for item in limitations(t)}
    assert ('requires_visual_context', (19, 20), 'board_values') in found
    assert ('requires_visual_context', (21, 22), 'board_values') in found
    assert ('requires_visual_context', (24,), 'shown_material') in found
    assert ('requires_visual_context', (25, 26), 'board_values') in found
    assert ('transcript_ambiguity', (68,), 'complete_speech') in found
    marked = {i for _, ids, _ in found for i in ids}
    # Spoken operands ("3 плюс минус 4") and spoken definitions are never visual.
    assert not marked & {17, 18, 27, 30, 31, 32, 33, 34, 66, 67}


def test_announcements_are_context_but_content_is_not():
    for i in (16, 80, 87):
        assert context_only(REAL[i])
    for i in (17, 31, 81, 85, 86, 92):
        assert not context_only(REAL[i])
    assert not context_only('Теперь рассмотрим матрицу размера 2 на 3.')


def test_visual_note_never_claims_verification():
    t = transcript(list(range(16, 35)))
    content = type('C', (), {'source_limitations': [l for l in limitations(t) if l.kind == 'requires_visual_context']})()
    notes = note_sections(content, t)
    assert notes and all(n['title'] == 'Требуется визуальный контекст' and 'не проверен' in n['text'][0] for n in notes)


def test_visual_units_get_their_own_coverage_status():
    from types import SimpleNamespace
    from app.services.lecture_coverage import analyze
    t = transcript(list(range(16, 35)))
    content = SimpleNamespace(claims=[], source_limitations=limitations(t), learning_units=[
        LearningUnit(title='Пример умножения матрицы на число', kind='example', source_ids=[19, 20]),
        LearningUnit(title='Сложение матриц', kind='explanation', source_ids=[33])])
    report = analyze(content, t)
    assert [u['status'] for u in report['units']] == ['requires_visual_context', 'missing']
    assert report['requires_visual_context_units'] == 1 and 33 in report['missing_source_ids']
    # The independent completeness check sees the whole uncovered speech (this
    # fixture has no claims) but never the visual-only segments.
    assert report['status'] == 'needs_review' and report['completeness_check'] == 'checked'
    assert not set(report['uncovered_source_ids']) & {19, 20, 21, 22, 24, 25, 26}


def test_bounded_recovery_fallback_closes_real_pass4_extraction_gaps(monkeypatch):
    t = transcript([30, 31, 32, 33, 34, 80, 81, 85, 86, 87, 88, 92])
    usable = {i: s for i, s in enumerate(t.segments)}
    units = [LearningUnit(title='Сложение матриц', kind='explanation', source_ids=[32, 33]),
             LearningUnit(title='Свойства умножения матриц', kind='property', source_ids=[85, 86]),
             LearningUnit(title='Свойства умножения', kind='property', source_ids=[92])]
    focus = {i: usable[i] for i in (32, 33, 85, 86, 92)}
    events = []
    found = {tuple(c.source_ids): c.text for c in atomic_content.source_sentence_candidates(focus, usable, [], units, events.append)}
    assert found[(32,)] == 'В данном случае матрицы имеют по три строки и два столбца.'
    assert found[(33,)].startswith('Берем первую строку в двух матрицах')  # too long with "3 плюс минус 4": segment alone
    assert found[(85,)] == 'Четвертое и пятое свойства это ассоциативность относительно умножения.'
    # Demonstratives are resolved only from a cited topic announcement.
    assert found[(80, 86)] == 'Пять свойств операций над матрицами такие же, как и для обычных чисел.'
    assert found[(87, 92)].startswith('Два свойства дистрибутивности следуют из того')
    # Since pass 5 a fallback is produced even when the model proposed a
    # candidate (that paraphrase may still fail review); after the critic it is
    # dropped wherever a model claim for the same segment survives.
    assert atomic_content.source_sentence_candidates(focus, usable, [type('C', (), {'source_ids': [32, 33]})()], units[:1], events.append)


def test_unresolvable_demonstrative_is_not_guessed():
    t = Transcript(language='ru', model='f', device='f', segments=[Segment(start=0, end=1, text='Здравствуйте.'),
        Segment(start=1, end=2, text='Эти два свойства следуют из того, что не работает коммутативность.')])
    usable = dict(enumerate(t.segments)); events = []
    unit = LearningUnit(title='Свойства умножения', kind='property', source_ids=[1])
    assert atomic_content.source_sentence_candidates({1: usable[1]}, usable, [], [unit], events.append) == []
    assert events[-1]['stage'] == 'source_sentence_unresolved_reference'


def test_summary_step_follows_the_steps_it_combines():
    # Real pass 3/4 plan: claim 17 (sum of two products, 47-50) was shown before steps 11 (48-49) and 12 (49).
    sources = {15: [46, 47], 17: [47, 48, 49, 50], 11: [48, 49], 12: [49]}
    plan = ClaimPlan(lecture_title='Матрицы', slides=[dict(title='Операции умножения', claim_ids=[15, 17, 11, 12])])
    assert atomic_content.order_steps(plan, sources).slides[0].claim_ids == [15, 11, 12, 17]

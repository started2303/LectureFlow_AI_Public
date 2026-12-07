"""Regressions on real pass 5 critic rejections and recovery fallback output."""
import pytest

from app.models.claims import LearningUnit
from app.models.schemas import Segment
from app.services import atomic_content, slide_critic
from app.services.slide_critic import formal_matrix_error, formal_sentences, spoken_arithmetic, sum_entry_step

TRANSPOSE_CONTEXT = 'транспонирование чтобы транспонировать матрицу нам нужно записать ее строки как столбцы выбираем'


@pytest.mark.parametrize('claim,context', [
    ('Сумма элементов матриц 3 и -4 равна -1.', ''),
    ('Первый элемент первой строки в первой матрице складывается с первым элементом первой строки второй матрицы.', ''),
    ('Берем первую строку в двух матрицах и первый элемент первой строки в первой матрице складываем с первым элементом первой строки второй матрицы.', ''),
    ('Чтобы транспонировать матрицу нам нужно записать ее строки как столбцы', ''),
    ('Транспонирование матрицы дважды даёт исходную матрицу.', ''),
    ('И мы получили транспонированную матрицу', TRANSPOSE_CONTEXT),
    ('Выбираем вторую строку и записываем ее как второй столбец.', TRANSPOSE_CONTEXT),
    ('Дальше третью строку записываем как столбец.', TRANSPOSE_CONTEXT),
    ('Умножить можно только те матрицы между собой, где количество столбцов в первой матрице равно количеству строк во второй матрице.', ''),
])
def test_real_pass5_false_rejections_are_formally_proven(claim, context):
    assert formal_sentences(claim, context)


@pytest.mark.parametrize('claim,context', [
    # Without the transposition context these steps are not proven.
    ('Выбираем вторую строку и записываем ее как второй столбец.', ''),
    ('И мы получили транспонированную матрицу', ''),
    ('Выбираем вторую строку и записываем ее как третий столбец.', TRANSPOSE_CONTEXT),
    ('Первый элемент первой строки в первой матрице складывается со вторым элементом первой строки второй матрицы.', ''),
    ('Умножить можно только те матрицы между собой,', ''),
])
def test_unproven_or_mismatched_variants_still_go_to_review(claim, context):
    assert formal_sentences(claim, context) is None


def test_spoken_arithmetic_is_exact_and_wrong_results_are_errors():
    assert spoken_arithmetic('3 плюс минус 4 это минус 1.')['rule'] == 'spoken_arithmetic'
    assert 'verdict' not in spoken_arithmetic('3 минус минус 4 это 7.')  # 3 - (-4) = 7
    assert spoken_arithmetic('1 плюс 3 это 4.') and 'verdict' not in spoken_arithmetic('1 плюс 3 это 4.')
    wrong = spoken_arithmetic('3 плюс минус 4 это 1.')
    assert wrong['verdict'] == 'incorrect'
    assert formal_matrix_error('Складываем элементы. 3 плюс минус 4 это 1.')['rule'] == 'spoken_arithmetic'
    assert spoken_arithmetic('Матрица имеет 3 строки.') is None


def test_entry_step_requires_the_same_position():
    assert sum_entry_step('Второй элемент первой строки первой матрицы складываем с вторым элементом первой строки второй матрицы')
    # Different element or different row: not entrywise addition.
    assert sum_entry_step('Второй элемент первой строки первой матрицы складываем с первым элементом первой строки второй матрицы') is None
    assert sum_entry_step('Второй элемент первой строки первой матрицы складываем с вторым элементом второй строки второй матрицы') is None


def _usable(texts):
    return {i: Segment(start=float(i), end=float(i) + 1, text=t) for i, t in texts.items()}


def test_fallback_never_returns_a_fragment_and_trims_a_dangling_clause():
    usable = _usable({66: 'Умножить можно только те матрицы между собой,',
                      67: 'где количество столбцов в первой матрице равно количеству строк во второй матрице и получившаяся',
                      68: 'матрица у нас будет иметь размеры количество строк количество столбцов теперь рассмотрим'})
    unit = LearningUnit(title='Умножение матриц', kind='definition', source_ids=[66])
    events = []
    found = atomic_content.source_sentence_candidates({66: usable[66]}, usable, [], [unit], events.append, excluded=frozenset({68}))
    assert [(c.source_ids, c.text) for c in found] == [([66, 67], 'Умножить можно только те матрицы между собой, где количество столбцов '
                                                         'в первой матрице равно количеству строк во второй матрице.')]
    # The garbled segment 68 is a source limitation and never joins the sentence.
    assert all(68 not in c.source_ids for c in found)


def test_fallback_keeps_meaningful_conjunctions():
    usable = _usable({94: 'Так как во второй матрице в столбце только два элемента, а в первой матрице в строке три элемента.'})
    unit = LearningUnit(title='Пример', kind='example', source_ids=[94])
    found = atomic_content.source_sentence_candidates({94: usable[94]}, usable, [], [unit], lambda e: None)
    assert found[0].text.startswith('Так как во второй матрице')
    assert atomic_content._clean_sentence('Ну и так далее умножаем все элементы матрицы.').startswith('И так далее')

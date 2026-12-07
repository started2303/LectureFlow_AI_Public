"""Deterministic detection of proven matrix errors and numeric role fixes (real pass 3 texts)."""
import json
from pathlib import Path

import pytest

from app.services.numeric_evidence import mentions, numeric_guard
from app.services.slide_critic import formal_matrix_error, formal_sentences, inspect_claims

S21 = ('То же самое касается умножения: произведение двух матриц можно сначала перемножить, а потом транспонировать, '
       'или сначала транспонировать каждую матрицу, а потом перемножить.')


def test_real_s21_transpose_product_error_is_detected_without_a_model(monkeypatch):
    monkeypatch.setattr('app.services.slide_critic.review_scientific',
                        lambda *a, **k: pytest.fail('a proven error must not depend on the model'))
    report = inspect_claims([dict(item_id=0, claim=S21, evidence=['То же самое касается относительно умножения.'])], 'fixture')
    finding = report['findings'][0]
    assert finding['verdict'] == 'incorrect' and finding['method'] == 'formal_matrix_error'
    assert finding['proof']['rule'] == 'transpose_product_order'


@pytest.mark.parametrize('text', [
    'Транспонирование произведения двух матриц равно произведению транспонированных матриц в обратном порядке.',
    'Можно сначала транспонировать каждую матрицу, а потом перемножить их в обратном порядке.',
    'Можно сначала сложить две матрицы, а потом транспонировать сумму.',
    'Сначала транспонировать каждую матрицу, а потом сложить их.',
])
def test_correct_or_unrelated_statements_are_not_flagged(text):
    assert formal_matrix_error(text) is None


def test_reverse_order_rule_has_a_formal_proof():
    assert formal_sentences('Транспонирование произведения двух матриц равно произведению '
                            'транспонированных матриц в обратном порядке.')[0]['rule'] == 'transpose_product'


def test_count_after_row_is_a_quantity_not_a_row_ordinal():
    # The role no longer depends on word order.
    assert mentions('в строке три элемента') == mentions('Три элемента в строке.')
    assert mentions('в строке три элемента')[0].role == 'quantity' and mentions('в строке три элемента')[0].unit == 'element'
    assert mentions('строка два')[0].role == 'ordinal'
    source = 'Так как во второй матрице в столбце только два элемента, а в первой матрице в строке три элемента.'
    numeric_guard('Во второй матрице в столбце два элемента, а в первой матрице в строке три элемента.', source)
    with pytest.raises(ValueError):
        numeric_guard('Во второй матрице в столбце три элемента, а в первой матрице в строке четыре элемента.', source)


def test_elliptical_ordinal_takes_the_parallel_role_not_the_next_clause_noun():
    source = 'В первой матрице у нас две строки и два столбца. Во второй матрице две строки и три столбца.'
    claim = 'Во второй матрице две строки и три столбца; в первой — две строки и два столбца.'
    assert [m.unit for m in mentions(claim) if m.role == 'ordinal'] == ['matrix', 'matrix']
    numeric_guard(claim, source)
    with pytest.raises(ValueError):
        numeric_guard(claim.replace('в первой — две строки', 'в первой — три строки'), source)


def test_real_pass4_transpose_steps_bind_their_continuation_and_are_proven():
    from app.models.claims import ClaimDraft
    from app.models.schemas import Segment
    from app.services.atomic_content import bind_continuations
    from app.services.content import evidence_guard
    texts = {69: 'транспонирование чтобы транспонировать матрицу нам нужно записать ее строки как столбцы выбираем',
             70: 'Выбираем первую строку в матрице и записываем ее', 71: 'как первый столбец.',
             72: 'Теперь выбираем вторую строку и записываем ее', 73: 'как второй столбец.',
             74: 'Дальше третью строку записываем как столбец.'}
    usable = {i: Segment(start=float(i), end=float(i) + 1, text=t) for i, t in texts.items()}
    cases = [('Для транспонирования матрицы первую строку записывают как первый столбец.', [69, 70], [69, 70, 71], True),
             ('Вторую строку матрицы записывают как второй столбец при транспонировании.', [69, 71, 72], [69, 71, 72, 73], True),
             # The lecture never names the third column: still unsupported.
             ('Третью строку матрицы записывают как третий столбец при транспонировании.', [70, 72, 74], [70, 71, 72, 74], False)]
    for text, cited, expected, supported in cases:
        item = bind_continuations(ClaimDraft(text=text, topic='Транспонирование', kind='algorithm', source_ids=cited), usable)
        assert item.source_ids == expected and item.text == text
        proof = ' '.join(usable[i].text for i in item.source_ids)
        if supported:
            evidence_guard(text, proof)
            assert formal_sentences(text)[0]['rule'] == 'transpose_row_to_same_column'
        else:
            with pytest.raises(ValueError):
                evidence_guard(text, proof)

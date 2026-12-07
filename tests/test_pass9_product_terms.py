"""Pass 9 segments 51-60: closed product-term forms and the source-linked sum.

All positive strings are exact pass 9 texts (claims rejected by qwen3:8b or
verbatim source); negatives must never receive a formal proof."""
import pytest

from app.services.slide_critic import formal_sentences, inspect_claims, matrix_product_term, product_sum_link
from app.services.source_disposition import noneducational

S52 = 'Дальше в первой матрице выбираем вторую строку и умножаем первый элемент во второй строке на первый элемент в первом столбце второй матрицы.'
S53 = 'Дальше второй элемент во второй строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.'
S54 = 'И снова эти произведения складываем.'
S55 = 'Это будет второй элемент первого столбца искомой матрицы.'
S56 = 'Затем берем второй столбец во второй матрице, умножаем соответствующие два элемента и также умножаем следующие соответствующие два элемента.'
S57 = 'И произведение снова складываем. Это будет второй элемент первой строки искомой матрицы.'
S49 = 'Затем второй элемент в первой строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.'


@pytest.mark.parametrize('text,expected', [
    (S52, (2, 1, 1)),
    (S53, (2, 2, 1)),
    (S49, (1, 2, 1)),
    ('Во второй строке первой матрицы первый элемент умножается на первый элемент первого столбца второй матрицы.', (2, 1, 1)),
    ('Во второй строке первой матрицы второй элемент умножается на второй элемент первого столбца второй матрицы.', (2, 2, 1)),
    ('Первый элемент первой строки первой матрицы умножается на первый элемент первого столбца второй матрицы.', (1, 1, 1)),
])
def test_real_pass9_product_terms_are_proven(text, expected):
    term = matrix_product_term(text)
    assert (term['row'], term['summation_index'], term['column']) == expected


@pytest.mark.parametrize('text', [
    # k on the left differs from k on the right
    'Во второй строке первой матрицы первый элемент умножается на второй элемент первого столбца второй матрицы.',
    'Дальше второй элемент во второй строке первой матрицы умножаем на первый элемент первого столбца второй матрицы.',
    # the selected row differs from the row of the term
    'Дальше в первой матрице выбираем вторую строку и умножаем первый элемент в первой строке на первый элемент в первом столбце второй матрицы.',
    # row and column swapped between the matrices
    'Во втором столбце первой матрицы первый элемент умножается на первый элемент первой строки второй матрицы.',
    # other objects
    'Во второй строке обратной матрицы первый элемент умножается на первый элемент первого столбца второй матрицы.',
    'Во второй строке первой матрицы первый элемент умножается на первый элемент первого столбца третьей матрицы.',
    'Первый элемент первой строки матрицы A в степени -1 умножается на первый элемент первого столбца второй матрицы.',
    # extra conditions never ride on the closed form
    'Во второй строке первой матрицы первый элемент умножается на первый элемент первого столбца второй матрицы, если матрицы квадратные.',
    # implicit row (segment 56) is not forced
    S56,
])
def test_variants_outside_the_closed_forms_are_not_proven(text):
    assert matrix_product_term(text) is None


def test_sum_is_linked_only_to_two_verified_terms_of_the_named_entry():
    context = ' '.join([S52, S53])
    proof = product_sum_link(S54 + ' ' + S55, context)
    assert proof['rule'] == 'product_sum_link' and (proof['row'], proof['column']) == (2, 1) and proof['summation_indices'] == [1, 2]
    # Real fallback wording without the leading "И".
    assert product_sum_link('Снова эти произведения складываем. Это будет второй элемент первого столбца искомой матрицы.', context)


@pytest.mark.parametrize('claim,context', [
    # named entry does not match the terms (row/column swapped)
    (S54 + ' Это будет первый элемент второго столбца искомой матрицы.', ' '.join([S52, S53])),
    # "строки" names (1,2): terms are (2,1)
    (S54 + ' Это будет второй элемент первой строки искомой матрицы.', ' '.join([S52, S53])),
    # only one verified term
    (S54 + ' ' + S55, S52),
    # two terms with the SAME k
    (S54 + ' ' + S55, ' '.join([S52, S52])),
    # implicit row: segment 56 is not a verified term (segment 57 is not forced)
    (S57, ' '.join([S56])),
    # another matrix
    (S54 + ' Это будет второй элемент первого столбца обратной матрицы.', ' '.join([S52, S53])),
])
def test_sum_link_negatives(claim, context):
    assert product_sum_link(claim, context) is None


def test_critic_no_longer_needs_the_model_for_the_real_pass9_steps(monkeypatch):
    sent = []
    monkeypatch.setattr('app.services.slide_critic.review_scientific',
                        lambda items, model: sent.extend(i['item_id'] for i in items) or
                        [dict(item_id=i['item_id'], verdict='unclear', reason='model would decide') for i in items])
    report = inspect_claims([
        dict(item_id=0, claim=S52, evidence=[S52], context=[S53, S54, S55]),
        dict(item_id=1, claim=S53, evidence=[S53], context=[S52, S54, S55]),
        dict(item_id=2, claim='Снова эти произведения складываем. Это будет второй элемент первого столбца искомой матрицы.',
             evidence=[S54, S55], context=[S52, S53]),
        dict(item_id=3, claim=S56, evidence=[S56], context=[S55, S57])], 'fixture')
    verdicts = {f['item_id']: f['verdict'] for f in report['findings']}
    assert verdicts[0] == verdicts[1] == verdicts[2] == 'clear'
    assert sent == [3] and verdicts[3] == 'unclear'


@pytest.mark.parametrize('text,expected', [
    ('Если вам понравился мой урок, можете подписаться на мой канал.', True),
    ('На сегодня это все. Вопросы и пожелания по урокам пишите в комментариях. Всем пока!', True),
    ('Теперь рассмотрим дистрибутивность', True),
    ('Каждый элемент в матрице делим на 3.', False),
    ('На сегодня это все: матрица складывается поэлементно.', False),
])
def test_noneducational_narration(text, expected):
    assert noneducational(text) is expected


def test_formal_sentences_cover_a_paragraph_of_real_steps():
    proofs = formal_sentences(' '.join([S52, S53]), '')
    assert [p['rule'] for p in proofs] == ['matrix_product_term', 'matrix_product_term']

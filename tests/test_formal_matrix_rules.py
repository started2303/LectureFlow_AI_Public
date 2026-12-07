"""Closed formal proofs for unambiguous matrix rules.

Positive cases are real assertions that the local critic rejected in saved
audits (data/quality/v163-continuation). Negative cases must still reach the
independent critic: reversed roles, partial statements, garbled ASR and extra
clauses are never proven formally.
"""
import pytest
from app.services.slide_critic import formal_matrix_rule,formal_sentences,inspect_claims,matrix_dimension_order


PROVEN=[
    'Первый индекс элемента матрицы указывает на номер строки.',
    'Второй индекс элемента матрицы указывает на номер столбца.',
    'Первое число в размере матрицы обозначает количество строк.',
    'Первое число – это количество строк, второе число – количество столбцов.',
    'Матрица — это таблица произвольных элементов.',
    'Матрица определяется как таблица произвольных элементов.',
    'Матрицы обозначаются заглавными буквами и заключаются в скобки.',
    'Матрица может состоять из одной строки или одного столбца.',
    'Матрица, состоящая из одной строки или одного столбца, называется вектором.',
    'Матрицы складываются только при одинаковых размерах.',
    'И складываются матрицы только одинаковых размеров.',
    'Матрицы вычитаются поэлементно.',
    'Для умножения матрицы на число каждый элемент матрицы нужно умножить на это число.',
    'Матрицу можно умножить на число.',
    'Умножить можно только те матрицы между собой, где количество столбцов в первой матрице равно количеству строк во второй матрице.',
    'Матрицы можно умножить, если число столбцов первой матрицы равно числу строк второй матрицы.',
    'Умножение матриц в общем случае не коммутативно.',
    'Сложение матриц коммутативно.',
    'Чтобы транспонировать матрицу, строки исходной матрицы записывают как столбцы в полученной матрице.',
    'При транспонировании вторую строку записываем как второй столбец.',
    'Если транспонировать два раза одну и ту же матрицу, то получим исходную матрицу.',
    'Транспонирование суммы двух матриц равно сумме их транспонированных матриц.',
]


@pytest.mark.parametrize('text',PROVEN)
def test_real_false_rejections_receive_a_formal_proof(text):
    assert formal_sentences(text)


REJECTED_OR_MODEL=[
    # Reversed roles and contradictions.
    'Первый индекс элемента матрицы указывает на номер столбца.',
    'Первый индекс соответствует второй строке, а второй индекс — столбцу.',
    'Первое число в размере матрицы обозначает количество столбцов.',
    'Умножить можно только те матрицы, где количество строк в первой матрице равно количеству строк во второй матрице.',
    'Умножить можно только те матрицы, где количество столбцов в первой матрице равно количеству столбцов во второй матрице.',
    'Умножение матриц коммутативно.',
    'При транспонировании вторую строку записываем как третий столбец.',
    'При транспонировании столбцы матрицы становятся диагональю.',
    'Матрицы складываются только при разных размерах.',
    # Incomplete or unresolved statements remain the critic's decision.
    'Транспонировать две матрицы, потом сложить их.',
    'Можно сначала сложить две матрицы, потом транспонировать сумму, или наоборот сначала транспонировать матрицы, потом сложить их.',
    'Вторые элементы в первых строчках складываем.',
    'Ну и так далее умножаем все элементы матрицы.',
    'Также можно выносить число λ за скобки.',
    # Extra clauses can never piggyback on a proven sentence.
    'Матрицу можно умножить на число, поэтому матрицы любых размеров можно умножать.',
    'Матрицы складываются только при одинаковых размерах. Поэтому любые матрицы можно умножать.',
]


@pytest.mark.parametrize('text',REJECTED_OR_MODEL)
def test_reversed_partial_or_extended_claims_are_not_formally_proven(text):
    assert formal_sentences(text) is None


def test_worded_and_digit_dimensions_must_agree():
    assert matrix_dimension_order('В данной матрице у нас три строки и три столбца. И размер данной матрицы будет 3х3.')
    assert matrix_dimension_order('В этой матрице имеется n строк и m столбцов, при этом размер данной матрицы составляет n на m.')
    assert matrix_dimension_order('В данной матрице у нас три строки и два столбца. И размер данной матрицы будет 2х3.') is None
    assert matrix_dimension_order('В этой матрице имеется n строк и m столбцов, при этом размер данной матрицы составляет m на n.') is None


def test_paragraph_needs_a_proof_for_every_sentence():
    proven='Матрицы складываются только при одинаковых размерах. Матрицы вычитаются поэлементно.'
    assert [p['rule'] for p in formal_sentences(proven)]==['sum_same_size','sum_elementwise']
    assert formal_sentences(proven+' Это будет 6.') is None


def test_inspect_claims_sends_unproven_items_to_the_critic(monkeypatch):
    seen=[]
    def critic(items,model):
        seen.extend(i['item_id'] for i in items)
        return [dict(item_id=i['item_id'],verdict='incorrect',reason='first index refers to a row number') for i in items]
    monkeypatch.setattr('app.services.slide_critic.review_scientific',critic)
    report=inspect_claims([
        dict(item_id=0,claim='Первый индекс элемента матрицы указывает на номер строки.',evidence=['первый индекс – это будет номер строки.']),
        dict(item_id=1,claim='Первый индекс элемента матрицы указывает на номер столбца.',evidence=['первый индекс – это будет номер строки.'])],'fixture')
    verdicts={f['item_id']:(f['verdict'],f['method']) for f in report['findings']}
    assert verdicts[0]==('clear','verified_formal_matrix_rules')
    assert verdicts[1]==('incorrect','local_scientific_critic') and seen==[1]


def test_single_rule_reports_identity():
    assert formal_matrix_rule('Сложение матриц коммутативно.')['rule']=='sum_commutative'


def test_transposition_steps_are_proven_only_inside_a_proven_transposition():
    text=('Чтобы транспонировать матрицу, нам нужно записать ее строки как столбцы. '
          'Выбираем первую строку в матрице и записываем ее как первый столбец. '
          'Теперь выбираем вторую строку и записываем ее как второй столбец. И мы получили транспонированную матрицу.')
    assert [p['rule'] for p in formal_sentences(text)][-1]=='transpose_conclusion'
    # Without the proven definition the same steps go to the critic.
    assert formal_sentences('Выбираем первую строку в матрице и записываем ее как первый столбец.') is None
    assert formal_sentences(text.replace('как второй столбец','как третий столбец')) is None
    # "third row as a column" names no column but is true inside a proven
    # transposition: every row is written as a column (policy since pass 5).
    assert formal_sentences(text+' Дальше третью строку записываем как столбец.')[-1]['rule']=='transpose_row_to_column'
    assert formal_sentences('Дальше третью строку записываем как столбец.') is None


def test_transpose_notation_and_prime():
    text=('Если исходную матрицу обозначить как A, то транспонированная матрица обозначается как A с индексом t. '
          'Очень часто вместо индекса t ставят просто штрих. И это означает транспонированную матрицу матрицы A.')
    assert formal_sentences(text)
    assert formal_sentences('И это означает транспонированную матрицу матрицы A.') is None


def test_partially_proven_paragraph_sends_only_the_rest_with_verified_context(monkeypatch):
    sent=[]
    def critic(items,model):
        sent.extend(items)
        return [dict(item_id=i['item_id'],verdict='unclear',reason='the cited dimensions belong to an unnamed example') for i in items]
    monkeypatch.setattr('app.services.slide_critic.review_scientific',critic)
    rule='Умножить можно только те матрицы, где количество столбцов в первой равно количеству строк во второй.'
    example='В первой матрице две строки и два столбца, а во второй — две строки и три столбца.'
    report=inspect_claims([dict(item_id=7,claim=example+' '+rule,evidence=[example,rule])],'fixture')
    assert sent[0]['text']==example and sent[0]['formally_verified_context']==[rule]
    finding=report['findings'][0]
    # The critic's rejection of the unproven sentence still rejects the paragraph.
    assert finding['verdict']=='unclear' and finding['formal_proofs'][0]['rule']=='product_compatibility'


def test_prime_transpose_notation_from_real_pass3_rejections():
    for text in ['Транспонированную матрицу обозначают штрихом вместо индекса t','Транспонированная матрица может обозначаться как A с штрихом.']:
        assert formal_sentences(text)
    assert formal_sentences('Обратную матрицу обозначают штрихом.') is None

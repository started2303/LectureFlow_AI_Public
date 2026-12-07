"""Segment 79 of pass 6: transpose notation proven only as stated by the source."""
import pytest

from app.services.slide_critic import inspect_claims, transpose_notation_from_source

# Real segments 76-79 (ASR writes Latin A and Cyrillic А for the same matrix).
S76 = 'Если исходную матрицу обозначить как A, то транспонированная'
S77 = 'матрица обозначается как A с индексом t.'
S78 = 'Очень часто вместо индекса t ставят просто штрих.'
S79 = 'И это означает транспонированную матрицу матрицы А.'
SOURCE = ' '.join([S76, S77, S78, S79])

# The two real pass 6 candidates rejected by qwen3:8b.
PASS6_FIRST = 'Обозначение A с индексом t означает транспонированную матрицу матрицы А.'
PASS6_SECOND = 'Транспонированная матрица матрицы А обозначается как A с индексом t или штрихом.'


@pytest.mark.parametrize('claim,context', [
    (PASS6_FIRST, ' '.join([S77, S79])),
    (PASS6_SECOND, ' '.join([S77, S78, S79])),
    ('Транспонированная матрица обозначается как A с индексом t.', ' '.join([S76, S77])),
    ('Обозначение A с верхним индексом t обозначает транспонированную матрицу.', SOURCE),
])
def test_source_stated_notation_is_proven(claim, context):
    assert transpose_notation_from_source(claim, context)['rule'] == 'transpose_notation_from_source'


@pytest.mark.parametrize('claim,context', [
    # Wrong mathematics or other objects.
    ('Обозначение A с индексом t означает обратную матрицу матрицы А.', SOURCE),
    ('Обозначение A с индексом -1 означает транспонированную матрицу матрицы А.', SOURCE),
    ('Обозначение A с индексом 2 означает транспонированную матрицу.', SOURCE),
    ('Транспонированная матрица обозначается как A в квадрате.', SOURCE),
    # Different matrices in one sentence.
    ('Обозначение A с индексом t означает транспонированную матрицу матрицы B.', SOURCE),
    ('Транспонированная матрица матрицы B обозначается как A с индексом t.', SOURCE),
    # The source does not state this notation / symbol / prime.
    (PASS6_FIRST, 'Матрицу можно умножить на число.'),
    (PASS6_FIRST, 'Транспонированная матрица обозначается как B с индексом t.'),
    (PASS6_SECOND, ' '.join([S76, S77])),
    # Extra clauses never ride on the closed form.
    ('Обозначение A с индексом t означает транспонированную матрицу, и она всегда квадратная.', SOURCE),
    # Not a notation statement.
    ('Транспонированная матрица всегда симметрична.', SOURCE),
])
def test_other_statements_are_not_proven(claim, context):
    assert transpose_notation_from_source(claim, context) is None


def test_pass6_candidates_no_longer_depend_on_the_model(monkeypatch):
    sent = []
    def critic(items, model):
        sent.extend(i['item_id'] for i in items)
        return [dict(item_id=i['item_id'], verdict='unclear', reason='would be decided by the model') for i in items]
    monkeypatch.setattr('app.services.slide_critic.review_scientific', critic)
    report = inspect_claims([dict(item_id=0, claim=PASS6_FIRST, evidence=[S77, S79], context=[S76, S78]),
                             dict(item_id=1, claim=PASS6_SECOND, evidence=[S77, S78, S79], context=[S76]),
                             dict(item_id=2, claim='Обозначение A с индексом t означает обратную матрицу матрицы А.',
                                  evidence=[S77, S79], context=[S76, S78])], 'fixture')
    verdicts = {f['item_id']: (f['verdict'], f['method']) for f in report['findings']}
    assert verdicts[0] == ('clear', 'verified_formal_matrix_rules')
    assert verdicts[1] == ('clear', 'verified_formal_matrix_rules')
    assert verdicts[2] == ('unclear', 'local_scientific_critic') and sent == [2]

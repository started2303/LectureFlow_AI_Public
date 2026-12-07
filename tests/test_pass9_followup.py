"""Pass 9 follow-up: segment 51 (deterministic result of two products), lexical
repair cache and identical-repeat guard, and the vocabulary rule on the six
pass 9 cases. Segment texts are verbatim from the real lecture."""
import json

import pytest

from app.models.claims import ClaimDraft, ClaimRepairs
from app.models.schemas import Segment
from app.services import atomic_content, llm
from app.services.grounding import missing_vocabulary
from app.services.slide_critic import RESULT_ENTRY_TEXT, formal_matrix_error, inspect_claims, product_result_link, source_product_result

S = {
    46: 'Теперь мы умножим две матрицы.',
    47: 'В первой матрице выберем первую строку, во второй матрице выберем первый столбец.',
    48: 'И умножим первый элемент в первой матрице на первый элемент во второй матрице.',
    49: 'Затем второй элемент в первой строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.',
    50: 'И эти два произведения сложим.',
    51: 'Это будет первый элемент в искомой матрице.',
    52: 'Дальше в первой матрице выбираем вторую строку и умножаем первый элемент во второй строке на первый элемент в первом столбце второй матрицы.',
}
WRONG = 'Первый элемент искомой матрицы является первым элементом первой строки первой матрицы.'


def usable():
    return {i: Segment(start=i * 4.0, end=i * 4.0 + 3, text=t) for i, t in S.items()}


def test_segment51_result_is_generated_deterministically_and_cites_48_51():
    events = []
    found = [c for c in atomic_content.source_math_candidates(usable(), usable(), events.append) if 51 in c.source_ids]
    assert [(c.source_ids, c.text) for c in found] == [([48, 49, 50, 51], RESULT_ENTRY_TEXT)]
    assert source_product_result([S[i] for i in range(47, 52)])['summation_indices'] == [1, 2]


def test_segment51_result_is_formally_proven_from_the_source_context():
    context = ' '.join(S[i] for i in range(46, 53))
    assert product_result_link(RESULT_ENTRY_TEXT, context)['rule'] == 'product_result_link'


@pytest.mark.parametrize('broken', [
    {47: 'В первой матрице выберем вторую строку, во второй матрице выберем первый столбец.'},   # not entry (1,1)
    {49: 'Затем первый элемент в первой строке первой матрицы умножаем на первый элемент первого столбца второй матрицы.'},  # same k twice
    {50: 'И эти два произведения вычтем.'},                                                      # no stated sum
    {51: 'Это будет второй элемент в искомой матрице.'},                                         # another entry named
])
def test_segment51_proof_and_generation_need_every_source_step(broken):
    texts = dict(S); texts.update(broken)
    context = ' '.join(texts[i] for i in range(46, 53))
    assert product_result_link(RESULT_ENTRY_TEXT, context) is None
    assert source_product_result([texts[i] for i in range(47, 52)]) is None


def test_wrong_pass9_candidate_stays_rejected_even_with_segment_47_cited(monkeypatch):
    monkeypatch.setattr('app.services.slide_critic.review_scientific', lambda *a, **k: pytest.fail('no model needed'))
    assert formal_matrix_error(WRONG)['rule'] == 'product_entry_is_not_factor_entry'
    finding = inspect_claims([dict(item_id=0, claim=WRONG, evidence=[S[47], S[51]], context=[S[48], S[49], S[50]])], 'fixture')['findings'][0]
    assert finding['verdict'] == 'incorrect' and finding['method'] == 'formal_matrix_error'
    assert formal_matrix_error('Первый элемент искомой матрицы равен сумме двух произведений.') is None


# ---- lexical repair ------------------------------------------------------------
DRAFT = ClaimDraft(text='Первый элемент первой строки матрицы делим на число.', topic='Деление', kind='operation', source_ids=[27, 28])
SRC = {27: Segment(start=108, end=111, text='Каждый элемент в матрице делим на 3.'),
       28: Segment(start=112, end=115, text='Первый элемент в первой строке делим на 3. Это будет 1. Также второй элемент в первой строке')}


def test_the_same_draft_is_repaired_once_per_analysis(monkeypatch):
    calls = []
    def model(schema, prompt, validator, **kwargs):
        calls.append(prompt)
        return ClaimRepairs.model_validate({'claims': [{'claim_id': 0, 'text': 'Первый элемент в первой строке делим на 3.', 'source_ids': [28]}]})
    monkeypatch.setattr(llm, 'request_json', model)
    token = atomic_content.REPAIR_CACHE.set({})
    try:
        events = []
        first = atomic_content.repair_vocabulary([DRAFT], SRC, events.append)
        second = atomic_content.repair_vocabulary([DRAFT, DRAFT], SRC, events.append)
    finally:
        atomic_content.REPAIR_CACHE.reset(token)
    assert len(calls) == 1 and [c.text for c in first] == [c.text for c in second] == ['Первый элемент в первой строке делим на 3.']
    assert [e['accepted'] for e in events if e['stage'] == 'lexical_repair_cache_hit'] == [True]  # one result per draft


def test_a_failed_draft_is_not_retried_in_another_batch(monkeypatch):
    calls = []
    def model(schema, prompt, validator, **kwargs):
        calls.append(prompt)
        return ClaimRepairs.model_validate({'claims': [{'claim_id': 0, 'text': 'Элементы матрицы получают новое значение.', 'source_ids': [27]}]})
    monkeypatch.setattr(llm, 'request_json', model)
    token = atomic_content.REPAIR_CACHE.set({})
    try:
        events = []
        assert atomic_content.repair_vocabulary([DRAFT], SRC, events.append) == []
        assert atomic_content.repair_vocabulary([DRAFT], SRC, events.append) == []
    finally:
        atomic_content.REPAIR_CACHE.reset(token)
    assert len(calls) == 2  # two attempts in the first analysis, none in the second
    assert [e['accepted'] for e in events if e['stage'] == 'lexical_repair_cache_hit'] == [False]


def test_identical_repeat_of_a_rejected_replacement_is_not_checked_again(monkeypatch):
    def model(schema, prompt, validator, **kwargs):
        return ClaimRepairs.model_validate({'claims': [{'claim_id': 0, 'text': 'Элементы матрицы получают новое значение.', 'source_ids': [27]}]})
    monkeypatch.setattr(llm, 'request_json', model)
    checks = []
    original = atomic_content.validate_assertion
    monkeypatch.setattr(atomic_content, 'validate_assertion', lambda text, proof: checks.append(text) or original(text, proof))
    events = []
    assert atomic_content.repair_vocabulary([DRAFT], SRC, events.append) == []
    assert [e['stage'] for e in events if e['stage'].startswith('lexical_repair_')] == ['lexical_repair_rejection', 'lexical_repair_identical_repeat']
    # Attempt 0: the replacement and its citation-union recheck; attempt 1: none.
    assert len(checks) == 2


# ---- (c) vocabulary rule on the six pass 9 cases: analysis, rule unchanged ----------
REPLACEMENT = 'Первый элемент первой строки матрицы делим на 3. Это будет 1.'
P9 = {27: 'Каждый элемент в матрице делим на 3.',
      28: 'Первый элемент в первой строке делим на 3. Это будет 1. Также второй элемент в первой строке',
      29: 'делим на 3. Это будет минус 2. И так далее. Для всех элементов матрицы мы получим вот такую',
      30: 'матрицу. Теперь давайте сложим две матрицы. Матрицы складываются по соответствующим элементам. И'}


@pytest.mark.parametrize('cited,missing', [
    ([28], ['матрицы']),           # what the six rejected replacements actually cited
    ([27, 28], []),                # "матрице" grounds "матрицы": the rule accepts the word form
    ([28, 29], []),
    ([27, 28, 29, 30], []),        # the draft's own citations (4 > the 3-ID union limit)
])
def test_six_pass9_rejections_are_a_citation_issue_not_a_word_form_issue(cited, missing):
    assert missing_vocabulary(REPLACEMENT, ' '.join(P9[i] for i in cited)) == missing

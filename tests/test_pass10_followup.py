"""Pass 10 follow-up: row x column -> entry (segments 58 + 59), "И так далее."
as an existing context-only transition, and the coverage report at a gate stop.
Segment texts are verbatim from the real lecture."""
import json

import pytest

from app.models.claims import ClaimBatch
from app.models.content import Review, StructureError
from app.models.schemas import Segment, Transcript
from app.services import atomic_content, llm, slide_critic
from app.services.slide_critic import (formal_matrix_error, formal_sentences, inspect_claims, position_mismatch,
                                       row_column_result_link, row_column_result_text, source_product_result,
                                       source_row_column_result)
from app.services.source_disposition import context_only, noneducational

S = {
    55: 'Это будет второй элемент первого столбца искомой матрицы.',
    56: 'Затем берем второй столбец во второй матрице, умножаем соответствующие два элемента и также умножаем следующие соответствующие два элемента.',
    57: 'И произведение снова складываем. Это будет второй элемент первой строки искомой матрицы.',
    58: 'Затем берем вторую строку в первой матрице и также ее элементы умножаем и складываем со вторым столбцом во второй матрице.',
    59: 'Это будет второй элемент второго столбца искомой матрицы.',
    60: 'И так далее.',
    61: 'И мы получим матрицу произведения двух исходных матриц.',
}
CLAIM = 'Элементы второй строки первой матрицы умножаем и складываем со вторым столбцом второй матрицы, это будет второй элемент второго столбца искомой матрицы.'


def usable(texts=None):
    texts = texts or S
    return {i: Segment(start=i * 4.0, end=i * 4.0 + 3, text=t) for i, t in texts.items()}


def test_segments_58_59_give_a_deterministic_claim_and_a_formal_proof():
    found = [c for c in atomic_content.source_math_candidates(usable(), usable(), lambda e: None) if c.source_ids == [58, 59]]
    assert [c.text for c in found] == [CLAIM] == [row_column_result_text(2, 2)]
    proof = row_column_result_link(CLAIM, ' '.join(S.values()))
    assert (proof['row'], proof['column']) == (2, 2)


@pytest.mark.parametrize('s58,s59', [
    (S[58], 'Это будет первый элемент второго столбца искомой матрицы.'),        # entry (1,2)
    (S[58], 'Это будет второй элемент второй строки искомой матрицы.'),          # also entry (2,2): accepted, asserted in the test body
    ('Затем берем второй столбец в первой матрице и также ее элементы умножаем и складываем со второй строкой во второй матрице.', S[59]),  # swapped
    ('Затем берем первую строку в первой матрице и также ее элементы умножаем и складываем со вторым столбцом во второй матрице.', S[59]),  # other row
    ('Затем берем вторую строку в первой матрице и также ее элементы умножаем и складываем с первым столбцом во второй матрице.', S[59]),   # other column
    (S[56], S[57]),                                                                              # implicit row: never forced
])
def test_mismatched_or_implicit_positions_get_no_claim_and_no_proof(s58, s59):
    if s59 == 'Это будет второй элемент второй строки искомой матрицы.':
        # "второй элемент второй строки" is entry (2,2) as well: allowed and proven.
        assert source_row_column_result([s58, s59])['row'] == 2
        return
    assert source_row_column_result([s58, s59]) is None
    assert row_column_result_link(CLAIM, s58 + ' ' + s59) is None


def test_wrong_position_candidate_stays_rejected(monkeypatch):
    wrong = 'Второй элемент второго столбца искомой матрицы — это элемент первой строки второго столбца.'
    assert formal_matrix_error(wrong)['rule'] == 'entry_position_mismatch'
    assert formal_matrix_error('Второй элемент второго столбца искомой матрицы — это (1, 2).')['rule'] == 'entry_position_mismatch'
    assert formal_matrix_error('Второй элемент второго столбца искомой матрицы — это элемент второй строки второго столбца.') is None
    monkeypatch.setattr(slide_critic, 'review_scientific', lambda *a, **k: pytest.fail('no model needed'))
    finding = inspect_claims([dict(item_id=0, claim=wrong, evidence=[S[58], S[59]])], 'fixture')['findings'][0]
    assert finding['verdict'] == 'incorrect' and finding['method'] == 'formal_matrix_error'


def test_segment_60_alone_is_context_only():
    # Real segment 60 between 59 (entry (2,2)) and 61 ("И мы получим матрицу произведения ...").
    assert S[60] == 'И так далее.'
    assert context_only(S[60]) and noneducational(S[60])
    assert not noneducational(S[59]) and not noneducational(S[61])


@pytest.mark.parametrize('text', ['И так далее.', 'И так далее', 'и так далее.', '  И  так   далее. '])
def test_bare_and_so_on_with_or_without_dot_is_context_only(text):
    assert context_only(text)


@pytest.mark.parametrize('text', [
    'И так далее умножаем все элементы матрицы', 'И так далее умножаем все элементы матрицы.',
    'И так далее до n-ой строки', 'И так далее до n-ой строки.',
    'Ну и так далее для всех элементов двух матриц.',   # real segment 37
])
def test_and_so_on_with_content_is_not_context_only(text):
    assert not context_only(text) and not noneducational(text)


def test_segment_60_is_context_only_and_does_not_extend_the_uncovered_run():
    assert context_only(S[60]) and noneducational(S[60])
    for text in ('Ну и так далее умножаем все элементы матрицы.', 'И так далее для всех элементов двух матриц', S[61]):
        assert not noneducational(text)
    texts = {i: f'Свойство номер {i} матрицы описывает её строки и столбцы подробно.' for i in range(0, 56)}
    texts.update(S)
    # Real start times of segments 55-61; earlier segments are spaced before them.
    real = {55: 281.7, 56: 285.6, 57: 297.1, 58: 304.3, 59: 313.0, 60: 317.7, 61: 320.5}
    start = lambda i: real.get(i, i * 5.0)
    t = Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=start(i), end=start(i + 1) if i + 1 in real else start(i) + 3.0, text=texts[i]) for i in range(62)])
    from types import SimpleNamespace
    covered = [i for i in range(62) if i not in range(56, 61)]
    claim = lambda i: SimpleNamespace(id=i, source_ids=[i], context_source_ids=[], duplicate_of=None, source_timestamps=[i * 4.0])
    content = SimpleNamespace(claims=[claim(i) for i in covered], source_limitations=[])
    gaps = atomic_content.coverage_gaps(content, t)
    assert 60 not in gaps and set(gaps) == {56, 57, 58, 59}


def test_coverage_report_at_a_gate_stop_is_the_final_state(monkeypatch, tmp_path):
    t = Transcript(language='ru', model='f', device='f', segments=[
        Segment(start=i * 4.0, end=i * 4.0 + 3.5, text='Матрица — это прямоугольная таблица чисел, записанных в строки и столбцы.') for i in range(30)])
    def model(schema, prompt, validator, **kwargs):
        if schema is not ClaimBatch:
            raise ValueError('only extraction is simulated')
        primary = [r['source_id'] for r in json.loads(prompt.rsplit('\n', 1)[-1]) if not r.get('context_only')]
        good = [i for i in primary if i < 15][:8]
        units = [dict(title='Матрица', kind='definition', source_ids=[i]) for i in (good or primary[:1])]
        claims = ([dict(unit_id=k, text='Матрица — это прямоугольная таблица чисел.', source_ids=[i]) for k, i in enumerate(good)] or
                  [dict(unit_id=0, text='Матрица содержит ровно 7 строк и 9 столбцов.', source_ids=[primary[0]])])  # unsupported numbers
        return ClaimBatch.model_validate(dict(units=units, claims=claims))
    monkeypatch.setattr(llm, 'request_json', model)
    monkeypatch.setattr(llm, 'review_claims', lambda *a, **k: Review(issues=[]))
    monkeypatch.setattr(slide_critic, 'inspect_claims', lambda items, model: dict(findings=[], reviewed_ids=[], scope='fixture'))
    token = llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        with pytest.raises(StructureError):
            atomic_content.extract_content(t)
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
    coverage = json.loads((tmp_path / 'source-coverage.json').read_text(encoding='utf-8'))
    decisions = json.loads((tmp_path / 'source-review-dispositions.json').read_text(encoding='utf-8'))
    assert coverage['phase'] == 'after_recovery_gate_stopped'
    # The two reports describe the same final state.
    assert coverage['gate_uncovered_source_ids'] == decisions['uncovered_source_ids'] != []
    assert set(decisions['uncovered_source_ids']) <= set(coverage['missing_source_ids'])
    assert coverage['blocking_units'] == decisions['blockers']


# ---- step 2: row x column -> entry proof (segments 58 + 59) ----------------
CITED = [S[58], S[59]]   # the claim's own cited, adjacent segments


def _critic(items, monkeypatch):
    """inspect_claims with the model replaced by a recorder (no model call)."""
    sent = []

    def recorder(pending, model):
        sent.extend(pending)
        return [dict(item_id=p['item_id'], verdict='unclear', reason='model decides') for p in pending]
    monkeypatch.setattr(slide_critic, 'review_scientific', recorder)
    return inspect_claims(items, 'fixture')['findings'], sent


def _formally_clear(findings):
    return any(f['verdict'] == 'clear' and f['method'].startswith('verified') for f in findings)


def test_adjacent_cited_58_59_are_formally_clear_without_the_model(monkeypatch):
    findings, sent = _critic([dict(item_id=0, claim=CLAIM, evidence=CITED)], monkeypatch)
    assert sent == [] and [(f['verdict'], f['method']) for f in findings] == [('clear', 'verified_formal_matrix_rules')]


WRONG_ROW_COLUMN = {
    'T1_entry_1_2_instead_of_2_2': 'Элементы второй строки первой матрицы умножаем и складываем со вторым столбцом второй матрицы, '
                                   'это будет первый элемент второго столбца искомой матрицы.',
    'T2_row_and_column_swapped': 'Элементы второго столбца первой матрицы умножаем и складываем со второй строкой второй матрицы, '
                                 'это будет второй элемент второго столбца искомой матрицы.',
    'T3_other_row_same_entry': 'Элементы первой строки первой матрицы умножаем и складываем со вторым столбцом второй матрицы, '
                               'это будет второй элемент второго столбца искомой матрицы.',
    'T4_single_product_no_second_addend': 'Второй элемент второй строки первой матрицы умножаем на второй элемент второго столбца '
                                          'второй матрицы, это будет второй элемент второго столбца искомой матрицы.',
    'T5_other_k': 'Первый элемент второй строки первой матрицы умножаем на второй элемент второго столбца второй матрицы.',
}


@pytest.mark.parametrize('claim', list(WRONG_ROW_COLUMN.values()), ids=list(WRONG_ROW_COLUMN))
def test_wrong_row_column_claims_get_no_formal_proof_and_go_to_the_model(claim, monkeypatch):
    assert row_column_result_link(claim, ' '.join(CITED)) is None
    assert formal_sentences(claim, ' '.join(CITED), CITED) is None
    findings, sent = _critic([dict(item_id=0, claim=claim, evidence=CITED)], monkeypatch)
    assert not _formally_clear(findings)
    assert [p['item_id'] for p in sent] == [0]   # the local critic model decides


def test_T6_selection_without_the_named_entry_is_no_proof(monkeypatch):
    assert row_column_result_link(CLAIM, S[58]) is None
    assert formal_sentences(CLAIM, S[58], [S[58]]) is None
    # 59 only as neighbouring read-only context, not cited: still no formal proof.
    findings, _ = _critic([dict(item_id=0, claim=CLAIM, evidence=[S[58]], context=[S[59]])], monkeypatch)
    assert not _formally_clear(findings)


@pytest.mark.parametrize('passage', [
    # T7: named (2,2) is real but not adjacent to the (2,2) selection.
    [S[58], 'Это будет первый элемент первого столбца искомой матрицы.', S[59]],
    # T7b: selection (2,2) and named (2,2) exist, but each is paired with another entry.
    [S[58], 'Это будет первый элемент второго столбца искомой матрицы.',
     'Затем берем первую строку в первой матрице и также ее элементы умножаем и складываем с первым столбцом во второй матрице.', S[59]],
], ids=['T7_named_entry_not_adjacent', 'T7b_selection_and_named_from_different_pairs'])
def test_T7_selection_and_named_entry_from_different_places_are_no_proof(passage):
    assert row_column_result_link(CLAIM, ' '.join(passage)) is None
    assert formal_sentences(CLAIM, ' '.join(passage), passage) is None


CORRECT_FORMULAS = {
    'entry_2_2_words': 'Второй элемент второго столбца искомой матрицы — это элемент второй строки первого столбца первой матрицы, '
                       'умноженный на элемент первой строки второго столбца второй матрицы, плюс элемент второй строки второго '
                       'столбца первой матрицы, умноженный на элемент второй строки второго столбца второй матрицы.',   # A21·B12 + A22·B22
    'entry_1_2_words': 'Второй элемент первой строки искомой матрицы — это элемент первой строки первого столбца первой матрицы, '
                       'умноженный на элемент первой строки второго столбца второй матрицы, плюс элемент первой строки второго '
                       'столбца первой матрицы, умноженный на элемент второй строки второго столбца второй матрицы.',   # A11·B12 + A12·B22
    'entry_2_2_tuples': 'Второй элемент второго столбца искомой матрицы — это (2, 1) элемент первой матрицы, умноженный на (1, 2) '
                        'элемент второй матрицы, плюс (2, 2) элемент первой матрицы, умноженный на (2, 2) элемент второй матрицы.',
    'entry_2_2_symbols': 'Второй элемент второго столбца искомой матрицы — это A21·B12 + A22·B22.',
}


@pytest.mark.parametrize('claim', list(CORRECT_FORMULAS.values()), ids=list(CORRECT_FORMULAS))
def test_factor_addresses_are_not_a_position_of_the_product_entry(claim):
    assert position_mismatch(claim) is None
    assert formal_matrix_error(claim) is None


@pytest.mark.parametrize('claim', [
    'Второй элемент второго столбца искомой матрицы — это (1, 2).',
    'Второй элемент второго столбца искомой матрицы это будет (1, 2).',
    'Второй элемент второго столбца искомой матрицы — это элемент первой строки второго столбца.',
    'Второй элемент второго столбца искомой матрицы является элементом первой строки второго столбца.',
    'Второй элемент второго столбца искомой матрицы — это элемент первой строки второго столбца искомой матрицы.',
])
def test_explicit_wrong_position_of_the_product_entry_stays_incorrect(claim):
    assert formal_matrix_error(claim)['rule'] == 'entry_position_mismatch'


# Real segments 46-54 (pass 9 data), verbatim; 55-61 are in S above.
EARLIER = {
    46: 'Теперь мы умножим две матрицы.',
    47: 'В первой матрице выберем первую строку, во второй матрице выберем первый столбец.',
    48: 'И умножим первый элемент в первой матрице на первый элемент во второй матрице.',
    49: 'Затем второй элемент в первой строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.',
    50: 'И эти два произведения сложим.',
    51: 'Это будет первый элемент в искомой матрице.',
    52: 'Дальше в первой матрице выбираем вторую строку и умножаем первый элемент во второй строке на первый элемент в первом столбце второй матрицы.',
    53: 'Дальше второй элемент во второй строке первой матрицы умножаем на второй элемент первого столбца второй матрицы.',
    54: 'И снова эти произведения складываем.',
}


def test_pair_path_and_five_segment_window_never_fire_on_the_same_input():
    texts = {**EARLIER, **S}
    pair_at, window_at = [], []
    for i in sorted(texts):
        pair = source_row_column_result([texts[j] for j in (i - 1, i)]) if i - 1 in texts else None
        span = range(i - 4, i + 1)
        window = source_product_result([texts[j] for j in span]) if all(j in texts for j in span) else None
        assert not (pair and window), i
        pair_at += [i] * bool(pair)
        window_at += [i] * bool(window)
    assert (pair_at, window_at) == ([59], [51])
    # Exhaustively: no named-entry sentence completes the window, and the
    # window's result sentence is never a named entry for the pair path.
    nom = {1: 'первый', 2: 'второй', 3: 'третий'}
    gen_m = {1: 'первого', 2: 'второго', 3: 'третьего'}
    gen_f = {1: 'первой', 2: 'второй', 3: 'третьей'}
    for i in (1, 2, 3):
        for j in (1, 2, 3):
            for named in (f'Это будет {nom[i]} элемент {gen_m[j]} столбца искомой матрицы.',
                          f'Это будет {nom[i]} элемент {gen_f[j]} строки искомой матрицы.'):
                assert source_product_result([EARLIER[k] for k in range(47, 51)] + [named]) is None
    assert source_row_column_result([S[58], EARLIER[51]]) is None
    # Both deterministic candidates still come out of the real passage.
    seg = {i: Segment(start=i * 4.0, end=i * 4.0 + 3, text=t) for i, t in texts.items()}
    found = {tuple(c.source_ids) for c in atomic_content.source_math_candidates(seg, seg, lambda e: None)}
    assert {(48, 49, 50, 51), (58, 59)} <= found


# ---- step 3: source-coverage.json always holds the FINAL state -------------
# Fixture of tests/test_atomic_content.py:144 (three segments; the main pass
# may skip segment 1, the bounded recovery then supplies it).
DIMENSIONS = 'Dimensions specify row and column counts.'


def _three_segments():
    return Transcript(language='en', model='fixture', device='fixture', segments=[
        Segment(start=0, end=10, text='Numbers fill a rectangular matrix. A matrix uses uppercase notation. ' * 3),
        Segment(start=10, end=20, text=(DIMENSIONS + ' ') * 4),
        Segment(start=20, end=30, text='Scalar multiplication multiplies every entry by a scalar. ' * 3)])


def _run_extraction(monkeypatch, tmp_path, *, main_covers_1, units):
    from app.models.claims import DuplicateClaims
    requested = []

    def request(schema, prompt, validator=lambda _: None, **kwargs):
        if schema == DuplicateClaims:
            return DuplicateClaims(groups=[])
        assert schema == ClaimBatch
        ids = kwargs['format_schema']['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']
        requested.append(ids)
        if ids == [1]:
            value = ClaimBatch(claims=[dict(text=DIMENSIONS, topic='Matrix structure', kind='property', source_ids=[1])])
        else:
            pairs = [('Numbers fill a rectangular matrix.', 0), ('A matrix uses uppercase notation.', 0),
                     ('Scalar multiplication multiplies every entry by a scalar.', 2)] + ([(DIMENSIONS, 1)] if main_covers_1 else [])
            value = ClaimBatch(units=units, claims=[dict(text=text, topic='Matrix structure', kind='property', source_ids=[i])
                                                    for text, i in pairs])
        validator(value)
        return value
    monkeypatch.setattr(llm, 'request_json', request)
    monkeypatch.setattr(llm, 'review_claims', lambda *a, **k: Review(issues=[]))
    monkeypatch.setattr(slide_critic, 'inspect_claims', lambda *a, **k: dict(findings=[], reviewed_ids=[]))
    t = _three_segments()
    token = llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        content = atomic_content.extract_content(t)
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
    read = lambda name: json.loads((tmp_path / name).read_text(encoding='utf-8'))
    return t, content, requested, read


def test_coverage_report_after_recovery_gate_passed(monkeypatch, tmp_path):
    # A learning unit on segment 1 that the main pass leaves without a claim.
    units = [dict(title='Matrix dimensions', kind='property', source_ids=[1])]
    t, content, requested, read = _run_extraction(monkeypatch, tmp_path, main_covers_1=False, units=units)
    assert requested == [[0, 1, 2], [1]]          # the bounded recovery ran
    coverage = read('source-coverage.json')
    assert coverage['phase'] == 'after_recovery_gate_passed'
    assert coverage['missing_source_ids'] == [] and coverage['blocking_units'] == []
    assert coverage['gate_uncovered_source_ids'] == []
    # Independent of the dispositions: recompute from the original transcript
    # and the returned claims.
    from app.services.lecture_coverage import analyze
    assert coverage['gate_uncovered_source_ids'] == atomic_content.coverage_gaps(content, t) == analyze(content, t)['uncovered_source_ids']
    assert {i for c in content.claims for i in c.source_ids} == set(range(len(t.segments)))
    # The pre-recovery state is kept in its own file.
    before = read('source-coverage-before-recovery.json')
    assert before['phase'] == 'before_recovery' and 1 in before['missing_source_ids']
    assert [u['status'] for u in before['units']] == ['missing']


def test_coverage_report_without_recovery_is_final(monkeypatch, tmp_path):
    units = [dict(title='Matrix dimensions', kind='property', source_ids=[1])]
    _, _, requested, read = _run_extraction(monkeypatch, tmp_path, main_covers_1=True, units=units)
    assert requested == [[0, 1, 2]]               # no recovery
    coverage = read('source-coverage.json')
    assert coverage['phase'] == 'final_no_recovery' and coverage['missing_source_ids'] == []
    assert coverage['blocking_units'] == [] and coverage['gate_uncovered_source_ids'] == []
    assert not (tmp_path / 'source-review-dispositions.json').exists()
    assert not (tmp_path / 'source-coverage-before-recovery.json').exists()


@pytest.mark.parametrize('units,phase', [
    ([dict(title='Matrix dimensions', kind='property', source_ids=[1])], 'final_no_recovery'),
    ([], 'no_learning_units'),
])
def test_stale_before_recovery_snapshot_is_renamed_not_deleted(monkeypatch, tmp_path, units, phase):
    old = {'phase': 'before_recovery', 'note': 'left by an earlier run'}
    (tmp_path / 'source-coverage-before-recovery.json').write_text(json.dumps(old), encoding='utf-8')
    _, _, requested, read = _run_extraction(monkeypatch, tmp_path, main_covers_1=True, units=units)
    assert requested == [[0, 1, 2]]               # no recovery in this run
    assert not (tmp_path / 'source-coverage-before-recovery.json').exists()
    stale = list(tmp_path.glob('source-coverage-before-recovery.stale-*.json'))
    assert len(stale) == 1 and json.loads(stale[0].read_text(encoding='utf-8')) == old
    assert read('source-coverage.json')['phase'] == phase


def test_coverage_report_no_learning_units(monkeypatch, tmp_path):
    _, _, requested, read = _run_extraction(monkeypatch, tmp_path, main_covers_1=True, units=[])
    assert requested == [[0, 1, 2]]
    coverage = read('source-coverage.json')
    assert coverage['phase'] == 'no_learning_units' and coverage['reason']
    assert coverage['outcome'] == 'final_no_recovery' and coverage['total_units'] == 0
    assert coverage['uncovered_source_ids'] == [] and coverage['gate_uncovered_source_ids'] == []

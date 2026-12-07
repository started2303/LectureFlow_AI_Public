"""Invalid critic verdicts reject the affected claim, never stop the job.

Design: docs/DESIGN_V163_CRITIC_INVALID_VERDICT.md (option B for non_academic
without a reason; a schema violation rejects the whole batch; cause 'critic'
with a critic_invalid_verdict audit mark).

Only the Ollama TRANSPORT is replaced (app.services.job_control.post): the real
llm.request_json, schema validation, validator and retries run. Fixtures, not
evidence of model behaviour; test 1b replays the RECORDED pass 11 responses."""
import json
from pathlib import Path

import httpx
import pytest

from app.models.claims import ClaimBatch, DuplicateClaims
from app.models.content import Review, StructureError
from app.models.schemas import Segment, Transcript
from app.services import atomic_content, job_control, llm
from app.services.slide_critic import inspect_claims, review_scientific

ROOT = Path(__file__).resolve().parents[1]
NO_REASON = 'non_academic (no reason given by the critic)'


class Response:
    is_error = False
    status_code = 200

    def __init__(self, content):
        self._body = {'message': {'role': 'assistant', 'content': content}, 'done': True, 'done_reason': 'stop',
                      'prompt_eval_count': 1, 'eval_count': 1}

    def json(self):
        return self._body


def transport(monkeypatch, responder):
    """responder(body, call_number) -> decisions dict | raw JSON string | exception."""
    calls = []

    def post(client, url, body, timeout):
        calls.append(body)
        out = responder(body, len(calls))
        if isinstance(out, BaseException):
            raise out
        return Response(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False))
    monkeypatch.setattr(job_control, 'post', post)
    return calls


def requested(body):
    """The item batch sent to the critic (one JSON line in the user message)."""
    line = next(l for l in body['messages'][1]['content'].splitlines() if l.startswith('[{'))
    return json.loads(line)


def d(item_id, verdict, reason=''):
    return dict(item_id=item_id, verdict=verdict, reason=reason)


def item(i, text='Умножение матриц не имеет свойства коммутативности.'):
    return dict(item_id=i, text=text, risk_reasons=['matrix_operation_condition'], source_context=[])


def same_every_attempt(decisions):
    return lambda body, n: {'decisions': decisions}


# ---- 1: non_academic without a reason (pass 11) -------------------------------
def test_non_academic_without_reason_rejects_only_that_claim(monkeypatch):
    calls = transport(monkeypatch, same_every_attempt([d(0, 'non_academic'), d(1, 'clear')]))
    findings = {f['item_id']: f for f in review_scientific([item(0), item(1)], 'qwen3:8b')}
    assert findings[0]['verdict'] == 'non_academic' and findings[0]['reason'] == NO_REASON
    assert findings[0]['reason_missing'] is True
    assert findings[1]['verdict'] == 'clear'
    assert len(calls) == 1   # option B: valid, no retry spent


def test_pass11_recorded_critic_responses_do_not_stop_extraction(monkeypatch):
    folder = ROOT / 'docs/reports/v163-pass11'
    first = json.loads(next(folder.glob('critic-attempt1-*.json')).read_text(encoding='utf-8'))
    second = json.loads(next(folder.glob('critic-validator-failure-*.json')).read_text(encoding='utf-8'))
    items = requested(dict(messages=first['messages']))
    assert [i['item_id'] for i in items] == [38, 41, 42, 48, 49]
    recorded = [first['response']['message']['content'], second['response']['message']['content']]
    transport(monkeypatch, lambda body, n: recorded[min(n, 2) - 1])
    findings = {f['item_id']: f for f in review_scientific(items, 'qwen3:8b')}
    assert findings[38]['verdict'] == 'non_academic' and findings[38]['reason'] == NO_REASON
    assert {i: findings[i]['verdict'] for i in (41, 42, 48, 49)} == {41: 'incorrect', 42: 'unclear', 48: 'clear', 49: 'incorrect'}


COVERED = [
    'Матрица — это прямоугольная таблица чисел, записанных в строки и столбцы.',
    'Квадратная матрица имеет одинаковое число строк и столбцов.',
    'Нулевая матрица состоит только из нулевых элементов.',
    'Диагональная матрица имеет нулевые элементы вне главной диагонали.',
    'Матрицы одинакового размера можно складывать поэлементно.',
    'Матрицу можно умножить на число, умножив на него каждый элемент.',
]
GAP_TEXT = 'Ранг матрицы показывает наибольшее число линейно независимых строк этой матрицы.'


def lecture():
    texts = COVERED + [GAP_TEXT] * 10
    return Transcript(language='ru', model='fixture', device='fixture',
                      segments=[Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=t) for i, t in enumerate(texts)])


@pytest.mark.parametrize('draft', [False, True])
def test_invalid_critic_verdict_does_not_stop_the_job(monkeypatch, tmp_path, draft):
    real = llm.request_json

    def request(schema, prompt, validator=lambda _: None, **kwargs):
        if schema.__name__ == 'CriticDecisions':
            return real(schema, prompt, validator, **kwargs)      # real path, fake transport
        if schema == DuplicateClaims:
            return DuplicateClaims(groups=[])
        ids = kwargs['format_schema']['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']
        claims = ([dict(text=COVERED[i], topic=f'Тема {i}', kind='definition', source_ids=[i]) for i in range(6)] if 0 in ids else
                  [dict(text='Матрица содержит ровно 7 строк и 9 столбцов.', topic='Ранг', kind='definition', source_ids=[ids[0]])])
        value = ClaimBatch(claims=claims)
        validator(value)
        return value
    monkeypatch.setattr(llm, 'request_json', request)
    monkeypatch.setattr(llm, 'review_claims', lambda *a, **k: Review(issues=[]))

    def critic(body, n):
        batch = requested(body)
        out = [d(i['item_id'], 'clear') for i in batch]
        out[0] = d(batch[0]['item_id'], 'non_academic')                     # pass 11 situation
        if len(batch) > 1:
            out[1] = d(batch[1]['item_id'], 'incorrect', 'bad')          # invalid: reason too short
        return {'decisions': out}
    calls = transport(monkeypatch, critic)
    events = []
    token = llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        if draft:
            content = atomic_content.extract_content(lecture(), audit=events.append, draft_on_gate_block=True)
        else:
            with pytest.raises(StructureError):          # the coverage gate, not the critic, decides
                atomic_content.extract_content(lecture(), audit=events.append)
            content = None
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
    assert calls, 'the critic must actually be called'
    critic_report = json.loads((tmp_path / 'scientific-critic.json').read_text(encoding='utf-8'))
    invalid = [f for f in critic_report['findings'] if f.get('invalid')]
    assert invalid and all(f['verdict'] != 'clear' and f['method'] == 'critic_invalid_verdict' for f in invalid)
    assert any(e.get('stage') == 'critic_invalid_verdict' for e in events)
    if content is not None:
        rejected = [r for r in content.candidate_rejections if r.reason.startswith('critic_invalid_verdict')]
        assert rejected and all(r.cause == 'critic' for r in rejected)
        assert any(r.reason == NO_REASON for r in content.candidate_rejections)
        assert content.draft_gaps


# ---- 2, 3: regressions -----------------------------------------------------
def test_clear_without_reason_is_unchanged(monkeypatch):
    calls = transport(monkeypatch, same_every_attempt([d(0, 'clear'), d(1, 'clear')]))
    findings = review_scientific([item(0), item(1)], 'qwen3:8b')
    assert [(f['verdict'], f['reason']) for f in findings] == [('clear', ''), ('clear', '')] and len(calls) == 1


def test_valid_non_academic_with_reason_is_unchanged(monkeypatch):
    reason = 'only a list of numbers without any mathematical structure'
    calls = transport(monkeypatch, same_every_attempt([d(0, 'non_academic', reason)]))
    findings = review_scientific([item(0)], 'qwen3:8b')
    assert (findings[0]['verdict'], findings[0]['reason']) == ('non_academic', reason) and len(calls) == 1


# ---- 4: invalid responses --------------------------------------------------
def test_unknown_verdict_rejects_the_batch_without_stopping(monkeypatch):
    def responder(body, n):
        batch = requested(body)
        verdict = 'maybe' if batch[0]['item_id'] == 0 else 'clear'     # first batch violates the schema
        return {'decisions': [d(i['item_id'], verdict) for i in batch]}
    transport(monkeypatch, responder)
    findings = {f['item_id']: f for f in review_scientific([item(i) for i in range(7)], 'qwen3:8b')}
    assert all(findings[i]['verdict'] != 'clear' and findings[i]['invalid']['kind'] == 'invalid_response' for i in range(6))
    assert all(findings[i]['reason'].startswith('critic_invalid_verdict: invalid response') for i in range(6))
    assert findings[6]['verdict'] == 'clear' and not findings[6].get('invalid')     # the next batch is unaffected


def test_missing_item_rejects_only_the_missing_item(monkeypatch):
    transport(monkeypatch, same_every_attempt([d(0, 'incorrect', 'states that the product is commutative')]))
    findings = {f['item_id']: f for f in review_scientific([item(0), item(1)], 'qwen3:8b')}
    assert findings[0]['verdict'] == 'incorrect' and not findings[0].get('invalid')
    assert findings[1]['verdict'] != 'clear' and findings[1]['invalid']['kind'] == 'missing_verdict'
    assert findings[1]['reason'].startswith('critic_invalid_verdict')


def test_short_incorrect_reason_rejects_that_claim(monkeypatch):
    transport(monkeypatch, same_every_attempt([d(0, 'incorrect', 'bad'), d(1, 'clear')]))
    findings = {f['item_id']: f for f in review_scientific([item(0), item(1)], 'qwen3:8b')}
    assert findings[0]['verdict'] != 'clear' and findings[0]['invalid']['kind'] == 'invalid_verdict'
    assert findings[0]['reason'].startswith('critic_invalid_verdict') and findings[0]['invalid']['verdict'] == 'incorrect'
    assert findings[1]['verdict'] == 'clear'


def test_first_attempt_invalid_second_valid_uses_second(monkeypatch):
    answers = [[d(0, 'incorrect', '')], [d(0, 'incorrect', 'states that the product is commutative')]]
    calls = transport(monkeypatch, lambda body, n: {'decisions': answers[n - 1]})
    findings = review_scientific([item(0)], 'qwen3:8b')
    assert (findings[0]['verdict'], findings[0]['reason']) == ('incorrect', 'states that the product is commutative')
    assert len(calls) == 2 and not findings[0].get('invalid')


# ---- 5: an invalid verdict is never accepted ------------------------------
@pytest.mark.parametrize('responder,affected', [
    (lambda body, n: {'decisions': [d(i['item_id'], 'incorrect', 'bad') for i in requested(body)]}, 'all'),
    (lambda body, n: {'decisions': [d(i['item_id'], 'maybe') for i in requested(body)]}, 'all'),
    (lambda body, n: {'decisions': [d(requested(body)[0]['item_id'], 'clear')]}, 'rest'),
], ids=['short_reason', 'unknown_verdict', 'missing_items'])
def test_invalid_verdict_is_never_accepted(monkeypatch, responder, affected):
    transport(monkeypatch, responder)
    texts = ['Умножение матриц не имеет свойства коммутативности.', 'Если мы поменяем местами эти матрицы, то умножить их не получится.']
    candidates = [dict(item_id=i, claim=t, evidence=[t]) for i, t in enumerate(texts)]
    findings = {f['item_id']: f for f in inspect_claims(candidates, 'qwen3:8b')['findings']}
    hit = [0, 1] if affected == 'all' else [1]
    assert all(findings[i]['verdict'] != 'clear' for i in hit)
    assert all(findings[i]['method'] in {'critic_invalid_verdict', 'critic_invalid_response'} and findings[i]['invalid'] for i in hit)


# ---- 6: transport errors are never masked --------------------------------
def test_transport_errors_still_raise(monkeypatch):
    transport(monkeypatch, lambda body, n: httpx.ConnectTimeout('no connection'))
    with pytest.raises(llm.LocalInferenceError):
        review_scientific([item(0)], 'qwen3:8b')

"""Offline evidence checks for the isolated pass-11 repair proposal.

These tests never invoke a model or mutate the saved job.
"""

import json
import re
from pathlib import Path

import pytest

from app.services import academic_notes, notes_coverage as coverage
from app.services.academic_notes import digest
from app.services.content import evidence_guard


ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / 'data/quality/v163-pass11-resume-section6-20261117/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
REVISION = ROOT / 'data/quality/v163-offline-quality-repair-20261118'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def test_section6_proposal_has_literal_evidence_and_no_invented_matrix_entries():
    proposal = read(REVISION / 'section6-proposal.json')
    transcript = read(JOB / 'original-transcript.json')['segments']
    assert proposal['status'] == 'needs_review'
    assert proposal['verified'] is proposal['application_allowed'] is False
    assert len(proposal['proposed_paragraphs']) == 3
    assert [p['source_ids'] for p in proposal['proposed_paragraphs']] == [
        [52, 53, 54, 55], [47, 56, 57], [58, 59]]
    for paragraph in proposal['proposed_paragraphs']:
        ids = paragraph['source_ids']
        assert paragraph['status'] == 'needs_review'
        assert paragraph['source_binding_required'] and paragraph['scientific_critic_required']
        assert paragraph['source_quotes'] == [transcript[i]['text'] for i in ids]
        assert paragraph['source_timestamps'] == [transcript[i]['start'] for i in ids]
        evidence_guard(paragraph['text'], ' '.join(transcript[i]['text'] for i in ids))
        assert not re.search(r'(?<!\w)-?\d', paragraph['text'])
    assert 'первую строку первой матрицы' in proposal['proposed_paragraphs'][1]['text']
    assert 'второй столбец второй матрицы' in proposal['proposed_paragraphs'][1]['text']
    section = academic_notes.NotesSection(title=proposal['title'], paragraphs=[
        dict(text=p['text'], source_ids=p['source_ids'])
        for p in proposal['proposed_paragraphs']])
    evidence = {i: transcript[i]['text'] for p in proposal['proposed_paragraphs']
                for i in p['source_ids']}
    academic_notes.validate_section(section, evidence, 'ru')
    assert len(proposal['previous_scientific_review']['findings']) == 3
    assert all(f['verdict'] == 'incorrect' for f in proposal['previous_scientific_review']['findings'])


def test_coverage_failure_stays_visible_and_cached_files_remain_addressable():
    diagnosis = read(REVISION / 'coverage-diagnosis.json')
    impact = read(REVISION / 'cache-impact.json')
    assert diagnosis['source_ids_accounted'] == list(range(104))
    assert len(diagnosis['unresolved']) == 18
    assert [f['source_ids'] for f in diagnosis['failed_batches']] == [
        list(range(31, 43)), list(range(94, 104))]
    assert impact['current_keys_changed'] == []
    assert impact['coverage_checkpoint_count'] == len(impact['coverage_checkpoint_keys']) == 152
    for key in impact['coverage_checkpoint_keys']:
        saved = read(JOB / 'notes-coverage-checkpoints' / f'{key}.json')
        assert saved['sha256'] == digest(saved['payload'])
    proposals = (REVISION / 'NOTES_ACCURACY_PROPOSALS.md').read_text(encoding='utf-8')
    for gap in diagnosis['unresolved']:
        assert all(re.search(rf'(?<!\d){source_id}(?!\d)', proposals)
                   for source_id in gap['source_ids'])


def test_approval_and_slide_proposals_cannot_grant_verified():
    approval = read(ROOT / 'data/quality/v163-content-review-20261110-v2/review-decisions.json')
    checklist = read(ROOT / 'data/quality/v163-content-approval-20261110-v3/approval-checklist.json')
    assert {d['decision_id'] for d in approval['decisions']} == {
        'C24', 'C42', 'C27', 'C28', 'C57', 'C58'}
    assert all(d['choice'] == 'needs_review' and d['evidence_confirmed'] is False
               for d in approval['decisions'])
    assert all(item['approval'] == 'pending' and item['apply_to_content'] is False
               for item in checklist['checklist'])
    slides = (REVISION / 'SLIDE_PROPOSALS.md').read_text(encoding='utf-8')
    assert slides.count('**Слайд ') == 15
    assert '«одномерными»' in slides and 'одной строки или одного столбца' in slides


@pytest.mark.parametrize('first,retry,source_start', [
    (162, 163, 31), (176, 177, 94)])
def test_saved_defective_unit_must_not_discard_valid_comparisons(
        first, retry, source_start, monkeypatch, tmp_path):
    """Known defect reproduced from the exact two persisted response payloads."""
    requests = [json.loads(line) for line in (JOB / 'notes-coverage-requests.jsonl').read_text(
        encoding='utf-8').splitlines() if line.strip()]
    values = [coverage.SourceComparisons.model_validate(read(
        JOB / 'notes-coverage-checkpoints' / (requests[i]['key'] + '.json'))['payload'])
        for i in (first, retry)]
    calls = []

    def saved_request(schema, prompt, data, validator, *args, **kwargs):
        value = values[len(calls)]
        calls.append(schema.__name__)
        validator(value)
        return value

    monkeypatch.setattr(coverage, '_request', saved_request)
    report = read(JOB / 'notes-coverage-report.json')
    row = next(p for p in report['passages'] if p['source_ids'][0] == source_start)
    transcript = read(JOB / 'original-transcript.json')['segments']
    source = {i: transcript[i]['text'] for i in row['source_ids']}
    result = coverage.compare_passage(source, row['notes'], tmp_path, {})
    assert calls == ['SourceComparisons', 'SourceComparisons']
    coverage.validate_comparison(result, source, row['notes'])
    assert result.verdict == 'incomplete'
    statuses=[{item.source_ids[0] for item in findings}
              for findings in (result.covered,result.missing,result.unresolved)]
    statuses.append(set(result.noneducational_source_ids))
    assert set().union(*statuses)==set(source)
    assert sum(map(len,statuses))==len(source)
    expected={42} if source_start==31 else {102,103}
    assert expected <= statuses[2]
    assert all(g.diagnostic_origin=='bounded_retry_failure' for g in result.unresolved
               if g.source_ids[0] in expected)


def test_ordinary_unquoted_coverage_gap_is_still_rejected():
    source = {0: 'A matrix has rows and columns.'}
    nearby = [{'note_id': 0, 'source_ids': [0], 'text': 'Rows are indexed.'}]
    value = coverage.PassageCoverage(
        audit_reasoning='A proposed omission has no exact notes witness.',
        covered=[], noneducational_source_ids=[],
        missing=[coverage.Gap(source_ids=[0], source_quote=source[0],
                              closest_note_quote='', explanation='The matrix definition is absent.')],
        unresolved=[], invalid=[], verdict='incomplete')
    with pytest.raises(ValueError, match='exact closest notes quote'):
        coverage.validate_comparison(value, source, nearby)


def test_only_bounded_retry_diagnostic_may_lack_quote():
    source = {0: 'A matrix has rows and columns.'}
    nearby = [{'note_id': 0, 'source_ids': [0], 'text': 'Rows are indexed.'}]
    base = dict(source_ids=[0], source_quote=source[0], closest_note_quote='',
                explanation='Invalid model comparison for this unit: repeated invalid decision',
                diagnostic_origin='bounded_retry_failure')
    def check(*, missing=None, unresolved=None):
        return coverage.validate_comparison(coverage.PassageCoverage(
            audit_reasoning='A source unit comparison failed after bounded retry.',
            covered=[], noneducational_source_ids=[], missing=missing or [],
            unresolved=unresolved or [], invalid=[], verdict='incomplete'), source, nearby)
    check(unresolved=[coverage.Gap(**base)])
    with pytest.raises(ValueError, match='internal bounded retry'):
        check(missing=[coverage.Gap(**base)])
    with pytest.raises(ValueError, match='exact closest notes quote'):
        check(unresolved=[coverage.Gap(**{**base, 'diagnostic_origin': None})])
    with pytest.raises(ValueError, match='internal bounded retry'):
        check(unresolved=[coverage.Gap(**{**base, 'explanation': 'A model proposed an uncertain result.'})])


@pytest.mark.parametrize('damage', ['none', 'checksum', 'schema', 'negative'])
def test_legacy_cache_uses_only_exact_valid_positive_response(damage, monkeypatch, tmp_path):
    from app.services import llm
    policy=coverage._policy('fixture')
    old_policy=json.loads(json.dumps(policy))
    old_policy['code']['notes_coverage.py']=coverage.LEGACY_COVERAGE_CODE_SHA256
    schema=coverage.SpanReplacement
    fingerprint=dict(schema=schema.model_json_schema(),format_schema=None,prompt='Prompt',
                     data={'notes':'unchanged'},policy=old_policy,
                     model=coverage.settings.verification_model,system=None)
    old_key=coverage._digest(fingerprint)
    cache=tmp_path/'notes-coverage-checkpoints';cache.mkdir()
    path=cache/(old_key+'.json')
    payload={'replacement':'A verified replacement.'}
    saved={'payload':payload,'sha256':coverage._digest(payload)}
    if damage=='checksum':saved['sha256']='0'*64
    if damage=='schema':
        saved['payload']={'wrong':'value'};saved['sha256']=coverage._digest(saved['payload'])
    if damage=='negative':saved.update(error='Earlier rejection',failed_at=0)
    path.write_text(json.dumps(saved),encoding='utf8')
    before=path.read_bytes();calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(prompt)
        value=schema(replacement='A fresh replacement.');validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    def run(data,chosen_policy=policy):
        return coverage._request(schema,'Prompt',data,lambda value:None,tmp_path,chosen_policy)
    result=run({'notes':'unchanged'})
    assert result.replacement==('A verified replacement.' if damage=='none' else 'A fresh replacement.')
    assert len(calls)==(0 if damage=='none' else 1)
    assert path.read_bytes()==before
    if damage=='none':
        event=json.loads((tmp_path/'notes-coverage-requests.jsonl').read_text(encoding='utf8').splitlines()[0])
        assert event['outcome']=='validated_legacy_cache_hit' and event['legacy_key']==old_key
    assert run({'notes':'changed'}).replacement=='A fresh replacement.'
    changed=json.loads(json.dumps(policy));changed['models'][coverage.settings.verification_model]='new-digest'
    assert run({'notes':'unchanged'},changed).replacement=='A fresh replacement.'
    assert len(calls)==(2 if damage=='none' else 3)

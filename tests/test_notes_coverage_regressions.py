"""Coverage contracts with fixture decisions, never evidence of real inference."""
import json
from itertools import product

import httpx
import pytest

from app.config import settings
from app.models.content import Review
from app.services import academic_notes, llm, notes_coverage as coverage
from test_notes_automation import transcript, notes_for


def test_generic_operation_sentence_cannot_cover_a_missing_numeric_example():
    def report(witness):
        return coverage.PassageCoverage(audit_reasoning='Fixture links selected by the comparison model.',
            covered=[coverage.Covered(kind='numerical_example',source_ids=[34],
                source_quote='3 плюс минус 4 это минус 1.',notes_quote=witness)],
            noneducational_source_ids=[],missing=[],unresolved=[],invalid=[],verdict='substantive')
    bad=coverage.retain_covered_material(report('Матрицы складываются по соответствующим элементам; здесь три строки и два столбца.'))
    assert bad.verdict=='incomplete' and not bad.covered
    assert bad.unresolved[0].source_ids==[34]
    good=coverage.retain_covered_material(report('3 плюс минус 4 это минус 1.'))
    assert good.verdict=='substantive' and len(good.covered)==1 and not good.unresolved


def test_property_list_numbering_is_distinct_from_mathematical_indices():
    value=coverage.PassageCoverage(audit_reasoning='An editorial list label is not a matrix index.',
        covered=[coverage.Covered(kind='explanation',source_ids=[81],
            source_quote='Первое свойство это коммутативность относительно сложения.',
            notes_quote='Сложение матриц коммутативно.')],
        noneducational_source_ids=[],missing=[],unresolved=[],invalid=[],verdict='substantive')
    assert coverage.retain_covered_material(value).verdict=='substantive'


def test_repair_rebinds_split_source_before_final_numeric_and_science_checks(monkeypatch):
    from app.models.schemas import Transcript,Segment
    t=Transcript(language='ru',model='fixture',device='fixture',segments=[
        Segment(start=0,end=2,text='Теперь выбираем вторую строку и записываем её'),
        Segment(start=2,end=4,text='как второй столбец.')])
    draft=dict(title='Транспонирование',text='Вторую строку записываем как второй столбец.',
        source_ids=[0],source_context_ids=[0,1],previous=None)
    def request(schema,prompt,validator,**kwargs):
        assert schema is academic_notes.NotesGrounding
        value=schema(decisions={'0':dict(verdict='supported',source_ids=[0,1],reason='')})
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    assert coverage.bind_repair_sources([draft],t)=={}
    assert draft['source_ids']==[0,1]
    t.segments[1].text='как первый столбец.'
    assert 0 in coverage.bind_repair_sources([draft],t)


def decisions(schema, data, verdict='covered'):
    return schema(decisions={key: dict(kinds=['definition', 'explanation'],
        verdict=verdict, note_span_ids=list(range(min(8, len(data['notes_sentences'])))),
        comparison='The finite alphabet definition is explained in these sentences.')
        for key in data['source_units']}, invalid=[])


def test_compare_preserves_all_96_correspondences_and_sentence_locations(monkeypatch, tmp_path):
    source={i: f'{word} is a finite alphabet of distinct symbols.' for i, word in enumerate(
        'Alpha Beta Gamma Delta Epsilon Zeta Eta Theta Iota Kappa Lambda Mu'.split())}
    # Equal prose at two locations remains two independently selected spans.
    nearby=[dict(note_id=i, source_ids=list(source), text='A finite alphabet contains distinct symbols.') for i in range(8)]
    calls=[]
    def request(schema, prompt, validator, **kwargs):
        data=json.loads(prompt.rsplit('\n', 1)[-1]); calls.append(data)
        result=decisions(schema, data); validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    policy=coverage._policy('fixture')
    result=coverage.compare_passage(source, nearby, tmp_path, policy)
    coverage.validate_comparison(result, source, nearby)
    assert len(result.covered)==96
    expected=set(product((f'{i}:0' for i in source), range(8)))
    assert {(c.source_unit_id, c.note_span_id) for c in result.covered}==expected
    for item in result.covered:
        assert item.source_quote==source[item.source_ids[0]]
        assert item.notes_quote==nearby[item.note_id]['text']
        assert item.kinds==['definition', 'explanation']
    assert result.verdict=='substantive'
    assert result.missing==result.unresolved==result.invalid==[]
    t=transcript(list(source.values())); notes, c, _=notes_for(t)
    monkeypatch.setattr(coverage, '_nearby', lambda *a: nearby)
    report=coverage.audit(notes, t, academic_notes.source_sections(c, t), tmp_path, model_identity='fixture')
    assert report['status']=='passed' and report['review_reasons']==[]
    assert sum(len(p['covered']) for p in report['passages'])==96 and len(calls)==3
    coverage.audit(notes, t, academic_notes.source_sections(c, t), tmp_path, model_identity='fixture')
    assert len(calls)==3  # Every bounded passage resumes from its validated checkpoint.


def test_long_sentence_is_preserved_as_evidence_and_invalid_span(monkeypatch, tmp_path):
    source={0: 'The alphabet is a finite collection of distinct symbols.'}
    body='A finite alphabet contains '+('distinct symbols and explanations '*20)+'for encoding.'
    nearby=[dict(note_id=0, source_ids=[0], text=body)]
    def request(schema, prompt, validator, **kwargs):
        result=decisions(schema, json.loads(prompt.rsplit('\n', 1)[-1]))
        result.invalid=[coverage.InvalidSpan(note_span_id=0, reason='An unsupported additional explanation is present.')]
        validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    result=coverage.compare_passage(source, nearby, tmp_path, coverage._policy('fixture'))
    assert result.covered[0].notes_quote==body
    assert result.invalid[0].text_span==body and result.verdict=='incomplete'
    coverage.validate_comparison(result, source, nearby)


def test_confirmed_covered_gap_does_not_erase_unresolved_or_invalid(monkeypatch, tmp_path):
    t=transcript(['A finite alphabet has distinct symbols.', 'The recorded condition remains ambiguous.'])
    notes, c, _=notes_for(t); quote=notes['sections'][0]['text'][0]
    def compare(*args):
        return coverage.PassageCoverage(audit_reasoning='A definition and an ambiguous condition.', covered=[],
            noneducational_source_ids=[], missing=[dict(source_ids=[0], source_quote=t.segments[0].text,
                closest_note_quote=quote, explanation='The alphabet definition may be missing.')],
            unresolved=[dict(source_ids=[1], source_quote=t.segments[1].text, closest_note_quote=quote,
                explanation='The condition cannot be determined from the source.')], invalid=[], verdict='incomplete')
    def request(schema, prompt, validator, **kwargs):
        result=schema(decisions=[dict(gap_id=0, verdict='covered', source_quote=t.segments[0].text,
            notes_quote=quote, comparison='The notes already explain the definition.')])
        validator(result); return result
    monkeypatch.setattr(coverage, 'compare_passage', compare)
    monkeypatch.setattr(llm, 'request_json', request)
    report=coverage.audit(notes, t, academic_notes.source_sections(c,t), tmp_path, model_identity='fixture')
    assert report['status']=='needs_review' and report['missing']==[]
    assert report['passages'][0]['verdict']=='incomplete'
    assert report['unresolved'][0]['source_ids']==[1]
    assert report['review_reasons'][0]['kind']=='unresolved'
    value=compare(); value.unresolved=[]
    value.invalid=[coverage.InvalidParagraph(note_id=0, text_span=quote, reason='An unsupported condition was added.')]
    confirmed, _=coverage._confirm_missing(value, {0:t.segments[0].text},
        [dict(note_id=0,text=quote,source_ids=[0])], tmp_path, coverage._policy('fixture'))
    assert confirmed.verdict=='incomplete' and confirmed.invalid


def test_large_missing_report_is_confirmed_in_bounded_batches(monkeypatch, tmp_path):
    source={i: f'The alphabet named {word} has distinct symbols.' for i, word in enumerate(
        'Alpha Beta Gamma Delta Epsilon Zeta Eta Theta Iota Kappa Lambda Mu Nu Xi Omicron Pi Rho Sigma Tau Upsilon'.split())}
    calls=[]
    def request(schema, prompt, validator, **kwargs):
        data=json.loads(prompt.rsplit('\n', 1)[-1]); calls.append(schema.__name__)
        if schema is coverage.SourceComparisons:
            result=decisions(schema, data, 'missing')
        else:
            assert len(data['proposed_gaps'])<=16
            result=schema(decisions=[dict(gap_id=i, verdict='missing', source_quote=g['source_quote'], notes_quote='',
                comparison='The notes body is empty and contains no definition.') for i,g in enumerate(data['proposed_gaps'])])
        validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    policy=coverage._policy('fixture')
    value=coverage.compare_passage(source, [], tmp_path, policy)
    coverage.validate_comparison(value, source, [])
    value, uncertain=coverage._confirm_missing(value, source, [], tmp_path, policy)
    assert len(value.missing)==20 and not uncertain and value.verdict=='incomplete'
    assert {g.source_ids[0] for g in value.missing}==set(source)
    assert calls==['SourceComparisons', 'GapComparisons', 'GapComparisons']


@pytest.mark.parametrize('error', [llm.LocalInferenceError('model_timeout', 'Local model timed out'),
    httpx.ConnectError('Local service unavailable'), ValueError('Invalid model comparison')])
def test_failed_audit_saves_actionable_reason_and_preserves_prose(error, monkeypatch, tmp_path):
    t=transcript(['A finite alphabet contains distinct symbols.']); notes,c,e=notes_for(t)
    def request(*a, **k): raise error
    monkeypatch.setattr(llm, 'request_json', request)
    result=coverage.complete(notes,c,t,e,tmp_path,model_identity='fixture')
    assert result['sections']==notes['sections'] and result['notes_quality']=='needs_review'
    report=json.loads((tmp_path/'notes-coverage-report.json').read_text())
    reason=report['review_reasons'][0]
    assert reason['source_ids']==[0] and reason['reason']==str(error)
    expected='validation_failure' if isinstance(error, ValueError) else 'technical_failure'
    assert reason['kind']==expected
    assert report['inspected_source_ids']==[] and report['failed_source_ids']==[0]
    assert report['completion']['repair_attempts']==0
    academic_notes.validate_saved(result,c,t,e)


def test_model_policy_failure_becomes_technical_report(monkeypatch, tmp_path):
    t=transcript(['A finite alphabet contains distinct symbols.']); notes,c,_=notes_for(t)
    def get(*a, **k): raise httpx.ConnectError('Ollama not running')
    monkeypatch.setattr(httpx.Client, 'get', get)
    result=coverage.audit(notes,t,academic_notes.source_sections(c,t),tmp_path)
    assert result['status']=='needs_review'
    assert result['technical_failures'][0]['source_ids']==[0]


def test_failed_gap_confirmation_keeps_other_validated_correspondences(monkeypatch,tmp_path):
    t=transcript(['A finite alphabet contains distinct symbols.',
                  'A fixed length code assigns equally sized codewords.'])
    notes,c,_=notes_for(t);quote=t.segments[0].text
    def compare(*a):
        return coverage.PassageCoverage(audit_reasoning='The definition is present; the coding rule may be absent.',
            covered=[dict(kind='definition',source_ids=[0],source_quote=quote,notes_quote=quote)],
            missing=[dict(source_ids=[1],source_quote=t.segments[1].text,closest_note_quote=quote,
                explanation='The fixed length coding rule may be absent.')],
            unresolved=[],invalid=[],noneducational_source_ids=[],verdict='incomplete')
    def confirm(*a):raise llm.LocalInferenceError('model_timeout','Gap confirmation timed out')
    monkeypatch.setattr(coverage,'compare_passage',compare)
    monkeypatch.setattr(coverage,'_confirm_missing',confirm)
    report=coverage.audit(notes,t,academic_notes.source_sections(c,t),tmp_path,model_identity='fixture')
    assert report['status']=='needs_review' and report['missing']==[]
    assert report['passages'][0]['covered'][0]['source_ids']==[0]
    assert report['unconfirmed'][0]['source_ids']==[1]
    assert report['technical_failures'][0]['reason']=='Gap confirmation timed out'


def test_incomplete_verdict_requires_specific_finding():
    value=coverage.PassageCoverage(audit_reasoning='A source comparison without a specific failure.', covered=[],
        noneducational_source_ids=[0],missing=[],unresolved=[],invalid=[],verdict='incomplete')
    with pytest.raises(ValueError, match='concrete'):
        coverage.validate_comparison(value,{0:'A source explanation.'},[])


def test_cache_recovers_corruption_and_revalidates_saved_payload(monkeypatch, tmp_path):
    calls=[]
    def request(schema, prompt, validator, **kwargs):
        calls.append(1); value=schema(replacement='A checked replacement.');validator(value);return value
    monkeypatch.setattr(llm, 'request_json', request)
    def run():return coverage._request(coverage.SpanReplacement,'Prompt',{},lambda v:None,tmp_path,{'fixture':True})
    run(); address=next((tmp_path/'notes-coverage-checkpoints').glob('*.json'))
    address.write_text('{partial',encoding='utf8');run()
    saved=json.loads(address.read_text());saved['payload']['replacement']='tampered';address.write_text(json.dumps(saved));run()
    saved=json.loads(address.read_text());saved['payload']={'wrong':'schema'};saved['sha256']=coverage._digest(saved['payload'])
    address.write_text(json.dumps(saved));run();run()
    assert len(calls)==4


def test_negative_cache_expires_and_old_errors_are_not_permanent(monkeypatch,tmp_path):
    calls=[]; now=[100.]
    monkeypatch.setattr(coverage.time,'time',lambda:now[0])
    def request(*a, **k):calls.append(1);raise ValueError('Malformed comparison')
    monkeypatch.setattr(llm,'request_json',request)
    def run():
        with pytest.raises(ValueError):
            coverage._request(coverage.SpanReplacement,'Prompt',{},lambda v:None,tmp_path,{'fixture':True})
    run();run();assert len(calls)==1
    now[0]+=61;run();assert len(calls)==2
    address=next((tmp_path/'notes-coverage-checkpoints').glob('*.json'))
    saved=json.loads(address.read_text());saved.pop('failed_at');address.write_text(json.dumps(saved))
    run();assert len(calls)==3


def test_one_session_does_not_repeat_identical_failure_after_disk_ttl(monkeypatch,tmp_path):
    now=[100.];calls=[]
    monkeypatch.setattr(coverage.time,'time',lambda:now[0])
    def request(*a,**k):calls.append(1);raise ValueError('Malformed comparison')
    monkeypatch.setattr(llm,'request_json',request)
    def run():
        with pytest.raises(ValueError):
            coverage._request(coverage.SpanReplacement,'Prompt',{},lambda v:None,tmp_path,{'fixture':True})
    token=llm.MODEL_SESSION.set({})
    try:
        run();now[0]+=120;run();assert len(calls)==1
    finally:llm.MODEL_SESSION.reset(token)
    run();assert len(calls)==2


def test_cache_identity_includes_format_schema_and_writer_digest(monkeypatch,tmp_path):
    calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(1);return schema(replacement='A checked replacement.')
    monkeypatch.setattr(llm,'request_json',request)
    policy=coverage._policy({settings.verification_model:'verifier', 'writer':'writer-a'})
    for grammar,writer in [('a','writer-a'),('a','writer-a'),('b','writer-a'),('b','writer-b')]:
        policy['models']['writer']=writer
        coverage._request(coverage.SpanReplacement,'Prompt',{},lambda v:None,tmp_path,policy,
            format_schema={'description':grammar},model='writer')
    assert len(calls)==3


@pytest.mark.parametrize('rounds,quality,termination',[(1,'needs_review','attempts_exhausted'),(2,'passed','passed')])
def test_targeted_gap_repair_preserves_previous_prose_and_respects_round_limit(
        rounds,quality,termination,monkeypatch,tmp_path):
    texts=['An alphabet is a finite collection of distinct symbols used in messages.',
           'A fixed length code assigns an equally sized codeword to every symbol.',
           'The encoded message length follows from all the codewords in that message.']
    t=transcript(texts);notes,c,e=notes_for(t,[texts[0]]); audits=[]; writers=[]
    def audit(current,*a,**k):
        audits.append(current)
        retained={p['text'] for p in coverage._paragraphs(current)}
        absent=[i for i,text in enumerate(texts) if text not in retained]
        if not absent:return dict(status='passed',passages=[],errors=[])
        i=absent[0]
        gap=dict(source_ids=[i],source_quote=texts[i],closest_note_quote=texts[0],explanation='The explicit coding rule is absent.')
        return dict(status='needs_review',passages=[dict(source_ids=list(range(3)),missing=[gap],
            unresolved=[],invalid=[],notes=[])],errors=[])
    def request(schema,prompt,validator,**kwargs):
        data=json.loads(prompt.rsplit('\n',1)[-1]);i=data['missing'][0]['source_ids'][0];writers.append(i)
        result=schema(title='Coding rule',paragraphs=[dict(text=texts[i],source_ids=[i])]);validator(result);return result
    monkeypatch.setattr(coverage,'audit',audit)
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr('app.services.slide_critic.inspect_claims',lambda *a,**k:{'findings':[]})
    result=coverage.complete(notes,c,t,e,tmp_path,rounds=rounds,model_identity='fixture')
    assert result['notes_quality']==quality
    assert [p['text'] for p in coverage._paragraphs(result)]==texts[:rounds+1]
    assert notes['sections'][0]['text']==[texts[0]]
    assert writers==list(range(1,rounds+1)) and len(audits)==rounds+1
    assert result['coverage']['completion']==dict(termination=termination,repair_attempts=rounds,max_repair_rounds=rounds)
    academic_notes.validate_saved(result,c,t,e)


@pytest.mark.parametrize('phase',['writer','reviewer'])
def test_technical_failure_during_repair_retains_previously_checked_notes(phase,monkeypatch,tmp_path):
    texts=['An alphabet is a finite collection of distinct symbols used in messages.',
           'A fixed length code assigns an equally sized codeword to every symbol.']
    t=transcript(texts);notes,c,e=notes_for(t,[texts[0]])
    def audit(*a,**k):
        return dict(status='needs_review',passages=[dict(source_ids=[0,1],missing=[dict(
            source_ids=[1],source_quote=texts[1],closest_note_quote=texts[0],explanation='The coding rule is absent.')],
            notes=[],unresolved=[],invalid=[])],errors=[])
    def request(schema,prompt,validator,**kwargs):
        if phase=='writer':raise llm.LocalInferenceError('model_timeout','Writer timed out')
        value=schema(title='Coding rule',paragraphs=[dict(text=texts[1],source_ids=[1])]);validator(value);return value
    def review(*a,**k):raise llm.LocalInferenceError('model_timeout','Reviewer timed out')
    monkeypatch.setattr(coverage,'audit',audit)
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',review)
    result=coverage.complete(notes,c,t,e,tmp_path,model_identity='fixture')
    assert result['sections']==notes['sections'] and result['notes_quality']=='needs_review'
    assert result['coverage']['completion']['termination']=='technical_failure'
    assert result['coverage']['technical_failures'][0]['kind']=='technical_failure'
    academic_notes.validate_saved(result,c,t,e)


@pytest.mark.parametrize('second_answer,expected',[('covered','resolved'),('noneducational','unresolved')])
def test_contradictory_noneducational_unit_gets_one_bounded_retry(monkeypatch, tmp_path, second_answer, expected):
    source={0:'Alpha is a finite alphabet of distinct symbols.',1:'Beta is a finite alphabet of distinct symbols.'}
    nearby=[dict(note_id=0, source_ids=[0,1], text='A finite alphabet contains distinct symbols.')]
    calls=[]
    def request(schema, prompt, validator, **kwargs):
        data=json.loads(prompt.rsplit('\n', 1)[-1]); calls.append(sorted(data['source_units']))
        result=decisions(schema, data)
        if len(calls)==1 or second_answer=='noneducational':
            # Contradiction: pure filler that still cites educational notes.
            result.decisions['1:0'].verdict='noneducational'
        validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    result=coverage.compare_passage(source, nearby, tmp_path, coverage._policy('fixture'))
    # The valid decision for unit 0 is retained; only unit 1 is asked again, once.
    assert calls==[['0:0','1:0'],['1:0']]
    assert any(c.source_ids==[0] for c in result.covered)
    assert result.noneducational_source_ids==[]
    if expected=='resolved':
        assert {c.source_ids[0] for c in result.covered}=={0,1} and result.unresolved==[]
    else:
        assert [g.source_ids for g in result.unresolved]==[[1]] and 'self-contradictory' in result.unresolved[0].explanation
        assert result.verdict=='incomplete'
    log=[json.loads(line) for line in (tmp_path/'notes-coverage-unit-retries.jsonl').read_text(encoding='utf8').splitlines()]
    assert list(log[0]['units'])==['1:0']


def test_spoken_result_stays_in_the_passage_of_its_operation():
    from app.models.schemas import Transcript,Segment
    texts=[f'Определение номер {i} описывает свойство матрицы.' for i in range(9)]+[
        'Умножаем в первой строке первый элемент на 2.','Это будет 6.',
        'Также второй элемент в первой строке умножаем на 2.','Это будет минус 12.']
    t=Transcript(language='ru',model='fixture',device='fixture',
        segments=[Segment(start=i,end=i+1,text=x) for i,x in enumerate(texts)])
    sections=academic_notes.source_sections(None,t)
    ids=[[row['source_id'] for row in s] for s in sections]
    assert ids[0][-2:]==[9,10] and ids[1]==[11,12]
    assert academic_notes.dependent_continuation('3 минус минус 4 это 7.')
    assert academic_notes.dependent_continuation('поэтому мы можем вынести тройку как множитель.')
    assert not academic_notes.dependent_continuation('Это важная тема для экзамена и дальнейших курсов по алгебре.')
    assert not academic_notes.dependent_continuation('Матрицу можно умножить на число.')


def test_dependent_extension_is_bounded():
    from app.models.schemas import Transcript,Segment
    texts=[f'Определение номер {i} описывает свойство матрицы.' for i in range(10)]+[f'Это будет {i}.' for i in range(6)]
    t=Transcript(language='ru',model='fixture',device='fixture',
        segments=[Segment(start=i,end=i+1,text=x) for i,x in enumerate(texts)])
    sections=academic_notes.source_sections(None,t)
    assert len(sections[0])==13 and sum(map(len,sections))==16


def test_one_gap_without_comparison_does_not_discard_the_passage(monkeypatch, tmp_path):
    """Real pass 3 failure: passages 0-9 and 21-30 were lost after two full retries."""
    source={i:f'{w} is a finite alphabet of distinct symbols.' for i,w in enumerate(['Alpha','Beta','Gamma'])}
    nearby=[dict(note_id=0, source_ids=[0,1,2], text='A finite alphabet contains distinct symbols.')]
    calls=[]
    def request(schema, prompt, validator, **kwargs):
        data=json.loads(prompt.rsplit('\n', 1)[-1]); calls.append(sorted(data['source_units']))
        result=decisions(schema, data)
        if '2:0' in result.decisions:
            result.decisions['2:0'].verdict='missing'; result.decisions['2:0'].comparison='short'
        validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    result=coverage.compare_passage(source, nearby, tmp_path, coverage._policy('fixture'))
    # One request for the passage, one bounded retry for the defective unit only.
    assert calls==[['0:0','1:0','2:0'],['2:0']]
    assert {c.source_ids[0] for c in result.covered}=={0,1}
    assert [g.source_ids for g in result.unresolved]==[[2]] and 'specific comparison' in result.unresolved[0].explanation
    assert result.verdict=='incomplete'


def test_structural_errors_still_reject_the_whole_comparison(monkeypatch, tmp_path):
    source={0:'Alpha is a finite alphabet of distinct symbols.',1:'Beta is a finite alphabet of distinct symbols.'}
    nearby=[dict(note_id=0, source_ids=[0,1], text='A finite alphabet contains distinct symbols.')]
    def request(schema, prompt, validator, **kwargs):
        data=json.loads(prompt.rsplit('\n', 1)[-1]); result=decisions(schema, data)
        result.decisions.pop('1:0'); validator(result); return result
    monkeypatch.setattr(llm, 'request_json', request)
    with pytest.raises(ValueError, match='exactly once'):
        coverage.compare_passage(source, nearby, tmp_path, coverage._policy('fixture'))

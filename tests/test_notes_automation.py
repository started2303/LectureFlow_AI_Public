"""Production notes orchestration and adversarial coverage/repair regressions.

Fixture model decisions test contracts, not real inference or ASR accuracy.
"""
import json
from zipfile import ZipFile
import httpx
import pytest
from app.config import settings
from app.models.content import EducationalContent,Review,VerifiedLecture
from app.models.schemas import Transcript,Segment
from app.services import academic_notes,llm,notes_coverage,slide_critic


def transcript(texts):
    return Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=i*10,end=i*10+9,text=t) for i,t in enumerate(texts)])


def notes_for(t,texts=None):
    texts=texts or [s.text for s in t.segments]
    sections=[dict(title='Explanation',origin='lecture',text=[text],paragraph_source_ids=[[i]],
        source_excerpts=[t.segments[i].text],source_timestamps=[t.segments[i].start],
        citations=[],formula='',matrix=[],result_matrix=[]) for i,text in enumerate(texts)]
    c=VerifiedLecture(language='en',claims=[],concepts=[],excluded_segments=[])
    e=EducationalContent(language='en')
    value=dict(title='Lecture',language='en',scope='Source explanations',origin='deep_academic_notes',
        sections=sections,source_sha256=academic_notes.digest(t.model_dump()),content_sha256=academic_notes.digest(c.model_dump()))
    value['key']=academic_notes.digest(value)
    return value,c,e


def passing():
    return dict(status='passed',passages=[],missing=[],invalid=[],unresolved=[],unconfirmed=[],errors=[])


@pytest.mark.parametrize('case',['empty_source','empty_batches','omitted_tail','duplicate','changed_source'])
def test_bad_coverage_partition_never_passes_or_calls_model(case,monkeypatch,tmp_path):
    t=transcript(['A finite alphabet has distinct symbols.','The final rule concerns message length.'])
    notes,c,_=notes_for(t);batches=academic_notes.source_sections(c,t)
    if case=='empty_source':t.segments=[];batches=[]
    elif case=='empty_batches':batches=[]
    elif case=='omitted_tail':batches[0]=batches[0][:-1]
    elif case=='duplicate':batches+=batches
    else:batches[0][0]['text']='Altered evidence'
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Malformed coverage must fail before inference'))
    report=notes_coverage.audit(notes,t,batches,tmp_path)
    assert report['status']=='needs_review' and report['errors']


def test_eleven_passages_without_claims_include_unanchored_start_and_tail(monkeypatch,tmp_path):
    beginnings=['First important definition. ']+['Distinct educational explanation. ']*9+['Last important solution step. ']
    t=transcript([start+'An alphabet is a finite collection of distinct symbols used to encode messages. '*10 for start in beginnings])
    _,c,e=notes_for(t);calls=[]
    assert len(academic_notes.source_sections(c,t))==11
    names={settings.academic_writer_model or settings.ollama_model,settings.verification_model,settings.scientific_critic_model or settings.verification_model}
    monkeypatch.setattr(httpx.Client,'get',lambda self,*a,**k:httpx.Response(200,json={
        'models':[dict(name=n,digest='fixture-'+n) for n in names]},request=httpx.Request('GET',settings.ollama_url+'/api/tags')))
    def request(schema,prompt,validator,**kwargs):
        data=json.loads(prompt.rsplit('\n',1)[-1]);calls.append(schema.__name__)
        if schema is academic_notes.NotesSection:
            ids=data['primary_source_ids'];value=schema(title='Source explanation',paragraphs=[dict(
                text=' '.join(t.segments[i].text for i in ids),source_ids=ids)])
        elif schema is academic_notes.NotesGrounding:
            value=schema(decisions={key:dict(verdict='supported',source_ids=p['source_ids'],reason='') for key,p in data['paragraphs'].items()})
        elif schema is notes_coverage.SourceComparisons:
            value=schema(decisions={key:dict(kinds=['explanation'],verdict='covered',note_span_ids=[0],comparison='The explanation is present.')
                for key in data['source_units']},invalid=[])
        else:pytest.fail('No repairs should be needed')
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    notes=academic_notes.build(c,t,e,'Lecture',tmp_path)
    assert notes['notes_quality']=='passed'
    assert notes['coverage']['inspected_source_ids']==list(range(11))
    assert calls.count('NotesSection')==11 and calls.count('SourceComparisons')==11 and calls.count('NotesGrounding')==11
    with ZipFile(tmp_path/'notes.docx') as docx:
        xml=docx.read('word/document.xml').decode()
        assert beginnings[0] in xml and beginnings[-1] in xml
    before=list(calls)
    assert academic_notes.build(c,t,e,'Lecture',tmp_path)==notes
    assert calls==before


def comparison_value(source,notes_quote,missing=False):
    return notes_coverage.PassageCoverage(audit_reasoning='Comparing source proposition and body explanation.',
        covered=[] if missing else [dict(kind='definition',source_ids=[0],source_quote=source,notes_quote=notes_quote)],
        noneducational_source_ids=[],missing=[dict(source_ids=[0],source_quote=source,
            closest_note_quote=notes_quote,explanation='The definition may be absent.')] if missing else [],
        unresolved=[],invalid=[],verdict='incomplete' if missing else 'substantive')


def test_heading_is_not_coverage_and_nonliteral_comparison_is_rejected():
    source='An alphabet is a finite set of symbols.'
    value=comparison_value(source,'An alphabet')
    with pytest.raises(ValueError,match='BODY'):
        notes_coverage.validate_comparison(value,{0:source},[dict(note_id=0,text='This merely introduces the topic.',source_ids=[0])])
    value=comparison_value(source,'Invented closest prose',missing=True)
    with pytest.raises(ValueError,match='exact closest'):
        notes_coverage.validate_comparison(value,{0:source},[dict(note_id=0,text='Actual prose.',source_ids=[0])])


def test_paraphrased_definition_is_not_accepted_as_missing(monkeypatch,tmp_path):
    source='An alphabet is a finite set of symbols.'
    body='The symbols available for encoding form a finite collection called an alphabet.'
    t=transcript([source]);notes,c,_=notes_for(t,[body]);calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(schema.__name__)
        if schema is notes_coverage.SourceComparisons:
            data=json.loads(prompt.rsplit('\n',1)[-1])
            value=schema(decisions={key:dict(kinds=['definition'],verdict='missing',note_span_ids=[0],
                comparison='The definition may be absent.') for key in data['source_units']},invalid=[])
        else:value=schema(decisions=[dict(gap_id=0,verdict='covered',source_quote=source,notes_quote=body,
            comparison='The finite collection definition is already paraphrased in this exact sentence.')])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    report=notes_coverage.audit(notes,t,academic_notes.source_sections(c,t),tmp_path,model_identity='fixture')
    assert report['status']=='passed' and report['missing']==[]
    assert calls==['SourceComparisons','GapComparisons']


def test_repeated_definition_can_use_existing_prose_from_other_source(monkeypatch,tmp_path):
    source='An alphabet is a finite set of symbols.'
    t=transcript([source,source]);notes,c,_=notes_for(t)
    notes['sections']=notes['sections'][:1]
    batches=[[dict(source_id=i,text=s.text)] for i,s in enumerate(t.segments)]
    def request(schema,prompt,validator,**kwargs):
        data=json.loads(prompt.rsplit('\n',1)[-1])
        value=schema(decisions={key:dict(kinds=['definition'],verdict='covered',note_span_ids=[0],comparison='Same definition already explained.')
            for key in data['source_units']},invalid=[])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    report=notes_coverage.audit(notes,t,batches,tmp_path,model_identity='fixture')
    assert report['status']=='passed' and report['missing']==[]


@pytest.mark.parametrize('preserve',[True,False])
def test_partial_paragraph_repair_preserves_other_accepted_text_and_logs_original(preserve,monkeypatch,tmp_path):
    prefix='An alphabet is a finite set of symbols. '
    good='Message length counts symbol positions. '
    bad='Symbol frequency determines the alphabet size.'
    t=transcript([prefix+good]);original=prefix+good+bad
    notes,c,e=notes_for(t,[original]);audits=[]
    def audit(current,*a,**k):
        audits.append(current['sections'][0]['text'][0])
        if len(audits)>1:return passing()
        return dict(status='needs_review',passages=[dict(source_ids=[0],missing=[],unresolved=[],notes=[dict(
            note_id=0,text=original,source_ids=[0])],invalid=[dict(note_id=0,text_span=bad,
            reason='Frequency is not stated as a size determinant.')])],unresolved=[],errors=[])
    monkeypatch.setattr(notes_coverage,'audit',audit)
    def request(schema,prompt,validator,**kwargs):
        if schema is notes_coverage.SpanReplacement:value=schema(replacement='')
        elif schema is notes_coverage.SpanPreservation:value=schema(verdict='preserved' if preserve else 'lost_material',
            lost_quote='' if preserve else good.strip(),reason='The correct message-length explanation must remain.')
        else:pytest.fail('Unexpected model request')
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    repaired=notes_coverage.complete(notes,c,t,e,tmp_path,rounds=1,model_identity='fixture')
    assert notes['sections'][0]['text']==[original]
    assert repaired['sections'][0]['text']==[prefix+good if preserve else original]
    assert repaired['sections'][0]['paragraph_source_ids']==[[0]]
    assert repaired['sections'][0]['source_timestamps']==[0]
    assert repaired['notes_quality']==('passed' if preserve else 'needs_review')
    events=json.loads((tmp_path/'notes-completion-events.json').read_text())
    if preserve:assert events[-1]['previous_text']==original
    else:assert events[-1]['phase']=='repair_rejected' and len(audits)==1


def test_model_digest_change_invalidates_coverage_cache(monkeypatch,tmp_path):
    source='An alphabet is a finite set of symbols.';t=transcript([source]);notes,c,_=notes_for(t);calls=[]
    def request(schema,prompt,validator,**kwargs):
        calls.append(1);data=json.loads(prompt.rsplit('\n',1)[-1])
        value=schema(decisions={key:dict(kinds=['definition'],verdict='covered',note_span_ids=[0],comparison='Definition is present.')
            for key in data['source_units']},invalid=[])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    for identity in ['digest-a','digest-a','digest-b']:
        assert notes_coverage.audit(notes,t,academic_notes.source_sections(c,t),tmp_path,model_identity=identity)['status']=='passed'
    assert len(calls)==2


def test_identical_failed_comparison_is_not_repeated(monkeypatch,tmp_path):
    source='An alphabet is a finite set of symbols.';t=transcript([source]);notes,c,_=notes_for(t);calls=[]
    def request(*a,**k):calls.append(1);raise ValueError('Nonliteral source comparison')
    monkeypatch.setattr(llm,'request_json',request)
    for _ in range(2):
        report=notes_coverage.audit(notes,t,academic_notes.source_sections(c,t),tmp_path,model_identity='fixture')
        assert report['status']=='needs_review' and report['passages'][0]['error']
    assert len(calls)==1


def test_independent_binding_recovers_wrong_writer_citations_without_changing_numbers(monkeypatch):
    text='The example alphabet has 42 distinct symbols available for coding.'
    section=academic_notes.NotesSection(title='Example',paragraphs=[dict(text=text,source_ids=[0])])
    source={0:'Alphabet size counts distinct symbols.',1:text}
    def request(schema,prompt,validator,**kwargs):
        value=schema(decisions={'0':dict(verdict='supported',source_ids=[1],reason='')})
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    bound,review=academic_notes.bind_sources(section,source,'en')
    assert not review.issues and bound.paragraphs[0].source_ids==[1] and bound.paragraphs[0].text==text
    section.paragraphs[0].text=text.replace('42','33')
    _,review=academic_notes.bind_sources(section,source,'en')
    assert review.issues and 'unsupported numbers' in review.issues[0].reason

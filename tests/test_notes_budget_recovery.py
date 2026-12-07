"""Offline contracts and recorded-request replay, not real model/ASR evidence."""
import json
from pathlib import Path
import httpx
import pytest
from app import storage
from app.config import settings
from app.models.content import Review
from app.services import academic_notes as n,notes_coverage as c,llm,slide_critic
from test_api import client
from test_notes_automation import transcript,notes_for


def test_nearby_is_stable_with_equal_scores_and_duplicate_locations():
    paragraphs=[dict(text=text,source_ids=ids) for text,ids in
        [('Finite alphabet has symbols.',[0]),('Repeated explanation.',[1]),('Repeated explanation.',[2]),('Different explanation.',[3])]]
    batch=[dict(source_id=0,text='Finite alphabet has symbols.')]
    assert c._nearby(paragraphs,{0},batch)==c._nearby(list(reversed(paragraphs)),{0},batch)
    duplicates=c._nearby(paragraphs,{0,1,2,3},batch)
    assert len(duplicates)==4


def test_reordered_notes_reuse_comparisons_but_changed_evidence_does_not(monkeypatch,tmp_path):
    source={0:'An alphabet contains distinct symbols.'};calls=[]
    paragraphs=[dict(text='An alphabet contains distinct symbols.',source_ids=[0]),dict(text='The symbols form an alphabet.',source_ids=[0])]
    batch=[dict(source_id=0,text=source[0])]
    def request(schema,prompt,validate,**kw):
        calls.append(prompt)
        value=schema(decisions={'0:0':dict(kinds=['definition'],verdict='covered',note_span_ids=[0],comparison='')},invalid=[])
        validate(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    for rows in [paragraphs,list(reversed(paragraphs))]:
        value=c.compare_passage(source,c._nearby(rows,{0},batch),tmp_path,{'model':'fixture'})
        assert len(value.covered)==1
    assert len(calls)==1
    source[0]='An alphabet contains a finite number of distinct symbols.'
    c.compare_passage(source,c._nearby(paragraphs,{0},batch),tmp_path,{'model':'fixture'})
    assert len(calls)==2


def test_coverage_checkpoint_rechecks_changed_notes_and_recovers_corruption(monkeypatch,tmp_path):
    source={0:'An alphabet contains distinct symbols.'}
    first=[dict(note_id=0,text=source[0],source_ids=[0])]
    changed=[dict(note_id=0,text='An alphabet contains symbols.',source_ids=[0])]
    calls=[]
    def request(schema,prompt,validate,**kwargs):
        calls.append(prompt)
        result=schema(decisions={'0:0':dict(kinds=['definition'],verdict='covered',note_span_ids=[0],comparison='')},invalid=[])
        validate(result);return result
    monkeypatch.setattr(llm,'request_json',request)
    policy={'model':'fixture'}
    c.compare_passage(source,first,tmp_path,policy)
    c.compare_passage(source,first,tmp_path,policy)
    assert len(calls)==1
    checkpoint=next(iter((tmp_path/'notes-coverage-checkpoints').glob('*.json')))
    c.compare_passage(source,changed,tmp_path,policy)
    assert len(calls)==2
    checkpoint.write_text('{corrupt',encoding='utf-8')
    c.compare_passage(source,first,tmp_path,policy)
    c.compare_passage(source,changed,tmp_path,policy)
    assert len(calls)==3  # Only the corrupted address was recomputed.


def test_budget_audit_stops_requests_and_accounts_for_every_source(monkeypatch,tmp_path):
    t=transcript(['An alphabet contains distinct symbols.','A message is a sequence of symbols.'])
    notes,_,_=notes_for(t);calls=[]
    def fail(*a,**k):
        calls.append(1);raise llm.LocalInferenceError('inference_budget','Budget exhausted',False)
    monkeypatch.setattr(c,'compare_passage',fail)
    report=c.audit(notes,t,[[dict(source_id=i,text=s.text)] for i,s in enumerate(t.segments)],tmp_path,model_identity='fixture')
    assert len(calls)==1 and report['failed_source_ids']==[0,1]
    assert report['status']=='needs_review'
    assert all(f['error_code']=='inference_budget' for f in report['technical_failures'])


@pytest.mark.parametrize('returned',[True,False])
def test_job_budget_stops_in_notes_and_preserves_result(client,monkeypatch,returned):
    from test_draft_mode import run_job
    from app.services.study import from_verified
    monkeypatch.setattr(settings,'deep_academic_notes',True)
    def build(content,t,education,title,directory,*args):
        llm.MODEL_SESSION.get()['requests']=120
        if not returned:raise llm.LocalInferenceError('inference_budget','Budget exhausted',False)
        notes=from_verified(content,t,education,title)
        notes.update(notes_quality='needs_review',coverage={'technical_failures':[dict(error_code='inference_budget',reason='Budget exhausted')]})
        storage.write_json(directory/'academic-notes.json',notes)
        return notes
    monkeypatch.setattr(n,'build',build)
    job_id,directory=run_job(client,monkeypatch,True)
    job=client.get(f'/api/jobs/{job_id}').json()
    assert job['failed_stage']=='notes' and job['error_code']=='inference_budget'
    assert job['budget']['used']==120 and job['budget']['first_refusal']['stage']=='notes'
    assert 'quality' not in job.get('stage_durations',{})
    result=json.loads((directory/'result.json').read_text(encoding='utf8'))
    assert result['notes'] and result['transcript']==result['raw_transcript']
    assert not (directory/'presentation.pptx').exists()


def test_verification_failure_preserves_accepted_sections(monkeypatch,tmp_path):
    from test_academic_notes import source
    t,content,education=source()
    names={settings.notes_writer_model('en'),settings.verification_model,settings.scientific_critic_model or settings.verification_model}
    monkeypatch.setattr(httpx.Client,'get',lambda *a,**k:httpx.Response(200,json={'models':[dict(name=name,digest=name) for name in names]},request=httpx.Request('GET','http://fixture')))
    monkeypatch.setattr(n,'source_sections',lambda *a:[[dict(source_id=i,text=s.text)] for i,s in enumerate(t.segments)])
    def request(schema,prompt,validate,**kw):
        data=json.loads(prompt.rsplit('\n',1)[-1]);i=data['primary_source_ids'][0]
        value=schema(title='Alphabet',paragraphs=[dict(text=t.segments[i].text,source_ids=[i])]);validate(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    seen=[]
    def bind(value,*args):
        seen.append(value)
        if len(seen)==2:raise llm.LocalInferenceError('inference_budget','Budget exhausted',False)
        return value,Review(issues=[])
    monkeypatch.setattr(n,'bind_sources',bind)
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    result=n.build(content,t,education,'Lecture',tmp_path)
    assert result['notes_quality']=='needs_review' and len(result['sections'])==1
    assert result['sections'][0]['text']==[t.segments[0].text]
    assert (tmp_path/'notes.docx').is_file()
    assert len(list((tmp_path/'notes-checkpoints').glob('*.draft.json')))==3
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Saved drafts must not be generated again'))
    monkeypatch.setattr(n,'bind_sources',lambda value,*a:(value,Review(issues=[])))
    monkeypatch.setattr(c,'audit',lambda *a,**k:dict(status='passed',passages=[],errors=[]))
    resumed=n.build(content,t,education,'Lecture',tmp_path)
    assert len(resumed['sections'])==3
    assert resumed['sections'][0]['text']==result['sections'][0]['text']


def test_draft_can_rebind_but_never_accept_unsupported_metadata_numbers():
    source={70:'This matrix has two rows and three columns.',71:'The matrix is rectangular.'}
    value=n.NotesSection(title='Matrix',paragraphs=[dict(text='This matrix has two rows and three columns.',source_ids=[71])])
    n.validate_draft(value,source,'en')
    with pytest.raises(ValueError):n.validate_section(value,source,'en')
    value.paragraphs[0].text='This matrix contains the numbers 70 and 71.'
    with pytest.raises(ValueError):n.validate_draft(value,source,'en')


def test_unchanged_span_skips_reviews_without_clearing_findings(monkeypatch,tmp_path):
    text='An alphabet is a finite set of distinct symbols.'
    t=transcript([text]);notes,content,education=notes_for(t)
    monkeypatch.setattr(c,'audit',lambda *a,**k:dict(status='needs_review',errors=[],passages=[dict(
        source_ids=[0],missing=[],unresolved=[],notes=[dict(note_id=0,text=text,source_ids=[0])],
        invalid=[dict(note_id=0,text_span=text,reason='Fixture unresolved wording concern')])]))
    def request(schema,prompt,validate,**kw):
        assert schema is c.SpanReplacement
        result=schema(replacement=text);validate(result);return result
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:pytest.fail('No changed prose to review'))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:pytest.fail('No changed prose to review'))
    result=c.complete(notes,content,t,education,tmp_path,model_identity='fixture')
    assert result['notes_quality']=='needs_review' and result['sections']==notes['sections']
    assert result['coverage']['passages'][0]['invalid']


def test_completion_checkpoint_retains_repaired_prose_but_reaudits(monkeypatch,tmp_path):
    texts=['An alphabet is a finite set of distinct symbols.','A message consists of symbols from the alphabet.']
    t=transcript(texts);base,content,education=notes_for(t,[texts[0]])
    audits=[]
    def audit(notes,*a,**kw):
        audits.append([p['text'] for p in c._paragraphs(notes)])
        if texts[1] in audits[-1]:return dict(status='needs_review',errors=[],passages=[])
        return dict(status='needs_review',errors=[],passages=[dict(source_ids=[0,1],notes=[],invalid=[],unresolved=[],
            missing=[dict(source_ids=[1],source_quote=texts[1],closest_note_quote=texts[0],explanation='Missing definition of message')])])
    monkeypatch.setattr(c,'audit',audit)
    def request(schema,prompt,validate,**kw):
        value=schema(title='Message',paragraphs=[dict(text=texts[1],source_ids=[1])]);validate(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    result=c.complete(base,content,t,education,tmp_path,rounds=1,model_identity='fixture')
    assert result['notes_quality']=='needs_review'
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Accepted repair already saved'))
    resumed=c.complete(base,content,t,education,tmp_path,rounds=1,model_identity='fixture')
    assert audits[-1]==texts and resumed['notes_quality']=='needs_review'
    assert resumed['sections']==result['sections']


def test_recorded_request_replay():
    from scripts.replay_notes_budget import replay
    root=Path(__file__).resolve().parents[1]
    directory=root/'data/quality/v163-pass11-rerun/e2e-data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    if not directory.exists():pytest.skip('Local private audit is not distributed with tests')
    result=replay(root/'docs/reports/v163-pass11-rerun-2/rerun2-analysis.json',directory)
    assert result['total_recorded']==120
    assert result['source_comparison_requests']==dict(before=35,after=30)


@pytest.mark.parametrize('changed_evidence',[False,True])
def test_rejected_unchanged_repair_is_not_resampled(monkeypatch,tmp_path,changed_evidence):
    texts=['An alphabet contains a finite set of distinct symbols.',
           'A fixed length code represents every symbol using a codeword.',
           'A message contains a sequence of symbols from the alphabet.']
    t=transcript(texts);base,content,education=notes_for(t,[texts[0]])
    audits=[];reviews=[]
    def audit(notes,*a,**k):
        audits.append(1)
        return dict(status='needs_review',errors=[],passages=[dict(source_ids=[0,1,2],notes=c._paragraphs(notes),invalid=[],unresolved=[],
            missing=[dict(source_ids=[1],source_quote=texts[1],closest_note_quote=texts[0],explanation='Fixture missing coding rule')])])
    def request(schema,prompt,validate,**kw):
        ids=[1,2] if changed_evidence and len(audits)>1 else [1]
        value=schema(title='Coding',paragraphs=[dict(text=texts[1],source_ids=ids),dict(text=texts[2],source_ids=[2])])
        validate(value);return value
    def review(items,*a,**k):
        reviews.append(items)
        return Review(issues=[dict(item_id=0,verdict='unclear',reason='Fixture scientific clarity concern')])
    monkeypatch.setattr(c,'audit',audit);monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',review)
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    result=c.complete(base,content,t,education,tmp_path,model_identity='fixture')
    assert len(reviews)==(2 if changed_evidence else 1)
    assert result['notes_quality']=='needs_review'
    assert [p['text'] for p in c._paragraphs(result)]==[texts[0],texts[2]]

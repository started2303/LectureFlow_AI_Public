"""Prepared revisions and draft gates, entirely offline; no real inference."""
import copy
import json
from contextlib import nullcontext
from uuid import uuid4

import httpx
import pytest

from app import storage
from app.config import settings
from app.models.claims import AtomicClaim
from app.models.content import VerifiedLecture,QualityError
from app.services import academic_notes as n,notes_coverage,llm,jobs,pipeline_cache,slide_critic
from scripts import prepare_notes_revision as revision,regenerate_notes
from test_api import client
from test_notes_automation import transcript,notes_for


@pytest.fixture
def prepared_source(tmp_path,monkeypatch):
    source=tmp_path/'source';(source/'notes-checkpoints').mkdir(parents=True)
    t=transcript(['An alphabet is a finite set of distinct symbols used in a message.',
                  'A fixed length code assigns an equally sized codeword to every symbol.'])
    base,content,education=notes_for(t)
    base['sections']=base['sections'][1:]
    base.update(notes_quality='needs_review',coverage={'status':'needs_review'})
    base.pop('key');base['key']=n.digest(base)
    monkeypatch.setattr(n,'source_sections',lambda *a:[[dict(source_id=i,text=s.text)] for i,s in enumerate(t.segments)])
    names={settings.notes_writer_model('en'),settings.verification_model,settings.scientific_critic_model or settings.verification_model}
    models={name:'fixture-digest' for name in names}
    raw=dict(transcript=t.model_dump(),raw_transcript=t.model_dump(),cleaning_complete=True,deck=None,
        notes=base,notes_source_content=content.model_dump(),notes_education=education.model_dump())
    for name,value in [('result.json',raw),('academic-notes.json',base),('content-cache.json',{'fixture':True})]:
        storage.write_json(source/name,value)
    for index in range(2):
        key,_,_=revision.checkpoint_key(content,t,models,index)
        payload=n.NotesSection(title='Explanation',paragraphs=[dict(text=t.segments[index].text,source_ids=[index])]).model_dump()
        storage.write_json(source/'notes-checkpoints'/(key+('.draft.json' if index==0 else '.json')),dict(payload=payload,sha256=n.digest(payload)))
    proposal=tmp_path/'proposal.json'
    storage.write_json(proposal,dict(status='needs_review',source_quotes={'0':t.segments[0].text},
        proposal=n.NotesSection(title='Alphabet',paragraphs=[dict(text=t.segments[0].text,source_ids=[0])]).model_dump()))
    monkeypatch.setattr(pipeline_cache,'key',lambda *a:'fixture-key')
    monkeypatch.setattr(pipeline_cache,'read',lambda *a:content)
    return source,proposal,models,t,content,education


def test_revision_is_separate_preserves_accepted_notes_and_requires_review(prepared_source,tmp_path):
    source,proposal,models,t,content,education=prepared_source
    before=revision.inventory(source);output=tmp_path/'revision'
    manifest=revision.prepare(source,output,proposal,models,section=1)
    assert revision.inventory(source)==before
    assert revision.verify_prepared_revision(output/'revision-manifest.json',source,output/'run')==manifest
    merged=revision.read(output/'notes-revision.json');base=revision.read(source/'academic-notes.json')
    assert merged['notes_quality']=='needs_review' and merged['draft'] and not manifest['verified']
    assert merged['sections'][1:]==base['sections']
    assert merged['sections'][0]['review_status']=='needs_review'
    n.validate_saved(merged,content,t,education)
    assert not (output/'run/manual-notes.json').exists()
    assert not (output/'run/academic-notes.json').exists()
    assert not (output/'run/notes-checkpoints'/manifest['original_draft'].replace('.draft.json','.json')).exists()
    with pytest.raises(FileExistsError):revision.prepare(source,output,proposal,models,section=1)


@pytest.mark.parametrize('mutation',['number','source_quote','reference','accepted'])
def test_revision_rejects_bad_input_before_writing(prepared_source,tmp_path,mutation):
    source,proposal,models,t,content,_=prepared_source;value=revision.read(proposal)
    if mutation=='number':value['proposal']['paragraphs'][0]['text']+=' There are 999 symbols.'
    elif mutation=='source_quote':value['source_quotes']['0']='Different evidence.'
    elif mutation=='reference':value['proposal']['paragraphs'][0]['source_ids']=[999]
    else:
        key,_,_=revision.checkpoint_key(content,t,models,0)
        storage.write_json(source/'notes-checkpoints'/(key+'.json'),{})
    storage.write_json(proposal,value);before=revision.inventory(source)
    with pytest.raises(ValueError):revision.prepare(source,tmp_path/'output',proposal,models,section=1)
    assert revision.inventory(source)==before and not (tmp_path/'output').exists()


def test_manifest_rejects_changed_revision(prepared_source,tmp_path):
    source,proposal,models,*_=prepared_source;output=tmp_path/'revision'
    manifest=revision.prepare(source,output,proposal,models,section=1)
    path=output/'run/notes-checkpoints'/manifest['original_draft']
    value=revision.read(path);value['payload']['paragraphs'][0]['text']+=' Additional unsupported statement.'
    value['sha256']=n.digest(value['payload']);storage.write_json(path,value)
    with pytest.raises(ValueError,match='files changed'):
        revision.verify_prepared_revision(output/'revision-manifest.json',source,output/'run')


def test_pending_preview_cannot_bypass_review_as_manual_notes(prepared_source,tmp_path,monkeypatch):
    source,proposal,models,t,content,education=prepared_source;output=tmp_path/'revision'
    revision.prepare(source,output,proposal,models,section=1)
    storage.write_json(output/'run/manual-notes.json',revision.read(output/'notes-revision.json'))
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Manual override must be rejected before inference'))
    with pytest.raises(ValueError,match='Manual notes review provenance'):
        n.build(content,t,education,'Lecture',output/'run')


def test_runtime_rebinds_new_draft_and_scientific_rejection_still_blocks_it(prepared_source,tmp_path,monkeypatch):
    source,proposal,models,t,content,education=prepared_source;output=tmp_path/'revision'
    manifest=revision.prepare(source,output,proposal,models,section=1);calls=[];science=[]
    monkeypatch.setattr(httpx.Client,'get',lambda *a,**k:httpx.Response(200,json={'models':[dict(name=name,digest=digest) for name,digest in models.items()]},request=httpx.Request('GET','http://fixture')))
    def request(schema,prompt,validate,**kw):
        assert schema is n.NotesGrounding  # No repeated writing or bypass of binding.
        calls.append(json.loads(prompt.rsplit('\n',1)[-1]))
        value=schema(decisions={'0':dict(verdict='supported',source_ids=[0],reason='')});validate(value);return value
    def inspect(items,*a):
        science.extend(items)
        return dict(findings=[dict(item_id=0,verdict='incorrect',reason='Fixture scientific veto')])
    monkeypatch.setattr(llm,'request_json',request);monkeypatch.setattr(slide_critic,'inspect_claims',inspect)
    monkeypatch.setattr(notes_coverage,'audit',lambda *a,**k:dict(status='needs_review',passages=[],errors=[]))
    result=n.build(content,t,education,'Lecture',output/'run')
    assert len(calls)==len(science)==1 and calls[0]['paragraphs']['0']['source_ids']==[0]
    assert result['notes_quality']=='needs_review'
    assert [s['text'] for s in result['sections']]==[[t.segments[1].text]]
    assert not (output/'run/notes-checkpoints'/manifest['original_draft'].replace('.draft.json','.json')).exists()


def test_notes_only_runner_handles_missing_deck(client,prepared_source,tmp_path,monkeypatch):
    source,proposal,models,*_=prepared_source
    job_id=str(uuid4());storage.save(dict(id=job_id,status='needs_review',stage='notes'))
    monkeypatch.setattr(storage,'folder',lambda *a:source)
    monkeypatch.setattr(storage,'single_instance',nullcontext);monkeypatch.setattr(llm,'model_session',nullcontext)
    output=tmp_path/'revision';revision.prepare(source,output,proposal,models,section=1)
    seen=[]
    def build(content,t,education,title,directory,*a):
        seen.append(title);return revision.read(output/'notes-revision.json')
    monkeypatch.setattr(n,'build',build)
    monkeypatch.setattr(regenerate_notes.study,'bundle',lambda *a:pytest.fail('Study requires a deck'))
    monkeypatch.setattr('sys.argv',['regenerate_notes',job_id,'--output-directory',str(output/'run'),
        '--revision-manifest',str(output/'revision-manifest.json'),'--report',str(tmp_path/'report.json')])
    assert regenerate_notes.main()==1  # needs_review, not a falsely successful export
    assert seen==['Lecture']


@pytest.mark.parametrize('failure',[None,'scientific','editorial'])
def test_needs_review_notes_only_allow_draft_after_slide_gates(client,monkeypatch,failure):
    from test_draft_mode import run_job
    from app.services import academic_writing,study
    monkeypatch.setattr(settings,'deep_academic_notes',True)
    def extract(t,*a,**k):
        s=t.segments[0]
        return VerifiedLecture(language=t.language,claims=[AtomicClaim(id=0,text=s.text,topic='Матрица',kind='definition',
            source_ids=[0],source_quotes=[s.text],source_timestamps=[s.start])],concepts=[],excluded_segments=list(range(1,len(t.segments))))
    monkeypatch.setattr(jobs,'extract_content',extract)
    def build(content,t,education,title,*a):
        if failure=='scientific':
            def blocked(*a):raise QualityError('Scientific critic rejected a slide assertion')
            monkeypatch.setattr(jobs,'generate_deck',blocked)
        elif failure=='editorial':
            monkeypatch.setattr(academic_writing,'editorial_gate',lambda *a:dict(status='needs_review',issues=['Fixture editorial veto']))
        value=study.from_verified(content,t,education,title);value['notes_quality']='needs_review';return value
    monkeypatch.setattr(n,'build',build)
    job_id,directory=run_job(client,monkeypatch,False)
    result=jobs.read_result(job_id)
    assert result['notes']['notes_quality']=='needs_review' and result.get('deck') is None
    assert not (directory/'presentation.pptx').exists()
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409
    assert client.get(f'/api/jobs/{job_id}/download/pdf').status_code==409
    if failure:
        assert not result.get('draft_presentation') and not (directory/'draft').exists()
    else:
        assert not result.get('draft_mode')  # The restriction here is notes, not a source gate gap.
        assert result['draft_presentation']['verified'] is False
        assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==200

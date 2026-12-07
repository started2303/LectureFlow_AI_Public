"""Product regressions. All input fixtures are explicitly not ASR evidence."""
import copy
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile
from xml.etree import ElementTree
import pytest
from app import storage
from app.models.schemas import Transcript,Segment,Deck
from app.models.claims import ClaimAssignments
from app.services import study,jobs,pipeline_cache
from app.services.academic_guard import validate_assertion
from test_api import client


def fixture_result():
    transcript=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=0,end=10,text='A rectangular array contains numerical entries.'),
        Segment(start=10,end=20,text='Dimensions specify rows and columns.'),
        Segment(start=20,end=30,text='A scalar multiplies every matrix entry.')])
    deck=Deck(lecture_title='Matrix operations',language='en',keywords=['matrices'],slides=[
        dict(title='Matrix operations',summary='LectureFlow AI',layout='title',source_timestamps=[0]),
        dict(title='Matrix structure',summary='Source assertions',layout='definition',source_timestamps=[0,10],bullets=[transcript.segments[0].text,transcript.segments[1].text]),
        dict(title='Scalar multiplication',summary='Source assertion',layout='explanation',source_timestamps=[20],bullets=[transcript.segments[2].text])])
    return dict(transcript=transcript.model_dump(),raw_transcript=transcript.model_dump(),deck=deck.model_dump(),slides_stale=False,
        quality=dict(status='passed',content_engine='atomic-v1',language_report=dict(status='passed',requested='en')))


def save_job(name='lecture.mp4',status='completed'):
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    storage.save(dict(id=job_id,name=name,status=status,stage=status,created=1,video_file='input.mp4'))
    storage.write_json(folder/'result.json',fixture_result())
    return job_id,folder


def test_library_uses_actual_jobs_and_validates_queries(client):
    first,_=save_job('Math lecture.mp4');save_job('Physics.mp4',status='failed')
    value=client.get('/api/jobs?search=math&status=completed').json()
    assert value['total']==1 and value['items'][0]['id']==first
    assert value['counts']['failed']==1 and value['counts']['completed']==1
    assert client.get('/api/jobs?limit=1000').status_code==422
    assert client.get('/api/jobs?status=unknown').status_code==422


def test_library_does_not_label_an_old_unchecked_result_ready(client):
    job_id,folder=save_job();value=fixture_result();value['quality']['content_engine']='legacy'
    storage.write_json(folder/'result.json',value)
    listed=client.get('/api/jobs').json()
    assert listed['items'][0]['status']=='needs_review' and listed['counts']['completed']==0
    assert listed['items'][0]['processing_status']=='completed'
    assert storage.get(job_id)['status']=='completed','Read-only library must preserve historical job records'
    assert client.get('/api/jobs?status=completed').json()['items']==[]


def test_study_requires_the_checked_requested_language(client):
    job_id,folder=save_job();value=fixture_result();value['quality']['language_report']['requested']='kk'
    storage.write_json(folder/'result.json',value)
    assert client.get(f'/api/jobs/{job_id}/study').status_code==409


def test_preview_cannot_serve_a_stale_page_after_slide_deletion(client):
    job_id,folder=save_job();preview=folder/'preview';preview.mkdir()
    (preview/'slide-3.png').write_bytes(b'Explicit stale preview fixture')
    assert client.get(f'/api/jobs/{job_id}/preview/3.png').status_code==404


def test_uploaded_mode_is_validated_and_saved_as_a_real_job_option(client,monkeypatch):
    monkeypatch.setattr(jobs,'submit',lambda *a,**k:None)
    response=client.post('/api/jobs',files={'file':('Fixture.mp4',b'explicit upload fixture','video/mp4')},data={'mode':'standard','speech_language':'ru','presentation_language':'en'})
    assert response.status_code==202
    job=storage.get(response.json()['job_id'])
    assert job['mode']=='standard' and job['speech_language']=='ru' and job['presentation_language']=='en'
    bad=client.post('/api/jobs',files={'file':('Fixture.mp4',b'fixture','video/mp4')},data={'mode':'decorative'})
    assert bad.status_code==422


def test_legacy_links_redirect_to_workspace_without_losing_timestamp(client):
    job_id=str(uuid4())
    response=client.get('/?job='+job_id+'&t=12',follow_redirects=False)
    assert response.status_code==307 and response.headers['location']=='/workspace?job='+job_id+'&t=12'
    assert client.get('/workspace').status_code==200


def test_study_exercises_hide_answers_and_are_graded_from_original_statement(client):
    job_id,folder=save_job()
    response=client.get(f'/api/jobs/{job_id}/study');assert response.status_code==200
    public=response.json();private=json.loads((folder/'study.json').read_text(encoding='utf-8'))
    assert public['sections'] and public['questions']
    assert all('correct' not in q and 'explanation' not in q for q in public['questions'])
    answers={q['id']:q['correct'] for q in private['questions']}
    grade=client.post(f'/api/jobs/{job_id}/quiz/grade',json={'answers':answers}).json()
    assert grade['score']==grade['total']==len(public['questions'])
    source={text for section in public['sections'] for text in section['text']}
    assert all(q['explanation'] in source for q in grade['questions'])
    assert client.post(f'/api/jobs/{job_id}/quiz/grade',json={'answers':{}}).status_code==422


@pytest.mark.parametrize('mutation',['stale','rejected','active','legacy'])
def test_study_cannot_expose_stale_or_unaccepted_material(client,mutation):
    job_id,folder=save_job();value=fixture_result()
    if mutation=='stale':value['slides_stale']=True
    if mutation=='rejected':value['quality']['status']='needs_review'
    if mutation=='active':storage.update(job_id,status='running')
    if mutation=='legacy':value['quality']['content_engine']='legacy'
    storage.write_json(folder/'result.json',value)
    assert client.get(f'/api/jobs/{job_id}/study').status_code==409
    assert client.get(f'/api/jobs/{job_id}/notes.docx').status_code==409


def test_editing_content_invalidates_study_cache():
    value=fixture_result();before=study.fingerprint(value)
    value['deck']['slides'][1]['bullets'][0]='A different manually edited assertion.'
    assert study.fingerprint(value)!=before


def test_theme_change_preserves_notes_and_quiz_attempt_identity():
    value=fixture_result();before=study.fingerprint(value)
    value['deck']['theme']='dark'
    assert study.fingerprint(value)==before


def test_heading_nominalization_requires_the_actual_operation():
    from app.services.grounding import heading_vocabulary_guard
    heading_vocabulary_guard('Делимость чисел','Все числа делятся на 3.')
    with pytest.raises(ValueError):heading_vocabulary_guard('Делимость чисел','Матрица состоит из чисел.')


def test_numeric_group_ids_prevent_one_slide_per_claim():
    plan=ClaimAssignments(lecture_title='Matrix operations',headings={'0':'Structure','1':'Operations'},assignments={'0':0,'1':0,'2':1}).to_plan()
    assert [s.claim_ids for s in plan.slides]==[[0,1],[2]]
    with pytest.raises(ValueError):ClaimAssignments(lecture_title='Matrices',assignments={'0':4}).to_plan()


@pytest.mark.parametrize(('text','proof'),[
    ('Қатар саны мен баған саны бірдей элементтер бас диагонал деп аталады.','Source fixture'),
    ('Екі төрт алты сегіз болады.','Source fixture'),
    ('Матрицалар жалпы математика курсының ең маңызды элементтерінің бірі болып табылады.','Source fixture'),
    ('Матрицаның екінші жолындағы бірінші бағандағы элемент екі болып табылады.','екінші жол бірінші бағандағы элемент ол бізде'),
])
def test_observed_scientific_ambiguity_is_vetoed_without_repair(text,proof):
    with pytest.raises(ValueError):validate_assertion(text,proof)


def test_known_complete_assertions_are_not_rejected():
    for text in ['The first index identifies the row.','Скалярға көбейткенде матрицаның әр элементі осы санға көбейтіледі.',
                 'Элементы главной диагонали имеют равные индексы строки и столбца.']:
        validate_assertion(text,text)


def test_failed_render_preserves_previous_pptx(client,monkeypatch):
    job_id,folder=save_job();original=b'previous accepted artifact';(folder/'presentation.pptx').write_bytes(original)
    monkeypatch.setattr('app.services.slide_rendering.render_and_check',lambda *a,**k:(_ for _ in ()).throw(ValueError('render failure')))
    monkeypatch.setattr('app.config.settings.render_previews',True)
    with pytest.raises(ValueError):jobs.render(job_id,Deck.model_validate(fixture_result()['deck']))
    assert (folder/'presentation.pptx').read_bytes()==original
    assert not list(folder.glob('.render-*'))


def test_theme_only_change_preserves_automatic_quality_and_runs_no_inference(client,monkeypatch):
    job_id,folder=save_job();value=fixture_result();deck=copy.deepcopy(value['deck']);deck['theme']='dark'
    monkeypatch.setattr(jobs,'render',lambda *a,**k:dict(status='passed',seconds=.1))
    monkeypatch.setattr('app.services.llm.request_json',lambda *a,**k:pytest.fail('Theme change cannot invoke the model'))
    response=client.put(f'/api/jobs/{job_id}/slides',json=deck)
    assert response.status_code==200 and response.json()['theme_only']
    quality=response.json()['quality'];assert quality.get('manual_edits') is not True
    assert quality['language_report']['status']=='passed'


def test_theme_change_normalizes_new_optional_fields_in_legacy_decks(client,monkeypatch):
    job_id,folder=save_job();value=fixture_result()
    for slide in value['deck']['slides']:slide.pop('teaching',None)
    storage.write_json(folder/'result.json',value)
    deck=copy.deepcopy(value['deck']);deck['theme']='dark'
    monkeypatch.setattr(jobs,'render',lambda *a,**k:dict(status='passed',seconds=.1))
    response=client.put(f'/api/jobs/{job_id}/slides',json=deck)
    assert response.status_code==200 and response.json()['theme_only']
    assert response.json()['quality'].get('manual_edits') is not True


def test_deleting_a_content_slide_is_a_real_manual_edit(client,monkeypatch):
    job_id,folder=save_job();deck=fixture_result()['deck'];deck['slides'].pop()
    monkeypatch.setattr(jobs,'render',lambda *a,**k:dict(status='passed',seconds=.1))
    response=client.put(f'/api/jobs/{job_id}/slides',json=deck)
    assert response.status_code==200 and response.json()['quality']['manual_edits']
    assert len(json.loads((folder/'result.json').read_text(encoding='utf-8'))['deck']['slides'])==2


def test_slide_revision_is_queued_once_and_rejects_cover(client,monkeypatch):
    job_id,_=save_job();calls=[]
    monkeypatch.setattr(jobs.executor,'submit',lambda *args:calls.append(args))
    assert client.post(f'/api/jobs/{job_id}/slides/0/regenerate').status_code==422
    assert client.post(f'/api/jobs/{job_id}/slides/1/regenerate').status_code==202
    from app.services.job_control import _run
    assert calls==[(_run,job_id,jobs.revise_slide,(1,))]
    assert client.post(f'/api/jobs/{job_id}/slides/1/regenerate').status_code==409


def test_docx_is_native_well_formed_and_keeps_sources(client):
    job_id,_=save_job();response=client.get(f'/api/jobs/{job_id}/notes.docx')
    assert response.status_code==200
    import io
    with ZipFile(io.BytesIO(response.content)) as package:
        assert package.testzip() is None
        document=ElementTree.fromstring(package.read('word/document.xml'))
        text=' '.join(document.itertext())
        assert 'Matrix operations' in text and '00:10' in text
        assert 'rectangular array' in text


def test_docx_keeps_input_and_result_matrices_distinct(tmp_path):
    value=study.build(fixture_result());section=value['sections'][0]
    section.update(matrix=[[2,-1],[0,3]],result_matrix=[[4,-2],[0,6]],formula='2A')
    path=tmp_path/'matrix-notes.docx';study.write_docx(value,path)
    with ZipFile(path) as package:document=ElementTree.fromstring(package.read('word/document.xml'))
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    body=document.find('w:body',ns);tables=body.findall('w:tbl',ns)
    assert len(tables)==2 and all(len(table.findall('w:tr',ns))==2 for table in tables)
    labels=[]
    for i,element in enumerate(list(body)):
        if element in tables:labels.append(''.join(list(body)[i-1].itertext()))
    assert labels==['A =','2A =']


def test_cache_rechecks_source_and_does_not_reuse_rejected_or_corrupt_data(tmp_path):
    from test_atomic_content import fixture
    transcript,content=fixture()
    pipeline_cache.write(tmp_path,'matching',content)
    assert pipeline_cache.read(tmp_path,'matching',transcript) is not None
    assert pipeline_cache.read(tmp_path,'different',transcript) is None
    original=transcript.segments[0].text;transcript.segments[0].text='Changed manual transcript.'
    assert pipeline_cache.read(tmp_path,'matching',transcript) is None
    transcript.segments[0].text=original
    (tmp_path/'artifact-review.json').write_text('{}',encoding='utf-8')
    assert pipeline_cache.read(tmp_path,'matching',transcript) is None
    (tmp_path/'artifact-review.json').unlink()
    path=tmp_path/'content-cache.json';value=json.loads(path.read_text(encoding='utf-8'))
    value['content']['claims'][0]['text']='A fabricated changed assertion.';storage.write_json(path,value)
    assert pipeline_cache.read(tmp_path,'matching',transcript) is None


def test_cache_key_changes_with_actual_model_digest(monkeypatch):
    import httpx
    from app.config import settings
    from test_atomic_content import fixture
    transcript,_=fixture();digest=['first']
    def get(self,url):
        return httpx.Response(200,json={'models':[{'name':name,'digest':digest[0]} for name in {settings.ollama_model,settings.verification_model}]},request=httpx.Request('GET',url))
    monkeypatch.setattr(httpx.Client,'get',get)
    first=pipeline_cache.key(transcript);digest[0]='updated-model'
    assert first and first!=pipeline_cache.key(transcript)


def test_renderer_profile_is_outside_deep_job_paths(tmp_path,monkeypatch):
    from app.services import slide_rendering
    import fitz
    from types import SimpleNamespace
    root=tmp_path/'project';root.mkdir();program=root/'soffice.exe';program.touch()
    monkeypatch.setattr(slide_rendering,'ROOT',root)
    monkeypatch.setattr(slide_rendering,'executable',lambda:program)
    deck=Deck.model_validate(fixture_result()['deck']);output=root/'jobs'/'deep-staging'/'preview'
    def render(command,**kwargs):
        profile=command[1].removeprefix('-env:UserInstallation=')
        assert '/.runtime/lo/' in profile and 'deep-staging' not in profile
        build=Path(command[command.index('--outdir')+1]);document=fitz.open()
        for slide in deck.slides:
            page=document.new_page();page.insert_textbox((20,20,550,800),slide.title+' '+slide.summary+' '+' '.join(slide.bullets),fontsize=11)
        document.save(build/'source.pdf');document.close()
        return SimpleNamespace(returncode=0,stdout=b'',stderr=b'')
    monkeypatch.setattr(slide_rendering.subprocess,'run',render)
    (root/'source.pptx').write_bytes(b'fixture source for mocked renderer')
    report=slide_rendering.render_and_check(root/'source.pptx',deck,output)
    assert report['status']=='passed'
    assert len(report['pptx_sha256'])==len(report['pdf_sha256'])==64

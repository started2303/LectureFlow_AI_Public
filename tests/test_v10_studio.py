from copy import deepcopy
from zipfile import ZipFile
import pytest
from pptx import Presentation
from app.services.slides import create_pptx
from app.services.slide_revision import replace_slide
from app.services.layout_engine import compose,improve_layout
from app.services.slide_critic import inspect_claims,CriticDecisions
from test_v9_workflow import sample
from test_api import client


def test_repeated_targeted_revision_preserves_all_other_xml_and_every_fact(tmp_path):
    deck,_=sample();source=tmp_path/'original.pptx';create_pptx(deck,source)
    original=deepcopy(deck.model_dump());last=source
    unchanged=[Presentation(source).slides[i]._element.xml for i in (0,2)]
    for number in range(3):
        target=tmp_path/f'revision-{number}.pptx'
        report=replace_slide(last,target,deck,1)
        assert report['unchanged_slide_xml']==2
        with ZipFile(target) as archive:
            assert archive.testzip() is None
            assert len(archive.namelist())==len(set(archive.namelist()))
        prs=Presentation(target)
        assert [prs.slides[i]._element.xml for i in (0,2)]==unchanged
        assert deck.slides[1].bullets[0] in '\n'.join(s.text for s in prs.slides[1].shapes if s.has_text_frame)
        last=target
    assert deck.model_dump()==original


def test_compose_uses_content_without_inventing_a_process_or_orphan_column():
    deck,_=sample();slide=deck.slides[1]
    slide.bullets=['One assertion.','Second assertion.','Third assertion.']
    assert compose(slide).columns==1
    before=slide.model_dump();improved=improve_layout(slide)
    assert improved.bullets==slide.bullets and improved.source_timestamps==slide.source_timestamps
    assert slide.model_dump()==before


def test_critic_uses_deterministic_rejections_and_only_sends_risky_candidates(monkeypatch):
    from app.services import slide_critic
    calls=[]
    def review(items,model):
        calls.append(items)
        return [dict(item_id=i['item_id'],verdict='clear',reason='') for i in items]
    monkeypatch.setattr(slide_critic,'review_scientific',review)
    candidates=[dict(item_id=0,claim='A scalar multiplies every entry in the matrix.',evidence=[]),
        dict(item_id=1,claim='Бір жолдан тұратын матрица жолдық вектор деп аталады.',evidence=[]),
        dict(item_id=2,claim='Subscribe to the channel.',evidence=[])]
    report=inspect_claims(candidates,'local-test-model')
    assert report['reviewed_ids']==[0,1] and len(calls)==1
    assert {f['item_id'] for f in report['findings'] if f['verdict']!='clear'}=={2}


@pytest.mark.parametrize('text',[
    'Третья строка исходной матрицы записывается как второй столбец.',
    'Үшінші жол екінші баған ретінде жазылады.',
    'The third row becomes the second column.',
    'Матрицы умножаются, если столбцы первой равны строкам второй.',
])
def test_matrix_role_claims_cannot_skip_scientific_review(text):
    from app.services.slide_critic import risk_reasons
    assert 'matrix_dimension_or_index_mapping' in risk_reasons(text)


def test_scientific_critic_constrains_cardinality_and_original_ids(monkeypatch):
    from app.services import slide_critic
    def request(schema,prompt,validator,**kwargs):
        actual=kwargs['format_schema']
        assert actual['properties']['decisions']['minItems']==2
        assert actual['properties']['decisions']['maxItems']==2
        assert actual['$defs']['CriticDecision']['properties']['item_id']['enum']==[3,8]
        incomplete=schema(decisions=[dict(item_id=3,verdict='clear')])
        with pytest.raises(ValueError):validator(incomplete)
        value=schema(decisions=[dict(item_id=i,verdict='clear') for i in [3,8]])
        validator(value);return value
    monkeypatch.setattr(slide_critic.llm,'request_json',request)
    result=slide_critic.review_scientific([dict(item_id=i,text='Fixture') for i in [3,8]],'fixture')
    assert [r['item_id'] for r in result]==[3,8]


def test_desktop_shutdown_requires_owner_secret_and_retains_running_work(client,monkeypatch):
    from app import storage
    from app.main import app
    from uuid import uuid4
    stops=[]
    monkeypatch.setenv('LECTUREFLOW_DESKTOP_TOKEN','test-owner-secret')
    monkeypatch.setattr(app.state,'request_shutdown',lambda:stops.append(True),raising=False)
    ready=client.get('/api/desktop/ready').json()
    assert ready['application']=='LectureFlow AI' and ready['active_jobs']==0
    assert client.post('/api/desktop/shutdown').status_code==403
    job=str(uuid4());storage.save(dict(id=job,status='running',stage='cleaning'))
    assert client.post('/api/desktop/shutdown',headers={'X-LectureFlow-Desktop':'test-owner-secret'}).status_code==409
    assert not stops and storage.get(job)['status']=='running'
    storage.update(job,status='completed')
    assert client.post('/api/desktop/shutdown',headers={'X-LectureFlow-Desktop':'test-owner-secret'}).status_code==200
    assert stops==[True]


def test_retry_recovers_raw_checkpoint_when_result_commit_was_interrupted(client,monkeypatch):
    from uuid import uuid4
    from app import storage
    from app.services import jobs
    _,transcript=sample();job=str(uuid4());folder=storage.folder(job);folder.mkdir()
    storage.save(dict(id=job,status='failed',stage='failed',video_file='input.mp4'))
    storage.write_json(folder/'original-transcript.json',transcript.model_dump())
    before=(folder/'original-transcript.json').read_bytes();calls=[]
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    response=client.post(f'/api/jobs/{job}/retry')
    assert response.status_code==202 and response.json()['resumed_transcript']
    assert calls==[(job,True,True)]
    assert (folder/'original-transcript.json').read_bytes()==before


def test_cleaning_checkpoint_is_revalidated_and_modified_input_cannot_reuse_it(tmp_path,monkeypatch):
    from app.services import checkpoints,cleaning
    from app.models.content import CleanBatch,CleanItem,Review
    from app.models.schemas import Segment,Transcript
    context=dict(directory=tmp_path,policy=dict(test='isolated-unit-control'))
    monkeypatch.setattr(checkpoints,'cleaning_context',lambda *args:context)
    calls=[]
    def generate(schema,prompt,validator,**kwargs):
        calls.append(prompt)
        value=CleanBatch(segments=[CleanItem(source_id=0,text='Матрица состоит из строк и столбцов.',uncertain=False,reason='')])
        validator(value);return value
    monkeypatch.setattr(cleaning,'request_json',generate)
    monkeypatch.setattr(cleaning,'review_claims',lambda *a,**k:Review(issues=[]))
    raw=Transcript(language='ru',device='fixture',model='fixture',segments=[Segment(start=0,end=3,text='Матрица состоит из строк и столбцов.')])
    original=raw.model_dump()
    first,_=cleaning.clean_transcript(raw);second,_=cleaning.clean_transcript(raw)
    assert len(calls)==1 and first==second and raw.model_dump()==original
    # A checksummed but structurally invalid cached response is rejected.
    path=next((tmp_path/'cleaning-checkpoints').glob('*.json'))
    payload=checkpoints.read(path);payload['draft']['segments'][0]['source_id']=9
    from app import storage
    storage.write_json(path,dict(version=1,payload=payload,sha256=checkpoints.digest(payload)))
    cleaning.clean_transcript(raw)
    assert len(calls)==2
    raw.segments[0].start=.1
    cleaning.clean_transcript(raw)
    assert len(calls)==3


def test_automatic_recovery_is_bounded_and_does_not_retry_quality_failures(client,monkeypatch):
    from uuid import uuid4
    from app import storage
    from app.services import jobs
    _,transcript=sample();ids=[];calls=[]
    for status,error,budget in [('failed','server_restarted',0),('failed','server_restarted',2),('needs_review','content_quality',0)]:
        job=str(uuid4());ids.append(job);folder=storage.folder(job);folder.mkdir()
        storage.save(dict(id=job,status=status,stage='interrupted',failed_stage='transcription',error_code=error,automatic_resume_attempts=budget))
        storage.write_json(folder/'result.json',dict(transcript=transcript.model_dump()))
    monkeypatch.setattr(jobs,'submit',lambda *args:calls.append(args))
    assert jobs.resume_interrupted(ids)==[ids[0]]
    assert calls==[(ids[0],True,True)] and storage.get(ids[0])['automatic_resume_attempts']==1
    assert storage.get(ids[1])['status']=='failed' and storage.get(ids[2])['status']=='needs_review'

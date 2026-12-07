"""Тест деректері нақты ASR не аударма сапасын дәлелдемейді."""
from uuid import uuid4
import pytest
from app import storage
from app.config import settings
from app.models.schemas import Deck,Transcript,Segment
from app.models.content import QualityError
from app.services import jobs,llm
from app.services.languages import check_script,verify_deck_language
from test_api import client


@pytest.mark.parametrize('cue',[
    'Дәрістегі есеп: хабар көлемі',
    'хабарда жиырма символ бар',
    'Тұрақты ұзындықты кодта бір символға алты бит қажет',
])
def test_kazakh_cue_accepts_inflection_without_fixed_phrase_list(cue):
    from app.services.languages import kazakh_cue_markers
    assert len(kazakh_cue_markers(cue))>=2


@pytest.mark.parametrize('cue',['Алфавит символ бит','Размер сообщения равен двадцати символам','Матрица бар'])
def test_shared_terms_and_single_particle_are_not_kazakh_evidence(cue):
    from app.services.languages import kazakh_cue_markers
    assert len(kazakh_cue_markers(cue))<2


def test_reassessment_still_requires_a_literal_quote(monkeypatch):
    from app.services.languages import reassess_language
    def request(schema,prompt,validator,**kwargs):
        value=schema(language='kk',cue='Дәрістегі есеп: хабар көлемі')
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    with pytest.raises(ValueError,match='literal phrase'):
        reassess_language({'text':'Размер сообщения равен двадцати символам.'})


def test_kazakh_quote_does_not_hide_full_russian_sentence(monkeypatch):
    from app.services.languages import reassess_language,conflicting_prose
    text='Хабарда жиырма символ бар. Размер сообщения рассчитывается по числу символов и длине кода.'
    monkeypatch.setattr(llm,'request_json',lambda *a,**k:pytest.fail('Explicit mixed prose needs no model retry'))
    assert conflicting_prose(text,'kk')
    assert reassess_language({'text':text}).language=='mixed'
    assert not conflicting_prose('Тұрақты ұзындықты кодта бір символға 6 бит қажет. I = K × i; N = 64.','kk')


@pytest.mark.parametrize('speech',['auto','kk','ru','en'])
@pytest.mark.parametrize('presentation',['kk','ru','en','source'])
def test_language_options_reach_persisted_job(client,monkeypatch,speech,presentation):
    calls=[]
    monkeypatch.setattr(jobs,'submit',lambda job_id,*a:calls.append(job_id))
    response=client.post('/api/jobs',files={'file':('fixture.mp4',b'fixture')},
                         data={'speech_language':speech,'presentation_language':presentation})
    assert response.status_code==202
    job=storage.get(response.json()['job_id'])
    assert (job['speech_language'],job['presentation_language'])==(speech,presentation)
    assert calls==[job['id']]


@pytest.mark.parametrize(('language','text'),[
    ('ru','Матрицаның өлшемі оның жолдары мен бағандарының санын көрсетеді.'),
    ('en','Размер матрицы определяется числом строк и столбцов.'),
    ('kk','A matrix is a rectangular arrangement of numerical entries.'),
])
def test_wrong_script_or_kazakh_in_russian_output_is_blocked(language,text):
    with pytest.raises(ValueError,match='Output language'):check_script(text,language)


def deck():
    return Deck(lecture_title='Matrix structure',language='en',keywords=['matrix'],slides=[
        dict(title='Matrix structure',summary='The matrix arranges entries in a rectangle.',bullets=['Rows and columns locate entries.'],source_timestamps=[0]),
        dict(title='Matrix dimensions',summary='Dimensions describe the size of an array.',bullets=['Count the rows and the columns.'],source_timestamps=[2])])


def test_actual_language_verdict_cannot_be_replaced_by_deck_metadata(monkeypatch):
    def request(schema,prompt,validator,**kwargs):
        value=schema(slides=[dict(slide_index=0,language='en'),dict(slide_index=1,language='ru')])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    with pytest.raises(ValueError,match=r'Slides \[2\]'):verify_deck_language(deck())


def test_language_check_requires_exactly_one_verdict_per_slide(monkeypatch):
    def request(schema,prompt,validator,**kwargs):
        value=schema(slides=[dict(slide_index=0,language='en'),dict(slide_index=0,language='en')])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    with pytest.raises(ValueError,match='exactly once'):verify_deck_language(deck())


def test_verifier_grammar_prevents_omitted_items_without_weakening_evidence(monkeypatch):
    from app.models.content import GroundedDecisions
    def request(schema,prompt,validator,**kwargs):
        assert schema==GroundedDecisions
        grammar=kwargs['format_schema']
        branches=grammar['$defs']['GroundedDecision']['anyOf']
        assert all(branch['properties']['item_id']['enum']==[7,26] for branch in branches)
        assert branches[0]['properties']['verdict']['const']=='supported'
        assert branches[0]['properties']['reason']['const']=='Source supported.'
        assert branches[1]['properties']['verdict']['enum']==['unsupported','unclear']
        assert all(branch['properties']['evidence_ids']['items']['enum']==[0,1] for branch in branches)
        assert grammar['properties']['decisions']['minItems']==grammar['properties']['decisions']['maxItems']==2
        value=schema(decisions=[dict(item_id=7,verdict='supported',reason='Fixture',evidence_ids=[999]),
                               dict(item_id=26,verdict='unsupported',reason='Fixture',evidence_ids=[])])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    review=llm.review_claims([dict(item_id=7,claim='Fixture',evidence=['Source']),dict(item_id=26,claim='Other',evidence=['Other source'])])
    assert {item.item_id for item in review.issues}=={7,26}


def test_repeated_source_words_do_not_shift_later_evidence_ids(monkeypatch):
    import json
    def request(schema,prompt,validator,**kwargs):
        entries=json.loads(prompt[prompt.index('[{"item_id"'):])
        assert [[s['evidence_id'] for s in e['evidence']] for e in entries]==[[0],[1],[2]]
        value=schema(decisions=[dict(item_id=i,verdict='supported',reason='Fixture',evidence_ids=[i]) for i in range(3)])
        validator(value);return value
    monkeypatch.setattr(llm,'request_json',request)
    review=llm.review_claims([dict(item_id=i,claim='Fixture',evidence=[source]) for i,source in enumerate(['Repeated phrase','Repeated phrase','Different phrase'])])
    assert not review.issues


def test_russian_transcript_is_not_translated_to_presentation_language(client,monkeypatch):
    job_id=str(uuid4());directory=storage.folder(job_id);directory.mkdir()
    raw=Transcript(language='ru',device='fixture',model='fixture',segments=[Segment(start=0,end=2,text='Матрица содержит строки и столбцы.')])
    storage.save(dict(id=job_id,status='queued',presentation_language='en'))
    storage.write_json(directory/'original-transcript.json',raw.model_dump())
    before=(directory/'original-transcript.json').read_bytes()
    storage.write_json(directory/'result.json',dict(raw_transcript=raw.model_dump(),transcript=raw.model_dump(),cleaning_complete=False))
    def clean(value,*a,**kw):
        assert kw['target_language']=='ru'
        return value,[]
    def stop(*a):raise QualityError('Stop before model inference in this fixture')
    monkeypatch.setattr(jobs,'clean_transcript',clean)
    monkeypatch.setattr(jobs,'transcript_gate',lambda *a:None)
    monkeypatch.setattr(jobs,'extract_content',stop)
    jobs.process(job_id,True)
    assert jobs.read_result(job_id)['transcript']['language']=='ru'
    assert (directory/'original-transcript.json').read_bytes()==before


def test_render_never_extracts_frames_by_default_even_for_old_decks(client,monkeypatch):
    job_id=str(uuid4());storage.folder(job_id).mkdir()
    storage.save(dict(id=job_id,status='completed',video_file='input.mp4'))
    value=deck();value.slides[0].image_timestamp=1
    monkeypatch.setattr(settings,'allow_video_frames',False)
    monkeypatch.setattr(jobs.video,'extract_frame',lambda *a:pytest.fail('Unreviewed frame must never be extracted'))
    captures=[]
    def fake_export(deck,path,images,*args):
        captures.append(images);path.write_bytes(b'Explicit export fixture, not an actual PPTX')
    monkeypatch.setattr(jobs,'create_pptx',fake_export)
    jobs.render(job_id,value)
    assert captures==[{}]


def test_pptx_footer_uses_output_language(tmp_path):
    from pptx import Presentation
    from app.services.slides import create_pptx
    path=tmp_path/'english.pptx';create_pptx(deck(),path)
    text=' '.join(shape.text for slide in Presentation(path).slides for shape in slide.shapes if shape.has_text_frame)
    assert 'From the lecture' in text and 'Source:' in text and 'Дереккөз' not in text


def test_generated_cover_is_separate_from_supported_educational_claims(tmp_path,monkeypatch):
    from app.models.content import Concept,VerifiedLecture,SemanticDeck,Review
    from app.services import content,languages
    from app.services.slides import create_pptx
    from pptx import Presentation
    sources=[
        'A matrix is a rectangular array of numerical entries arranged in rows and columns.',
        'Dimensions describe the number of rows and the number of columns in a matrix.',
        'Scalar multiplication multiplies each entry by the same scalar and preserves its position.']
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[
        Segment(start=i*2,end=i*2+2,text=s) for i,s in enumerate(sources)])
    facts=VerifiedLecture(language='en',excluded_segments=[],concepts=[
        Concept(id=i,name=name,explanation=sources[i],source_ids=[i],source_timestamps=[i*2],source_quotes=[sources[i]])
        for i,name in enumerate(['Matrix structure','Dimensions','Scalar multiplication'])])
    rows=[
        ('Matrix structure','Rows and columns organize numerical information.',['A matrix stores entries in a rectangular array.','Rows and columns identify each entry.']),
        ('Dimensions','The size describes the structure of a matrix.',['Dimensions count the rows of a matrix.','The column count completes its dimensions.']),
        ('Scalar multiplication','A scalar changes values while keeping their positions.',['Scalar multiplication acts on each entry.','Positions remain fixed during scalar multiplication.'])]
    plan=SemanticDeck(lecture_title='An introduction to matrices',slides=[
        dict(title=title,main_idea=idea,layout='explanation',bullets=[dict(text=b,concept_ids=[i]) for b in bullets])
        for i,(title,idea,bullets) in enumerate(rows)])
    def request(schema,prompt,validator,**kwargs):
        assert schema==SemanticDeck
        assert 'Russian' not in kwargs['system'] and 'English' in kwargs['system']
        assert 'title' not in kwargs['format_schema']['$defs']['SemanticSlide']['properties']['layout']['enum']
        validator(plan);return plan
    monkeypatch.setattr(content,'request_json',request)
    monkeypatch.setattr(content,'review_claims',lambda *a,**k:Review(issues=[]))
    monkeypatch.setattr(languages,'verify_deck_language',lambda deck:dict(status='passed',requested='en'))
    value,report=content.generate_deck(facts,transcript,'en')
    assert len(value.slides)==4 and value.slides[0].layout=='title'
    assert value.slides[0].title==plan.lecture_title and not value.slides[0].bullets
    assert value.slides[1].bullets==rows[0][2]
    output=tmp_path/'cover.pptx';create_pptx(value,output)
    cover=' '.join(s.text for s in Presentation(output).slides[0].shapes if s.has_text_frame)
    assert plan.lecture_title in cover and rows[0][2][0] not in cover


def test_duplicate_title_repair_preserves_claims_and_source_ownership(monkeypatch):
    from types import SimpleNamespace as NS
    from app.models.content import SemanticDeck,SlideTitle
    from app.services import content
    plan=SemanticDeck(lecture_title='Matrix concepts',slides=[dict(title='Structure',main_idea='A supported fixture summary.',
        bullets=[dict(text='A supported fixture point.',concept_ids=[i]),dict(text='A separate fixture detail.',concept_ids=[i])]) for i in range(2)])
    evidence=NS(concepts=[NS(id=i,name='Matrix operations',explanation='Matrix operations use entries.',source_quotes=['Matrix operations use entries.']) for i in range(2)])
    before=[[b.model_dump() for b in s.bullets] for s in plan.slides]
    def request(schema,prompt,validator,**kwargs):
        assert schema==SlideTitle
        value=SlideTitle(title='Matrix operations');validator(value);return value
    monkeypatch.setattr(content,'request_json',request)
    content.repair_duplicate_titles(plan,evidence,'en')
    assert [s.title for s in plan.slides]==['Structure','Matrix operations']
    assert [[b.model_dump() for b in s.bullets] for s in plan.slides]==before

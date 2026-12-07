"""Safety/provenance regressions. Fixtures do not prove real ASR quality."""
from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4
import json
import pytest
from app import storage
from app.config import settings
from app.models.schemas import Deck,Slide,Transcript,Segment
from app.models.content import EducationalContent,KnowledgeCitation
from app.services.content import evidence_groups
from app.services.recovery import aligned_candidate,select_consensus
from app.services.education import exact_example,append_to_deck
from app.services.llm import validate_sources
from test_api import client


def test_windows_json_replace_retries_and_keeps_previous_document(tmp_path,monkeypatch):
    target=tmp_path/'result.json';target.write_text('{"old":true}',encoding='utf-8')
    original=Path.replace;attempts=[]
    def replace(self,dest):
        if Path(dest)==target:
            attempts.append(1)
            if len(attempts)<3:
                assert json.loads(target.read_text())=={'old':True}
                raise PermissionError('Windows reader temporarily holds the destination')
        return original(self,dest)
    monkeypatch.setattr(Path,'replace',replace)
    storage.write_json(target,{'new':True})
    assert len(attempts)==3 and json.loads(target.read_text())=={'new':True}
    assert not list(tmp_path.glob('*.tmp'))


def test_cleanup_is_opt_in_and_preserves_user_outputs(client,monkeypatch):
    monkeypatch.setattr(settings,'automatic_cleanup',False)
    job_id=str(uuid4());directory=storage.folder(job_id);directory.mkdir()
    (directory/'presentation.pptx').write_bytes(b'fixture')
    storage.save(dict(id=job_id,status='completed'))
    with storage.connect() as db:db.execute('UPDATE jobs SET updated=0 WHERE id=?',(job_id,))
    storage.cleanup()
    assert storage.get(job_id) and (directory/'presentation.pptx').is_file()


def test_evidence_partition_preserves_all_sources_and_never_exceeds_eight():
    concepts={0:NS(source_ids=list(range(6))),1:NS(source_ids=[6,7]),2:NS(source_ids=[8,9,10]),3:NS(source_ids=[10,11])}
    groups=evidence_groups([0,1,2,3],concepts)
    assert groups==[[0,1],[2,3]]
    assert {x for g in groups for i in g for x in concepts[i].source_ids}==set(range(12))
    assert all(len({x for i in g for x in concepts[i].source_ids})<=8 for g in groups)


def test_reanalysis_alignment_cannot_copy_neighboring_words():
    hypothesis=NS(model='fixture',device='fixture',segments=[NS(words=[
        dict(start=0,end=1,word=' neighbor',probability=.99),
        dict(start=2,end=3,word=' target',probability=.9),
        dict(start=4,end=5,word=' neighbor',probability=.99)])])
    candidate=aligned_candidate(hypothesis,12,13,10)
    assert candidate['text']=='target' and candidate['words'][0]['start']==12


def test_acoustic_consensus_refuses_conflicting_digits_and_low_confidence():
    word=dict(word=' test',probability=.9,start=0,end=1)
    a=dict(text='Матрица 2',words=[word],word_probability=.9)
    b=dict(text='Матрица 3',words=[word],word_probability=.95)
    assert select_consensus([a,b])[0] is None
    b['text']=a['text'];b['word_probability']=.4
    assert select_consensus([a,b])[0] is None
    b['word_probability']=.91
    assert select_consensus([a,b])[0] is b


@pytest.mark.parametrize(('left','right'),[
    ('2 + 3','2 − 3'),('2 = 3','2 ≠ 3'),('2 < 3','2 > 3'),
    ('2 × 3','2 ÷ 3'),('x²','x³'),('2 - 3','2 + 3'),
])
def test_acoustic_consensus_refuses_conflicting_mathematical_notation(left,right):
    prefix='Матрицалар туралы дәрісте берілген математикалық өрнек: '
    def candidate(text):
        return dict(text=prefix+text,words=[dict(word=text,probability=.95,start=0,end=1)],word_probability=.95)
    assert select_consensus([candidate(left),candidate(right)])[0] is None
    assert select_consensus([candidate(left),candidate(left)])[0] is not None


def citation():
    return KnowledgeCitation(source_id='fixture',title='Source fixture',url='https://openstax.org/books/college-algebra-2e/pages/7-5-matrices-and-matrix-operations',snapshot_sha256='a'*64,excerpt='A matrix is a rectangular array of numbers.',license='Test fixture')


def test_extra_math_is_calculated_not_attributed_to_the_lecturer():
    example=exact_example('matrices',[0],citation())
    assert example.matrix==[[2,-1],[0,3]] and example.result_matrix==[[4,-2],[0,6]]
    assert example.origin=='supplement' and 'SymPy' in example.verification
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Матрица туралы дәріс'),Segment(start=2,end=4,text='Жолдар мен бағандар')])
    deck=Deck(lecture_title='Матрица',language='kk',keywords=['матрица'],slides=[
        Slide(title='Матрица',summary='Мазмұн',bullets=['Матрица туралы дәріс'],source_timestamps=[0]),
        Slide(title='Құрылым',summary='Мазмұн',bullets=['Жолдар мен бағандар'],source_timestamps=[2])])
    education=EducationalContent(additions=[example]);append_to_deck(deck,education)
    extra=next(s for s in deck.slides if s.origin=='supplement')
    assert len(deck.slides)==3
    validate_sources(deck,transcript,education)
    extra.matrix[0][0]=999
    with pytest.raises(ValueError):validate_sources(deck,transcript,education)


def test_supplement_provenance_cannot_be_forged():
    slide=Slide(title='Қосымша',summary='Түсіндірме',bullets=['Source fixture'],origin='supplement',educational_ids=['missing'],citations=['https://example.com'])
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Different source fact')])
    deck=Deck(lecture_title='Fixture',language='kk',keywords=['test'],slides=[slide,Slide(title='Lecture',summary='Source',bullets=['Different source fact'],source_timestamps=[0])])
    with pytest.raises(ValueError,match='registry'):validate_sources(deck,transcript,EducationalContent())


def test_supplement_cannot_claim_teacher_timestamps():
    with pytest.raises(ValueError,match='provenance'):
        Slide(title='Extra',summary='Extra source',bullets=['Supplement'],origin='supplement',source_timestamps=[0],educational_ids=['a'],citations=['https://example.com'])


def test_overloaded_storyboard_is_automatically_split_with_complete_evidence(monkeypatch):
    from app.models.content import Concept,SemanticDeck,SemanticSlide,VerifiedLecture
    from app.services.content import repair_evidence_budget
    concepts=[Concept(id=i,name='Concept '+str(i),explanation='Objects have an ordered structure.',
        source_ids=list(range(i*8,(i+1)*8)),source_timestamps=list(range(i*8,(i+1)*8)),
        source_quotes=['Objects have an ordered structure.']*8) for i in range(3)]
    def slide(ids,title):return SemanticSlide(title=title,main_idea='An overall structural topic.',bullets=[
        dict(text='Objects have an ordered structure.',concept_ids=[ids[0]]),
        dict(text='The ordered structure contains objects.',concept_ids=[ids[-1]])])
    plan=SemanticDeck(lecture_title='Structural fixture',slides=[slide([0,1],'Overloaded'),slide([2],'Separate')])
    groups=[]
    def request(schema,prompt,validator,**kwargs):
        group=kwargs['format_schema']['$defs']['BulletDraft']['properties']['concept_ids']['items']['enum']
        groups.append(group);value=slide(group,'Split '+str(group[0]));validator(value);return value
    monkeypatch.setattr('app.services.content.request_json',request)
    content=VerifiedLecture(language='en',concepts=concepts,excluded_segments=[])
    repair_evidence_budget(plan,content,'en')
    assert groups==[[0],[1]] and len(plan.slides)==3
    assert all(len({s for b in item.bullets for c in b.concept_ids for s in concepts[c].source_ids})<=8 for item in plan.slides)
    assert {i for item in plan.slides for b in item.bullets for i in b.concept_ids}=={0,1,2}


def test_optional_progress_io_failure_cannot_kill_asr(tmp_path,monkeypatch):
    import wave
    from app.services import asr_worker
    audio=tmp_path/'audio.wav';output=tmp_path/'result.json'
    with wave.open(str(audio),'wb') as stream:
        stream.setparams((1,2,16000,0,'NONE','not compressed'));stream.writeframes(b'\0\0'*16000)
    class Model:
        def __init__(self,*a,**kw):pass
        def transcribe(self,*a,**kw):return [NS(start=0,end=1,text='Fixture speech')],NS(language='kk')
    original=storage.write_json
    def write(path,value):
        if path.name=='asr-progress.json':raise PermissionError('Telemetry reader lock')
        return original(path,value)
    monkeypatch.setattr(storage,'write_json',write)
    monkeypatch.setattr(asr_worker,'WhisperModel',Model)
    monkeypatch.setattr(settings,'asr_kazakh_model','')
    monkeypatch.setattr('sys.argv',['worker','fixture-model',str(audio),str(output),'kk','cuda'])
    asr_worker.main()
    assert Transcript.model_validate_json(output.read_text(encoding='utf-8')).segments[0].text=='Fixture speech'

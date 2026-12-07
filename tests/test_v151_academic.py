"""Source/coverage/cache regressions. These synthetic fixtures prove no ASR accuracy."""
import json
from pathlib import Path
from PIL import Image,ImageDraw
from app.models.claims import AtomicClaim,LearningUnit
from app.models.content import VerifiedLecture,EducationalContent
from app.models.schemas import Transcript,Segment,Deck,Slide
from app.services import lecture_coverage,study,visual_evidence,render_cache


def registry():
    texts=['A binary digit distinguishes two alternatives.','Five binary digits distinguish thirty two alternatives.',
           'A fixed length code uses five binary digits per symbol.']
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[Segment(start=i*10,end=i*10+8,text=t) for i,t in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=t,topic='Binary representation',kind='definition',source_ids=[i],
        source_quotes=[t],source_timestamps=[i*10]) for i,t in enumerate(texts)]
    return transcript,VerifiedLecture(language='en',concepts=[],claims=claims,excluded_segments=[])


def test_definition_does_not_hide_missing_algorithm_or_example():
    transcript,content=registry()
    content.learning_units=[LearningUnit(title='Binary representation',kind='definition',source_ids=[0]),
        LearningUnit(title='Code construction',kind='algorithm',source_ids=[1])]
    report=lecture_coverage.analyze(content,transcript)
    assert report['covered_units']==1 and report['missing_units']==1
    assert report['missing_source_ids']==[1]


def test_slide_coverage_detects_accepted_claim_left_out_of_deck():
    transcript,content=registry()
    content.learning_units=[LearningUnit(title='Fixed length code',kind='definition',source_ids=[2])]
    deck=Deck(lecture_title='Binary representation',language='en',keywords=['binary'],slides=[
        Slide(title='Binary representation',layout='title',source_timestamps=[0]),
        Slide(title='Binary digit',bullets=[content.claims[0].text],source_timestamps=[0],claim_ids=[0])])
    assert lecture_coverage.analyze(content,transcript,deck)['missing_units']==1


def test_notes_keep_full_verified_registry_independent_of_slide_selection():
    transcript,content=registry();education=EducationalContent(language='en')
    deck=Deck(lecture_title='Binary representation',language='en',keywords=['binary'],slides=[
        Slide(title='Binary representation',layout='title',source_timestamps=[0]),
        Slide(title='Binary digit',bullets=[content.claims[0].text],source_timestamps=[0],claim_ids=[0])])
    result=dict(deck=deck.model_dump(),transcript=transcript.model_dump(),verified_content=content.model_dump(),
                educational_content=education.model_dump(),quality={})
    value=study.build(result)
    assert [t for s in value['sections'] for t in s['text']]==[c.text for c in content.claims]
    assert value['sections'][0]['source_timestamps']==[0,10,20]
    assert len(value['sections'][0]['source_excerpts'])==3


def test_frame_selection_ignores_static_or_blank_images_and_respects_budget(tmp_path):
    paths=[]
    for index in range(12):
        path=tmp_path/f'{index:02}.jpg';im=Image.new('RGB',(256,144),'white')
        if index>=2:
            draw=ImageDraw.Draw(im)
            for x in range(10,240,20):draw.rectangle((x,10,x+5,120),fill='black')
        im.save(path);paths.append(path)
    selected=visual_evidence.informative(paths,3)
    assert len(selected)==1 and selected[0][1]==2


def test_render_cache_rejects_any_tampered_artifact(tmp_path):
    deck=Deck(lecture_title='Binary',language='en',keywords=['binary'],slides=[
        Slide(title='Binary',layout='title',source_timestamps=[0]),
        Slide(title='Digits',bullets=['A bit has two possible values.'],source_timestamps=[1])])
    preview=tmp_path/'preview';preview.mkdir()
    for name in render_cache.files(deck):
        path=tmp_path/name if name.endswith('.pptx') else preview/name
        path.write_bytes(b'Export cache fixture, not a real PDF or PPTX')
    (preview/'render-report.json').write_text(json.dumps(dict(status='passed',pages=[{},{}])),encoding='utf-8')
    render_cache.save(tmp_path,'fixture',deck)
    (tmp_path/'export-cache/fixture/slide-1.png').write_bytes(b'Corrupted cached bytes')
    assert render_cache.restore(tmp_path,'fixture',deck) is None


def test_distinct_timestamps_change_export_key():
    deck=Deck(lecture_title='Binary',language='en',keywords=['binary'],slides=[
        Slide(title='Binary',layout='title',source_timestamps=[0]),
        Slide(title='Digits',bullets=['A bit has two possible values.'],source_timestamps=[1])])
    before=render_cache.key(deck,'http://127.0.0.1:8000/workspace?job=fixture')
    deck.slides[1].source_timestamps=[2]
    assert render_cache.key(deck,'http://127.0.0.1:8000/workspace?job=fixture')!=before

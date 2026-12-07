from app.models.content import KnowledgeCitation
from app.models.schemas import Deck,Slide
from app.services.education import information_framework,information_conclusion,append_to_deck
from app.models.content import EducationalContent
from app.services.llm import validate_sources
from app.models.schemas import Transcript,Segment
import pytest


@pytest.mark.parametrize('language',['kk','ru','en'])
def test_framework_and_conclusion_keep_separate_checked_provenance(language):
    citation=KnowledgeCitation(source_id='fixture',title='Fixture',url='https://example.org',
        snapshot_sha256='a'*64,excerpt='A test fixture, not downloaded evidence.',license='fixture')
    education=EducationalContent(language=language,additions=[
        information_framework([0],citation,language),information_conclusion([0],citation,language)])
    deck=Deck(lecture_title='Alphabet',language=language,keywords=['alphabet'],slides=[
        Slide(title='Alphabet',layout='title',source_timestamps=[0]),
        Slide(title='Symbols',layout='definition',bullets=['Alphabet'],source_timestamps=[0])])
    transcript=Transcript(language=language,model='fixture',device='fixture',segments=[Segment(start=0,end=1,text='Alphabet')])
    deck=append_to_deck(deck,education)
    assert [s.layout for s in deck.slides]==['title','definition','formula','conclusion']
    assert all(s.origin=='supplement' and not s.source_timestamps for s in deck.slides[2:])
    validate_sources(deck,transcript,education)
    deck.slides[2].formula='I = K + i'
    with pytest.raises(ValueError,match='formula changed'):validate_sources(deck,transcript,education)


def test_short_given_can_join_its_example_but_distinct_topics_remain_separate():
    from app.models.claims import ClaimPlan
    from app.services.presentation_design import compact_plan
    plan=ClaimPlan(lecture_title='Information',slides=[dict(title='Lecture example',claim_ids=[0]),
        dict(title='Message length',claim_ids=[1]),dict(title='Byte conversion',claim_ids=[2])])
    texts={0:'A message contains twenty symbols from an alphabet of sixty four symbols.',
           1:'The message length in this example is twenty symbols.',
           2:'One byte contains eight bits.'}
    result=compact_plan(plan,texts,{0:[10],1:[11],2:[12]})
    assert [s.claim_ids for s in result.slides]==[[0,1],[2]]

"""Фикстура ұғымдардың жоғалмауын тексереді, ASR дәлдігін емес."""
from app.models.schemas import Transcript,Segment
from app.models.content import ConceptBatch,Review
from app.services import content


def test_same_topic_name_does_not_discard_later_distinct_facts(monkeypatch):
    facts=['A matrix arranges numerical entries in rows and columns.',
           'Matrix addition combines corresponding entries.',
           'A scalar multiplies every entry of the matrix.']
    raw=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=i*10,end=i*10+8,text=fact+' source context'*170) for i,fact in enumerate(facts)])
    calls=[]
    def request(schema,prompt,validator,**kwargs):
        index=len(calls);calls.append(index)
        value=ConceptBatch(concepts=[dict(name='Matrix',explanation=facts[index],source_ids=[index])])
        validator(value);return value
    monkeypatch.setattr(content,'request_json',request)
    monkeypatch.setattr(content,'review_claims',lambda *a,**k:Review(issues=[]))
    value=content.extract_content(raw)
    assert [c.explanation for c in value.concepts]==facts
    assert [c.source_timestamps for c in value.concepts]==[[0],[10],[20]]


def test_missing_verified_ending_is_blocked_before_slide_inference(monkeypatch):
    import pytest
    from app.models.content import Concept,VerifiedLecture,QualityError
    quote='A matrix arranges entries in rows and columns. '*5
    raw=Transcript(language='en',model='fixture',device='fixture',segments=[
        Segment(start=i*10,end=i*10+8,text=quote) for i in range(3)])
    facts=VerifiedLecture(language='en',excluded_segments=[],concepts=[
        Concept(id=0,name='Matrix',explanation=quote,source_ids=[0],source_timestamps=[0],source_quotes=[quote])])
    monkeypatch.setattr(content,'request_json',lambda *a,**k:pytest.fail('Do not invent content for a missing section'))
    with pytest.raises(QualityError,match='No verified concepts represent'):
        content.generate_deck(facts,raw,'en')

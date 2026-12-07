"""Акустикалық қалпына келтіруден кейін қабылданған түзетулер жоғалмайды."""
import pytest
from app.models.schemas import Transcript,Segment
from app.models.content import CleanBatch,Review
from app.services import cleaning


def test_selective_cleaning_uses_original_ids_and_keeps_other_segments(monkeypatch):
    raw=Transcript(language='ru',device='fixture',model='fixture',segments=[
        Segment(start=0,end=2,text='Первая часть уже исправлена.'),Segment(start=2,end=4,text='Вторая часть восстановлена.')])
    def request(schema,prompt,validator,**kw):
        assert kw['format_schema']['$defs']['CleanItem']['properties']['source_id']['enum']==[1]
        value=CleanBatch(segments=[dict(source_id=1,text='Вторая часть восстановлена.',uncertain=False,reason='')])
        validator(value);return value
    monkeypatch.setattr(cleaning,'request_json',request)
    monkeypatch.setattr(cleaning,'review_claims',lambda *a,**k:Review(issues=[]))
    corrected,audit=cleaning.clean_transcript(raw,indices=[1])
    assert corrected.segments[0]==raw.segments[0] and [r['source_id'] for r in audit]==[1]


def test_merging_new_intervals_preserves_first_pass_corrections():
    previous=Transcript(language='ru',device='fixture',model='fixture',segments=[
        Segment(start=0,end=2,text='Исправленная орфография.'),Segment(start=2,end=4,text='Неясный фрагмент.',needs_review=True)])
    baseline=previous.model_copy(deep=True)
    baseline.segments[0].text='Старая ошибочная орфография.'
    baseline.segments[1].text='Восстановленный фрагмент.';baseline.segments[1].needs_review=False
    merged=cleaning.merge_corrections(previous,baseline,[1])
    assert merged.segments[0].text=='Исправленная орфография.'
    assert merged.segments[1].text=='Восстановленный фрагмент.' and not merged.segments[1].needs_review
    assert previous.segments[1].needs_review
    baseline.segments[1].end=5
    with pytest.raises(ValueError,match='timestamps'):cleaning.merge_corrections(previous,baseline,[1])


def test_unsupported_cleaning_expansion_is_blocked_even_when_model_review_accepts(monkeypatch):
    raw=Transcript(language='ru',device='fixture',model='fixture',segments=[Segment(start=0,end=2,text='Матрицей называется таблица чисел.')])
    def request(schema,prompt,validator,**kw):
        value=CleanBatch(segments=[dict(source_id=0,text='Матрица используется в вычислительной технике.',uncertain=False,reason='')])
        validator(value);return value
    monkeypatch.setattr(cleaning,'request_json',request)
    monkeypatch.setattr(cleaning,'review_claims',lambda *a,**k:Review(issues=[]))
    result,audit=cleaning.clean_transcript(raw)
    assert result.segments[0].text==raw.segments[0].text and not result.segments[0].needs_review
    assert audit[0]['vocabulary_rejected'] and not audit[0]['review_rejected']

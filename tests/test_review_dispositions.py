"""Draft path: units lost only to the critic or the lexical check become
needs_review dispositions; everything else still blocks. Notes are marked,
the presentation is a DRAFT, the verified export is never produced."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import storage
from app.models.claims import LearningUnit
from app.models.content import CandidateRejection, ReviewDisposition
from app.models.schemas import Segment, Transcript
from app.services import atomic_content, jobs
from app.services.lecture_coverage import analyze
from app.services.source_disposition import note_sections
from test_api import client  # noqa: F401

S27 = 'Каждый элемент в матрице делим на 3.'


def lecture():
    texts = ['Матрица — это прямоугольная таблица чисел, записанных в строки и столбцы.'] * 30
    texts[27] = S27
    return Transcript(language='ru', model='f', device='f', segments=[Segment(start=i * 4.0, end=i * 4.0 + 3, text=x) for i, x in enumerate(texts)])


def unit(ids, kind='algorithm', title='Деление элементов матрицы'):
    return dict(source_ids=ids, kind=kind, title=title)


def rejection(ids, cause, text='Каждый элемент матрицы делится на 3.', reason='qwen3:8b: scientifically incorrect'):
    return CandidateRejection(source_ids=ids, text=text, cause=cause, reason=reason)


@pytest.mark.parametrize('causes,draftable', [
    (['critic'], True),
    (['lexical'], True),
    (['critic', 'evidence'], True),            # one proposal was lost to the critic
    (['critic', 'formal_error'], False),       # a proven mathematical error blocks
    (['evidence'], False),                     # deterministic evidence failure only
    (['review'], False),                       # entailment review only
    ([], False),                               # nobody proposed a claim
])
def test_only_critic_or_lexical_losses_become_dispositions(causes, draftable):
    t = lecture()
    dispositions, blockers = atomic_content.review_dispositions([unit([27])], [rejection([27], c) for c in causes], t)
    assert bool(dispositions) is draftable and bool(blockers) is not draftable
    if draftable:
        d = dispositions[0]
        assert d.status == 'needs_review' and d.source_ids == [27] and d.source_quotes == [S27] and d.source_timestamps == [108.0]
        assert d.rejected_texts == ['Каждый элемент матрицы делится на 3.'] and set(d.causes) <= {'critic', 'lexical'}
    else:
        assert blockers[0]['source_ids'] == [27]


def test_rejections_on_other_segments_never_excuse_a_unit():
    _, blockers = atomic_content.review_dispositions([unit([27])], [rejection([26], 'critic')], lecture())
    assert blockers and blockers[0]['reason'] == 'no claim was proposed'


def _disposition():
    return ReviewDisposition(unit_title='Деление элементов матрицы', unit_kind='algorithm', source_ids=[27], source_timestamps=[108.0],
                             source_quotes=[S27], causes=['critic'], rejected_texts=['Каждый элемент матрицы делится на 3.'],
                             reasons=['qwen3:8b: scientifically incorrect'])


def test_disposition_units_are_needs_review_not_covered_and_not_missing():
    t = lecture()
    content = SimpleNamespace(claims=[], source_limitations=[], review_dispositions=[_disposition()],
                              learning_units=[LearningUnit(title='Деление', kind='algorithm', source_ids=[27])])
    report = analyze(content, t)
    assert report['units'][0]['status'] == 'needs_review'
    assert report['needs_review_units'] == 1 and report['missing_units'] == 0 and report['covered_units'] == 0
    assert report['status'] == 'needs_review'


def test_notes_visibly_mark_the_place_with_the_source_quote():
    note = note_sections(SimpleNamespace(source_limitations=[], review_dispositions=[_disposition()]), lecture())[0]
    assert note['title'] == 'Требует проверки' and note['origin'] == 'source_note'
    assert 'не подтверждён' in note['text'][0] and 'не проверен' in note['text'][0] and '«' + S27 + '»' in note['text'][0]
    assert note['paragraph_source_ids'] == [[27]] and note['source_timestamps'] == [108.0]


def test_pipeline_builds_a_draft_and_never_the_verified_export(client, monkeypatch):  # noqa: F811
    job_id = str(uuid4()); directory = storage.folder(job_id); directory.mkdir()
    transcript = Transcript(language='ru', model='fixture', device='fixture', segments=[Segment(start=0, end=3, text=S27)])
    storage.save(dict(id=job_id, status='queued', stage='queued', presentation_language='ru'))
    raw = transcript.model_dump()
    storage.write_json(directory / 'original-transcript.json', raw)
    storage.write_json(directory / 'result.json', dict(transcript=raw, raw_transcript=raw, cleaning_complete=True))
    monkeypatch.setattr(jobs, 'transcript_gate', lambda t: None)
    disposition = ReviewDisposition(unit_title='Деление', unit_kind='algorithm', source_ids=[0], source_timestamps=[0.0], source_quotes=[S27],
                                    causes=['critic'], rejected_texts=['Каждый элемент матрицы делится на 3.'], reasons=['critic'])

    class Value:
        learning_units = []; concepts = []; claims = []; language = 'ru'; slides = []
        source_limitations = []; review_dispositions = [disposition]
        def model_dump(self): return {'status': 'fixture'}
    monkeypatch.setattr(jobs, 'extract_content', lambda *a: Value())
    from app.models.schemas import Deck, Slide
    from app.models.content import QualityReport
    deck = Deck(lecture_title='Матрицы', language='ru', keywords=['матрица'], slides=[
        Slide(title='Матрицы', layout='title', source_timestamps=[0]),
        Slide(title='Деление', bullets=['Матрица — это прямоугольная таблица чисел.'], claim_ids=[0], source_timestamps=[0])])
    report = QualityReport(status='passed', issues=[], checks=[], generator_model='fixture', verifier_model='fixture')
    monkeypatch.setattr(jobs, 'generate_deck', lambda *a: (deck, report))
    from app.services import academic_cache, academic_writing
    monkeypatch.setattr(academic_cache, 'key', lambda *a: None)
    monkeypatch.setattr(academic_cache, 'write', lambda *a: None)
    monkeypatch.setattr(academic_writing, 'write_claims', lambda content, *a, **k: content)
    monkeypatch.setattr(academic_writing, 'editorial_gate', lambda deck: dict(status='passed', issues=[]))
    monkeypatch.setattr(jobs, 'render', lambda *a: (_ for _ in ()).throw(AssertionError('verified export must not be rendered')))
    jobs.process(job_id, True)
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['status'] == 'needs_review' and 'needs_review [0]' in job['error']
    value = jobs.read_result(job_id)
    assert value['draft_presentation']['status'] == 'draft_needs_review' and value['draft_presentation']['verified'] is False
    assert not (directory / 'presentation.pptx').exists()
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code == 409
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code == 200
    # Notes keep the visible review mark and its exact source.
    marks = [s for s in value['notes']['sections'] if s['title'] == 'Требует проверки']
    assert marks and marks[0]['source_excerpts'] == [S27] and marks[0]['paragraph_source_ids'] == [[0]]

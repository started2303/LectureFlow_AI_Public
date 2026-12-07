"""Step 4: "carry on to a draft" mode (draft_on_gate_block).

Fixtures only: the local model is replaced by stubs, no server is started.
These tests are not evidence of real recognition or real model behaviour."""
import json
from uuid import uuid4
from zipfile import ZipFile

import pytest

from app import storage
from app.models.claims import ClaimBatch, DuplicateClaims
from app.models.content import Review, StructureError, QualityError
from app.models.schemas import JobOptions, Segment, Transcript
from app.services import atomic_content, jobs, llm, slide_critic
from test_api import client  # noqa: F401  (shared fixture)

COVERED = [
    'Матрица — это прямоугольная таблица чисел, записанных в строки и столбцы.',
    'Квадратная матрица имеет одинаковое число строк и столбцов, то есть эти количества равны.',
    'Нулевая матрица состоит только из нулевых элементов во всех своих строках и столбцах.',
    'Диагональная матрица имеет нулевые элементы вне главной диагонали.',
    'Матрицы одинакового размера можно складывать поэлементно, сопоставляя элементы с одинаковыми индексами.',
    'Матрицу можно умножить на число, умножив на него каждый элемент.',
]
GAP_TEXT = 'Ранг матрицы показывает наибольшее число линейно независимых строк этой матрицы.'
GAP = list(range(6, 16))          # an educational run the model never covers


def lecture():
    texts = COVERED + [GAP_TEXT] * len(GAP)
    return Transcript(language='ru', model='fixture', device='fixture',
                      segments=[Segment(start=i * 4.0, end=i * 4.0 + 3.5, text=t) for i, t in enumerate(texts)])


def stub_model(monkeypatch, *, recovery='unsupported'):
    """Main pass: verbatim claims for 0-5. Recovery on the gap: either an
    unsupported claim (deterministic evidence rejection) or a verbatim claim
    that the critic stub flags as a PROVEN formal error."""
    def request(schema, prompt, validator=lambda _: None, **kwargs):
        if schema == DuplicateClaims:
            return DuplicateClaims(groups=[])
        assert schema == ClaimBatch
        ids = kwargs['format_schema']['$defs']['ClaimCandidate']['properties']['source_ids']['items']['enum']
        if 0 in ids:
            topics = ['Матрица', 'Квадратная матрица', 'Нулевая матрица',
                      'Диагональная матрица', 'Матрицы одинакового размера',
                      'Умножение матрицы на число']
            claims = [dict(text=COVERED[i], topic=topics[i], kind='definition', source_ids=[i]) for i in range(6)]
        elif recovery == 'formal_error':
            claims = [dict(text=GAP_TEXT, topic='Ранг', kind='definition', source_ids=[ids[0]])]
        else:
            claims = [dict(text='Матрица содержит ровно 7 строк и 9 столбцов.', topic='Ранг', kind='definition', source_ids=[ids[0]])]
        value = ClaimBatch(claims=claims)
        validator(value)
        return value

    def critic(items, model):
        findings = [dict(item_id=i['item_id'], verdict='incorrect', reason='proven formal error (fixture)', method='formal_matrix_error')
                    for i in items if GAP_TEXT in i['evidence']]
        return dict(findings=findings, reviewed_ids=[], scope='fixture')
    monkeypatch.setattr(llm, 'request_json', request)
    monkeypatch.setattr(llm, 'review_claims', lambda *a, **k: Review(issues=[]))
    monkeypatch.setattr(slide_critic, 'inspect_claims', critic)


def extract(tmp_path, **kwargs):
    token = llm.AUDIT_DIRECTORY.set(tmp_path)
    try:
        return atomic_content.extract_content(lecture(), **kwargs)
    finally:
        llm.AUDIT_DIRECTORY.reset(token)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


# ---- extraction gate ------------------------------------------------------
def test_flag_off_keeps_the_gate_stop(monkeypatch, tmp_path):
    stub_model(monkeypatch)
    with pytest.raises(StructureError, match='Uncovered segments'):
        extract(tmp_path)
    coverage = read(tmp_path / 'source-coverage.json')
    assert coverage['phase'] == 'after_recovery_gate_stopped' and coverage['draft_mode'] is False
    assert coverage['gate_uncovered_source_ids'] == GAP


def test_draft_mode_records_uncovered_speech_as_verbatim_draft_gaps(monkeypatch, tmp_path):
    stub_model(monkeypatch)
    content = extract(tmp_path, draft_on_gate_block=True)
    gaps = content.draft_gaps
    assert [i for g in gaps for i in g.source_ids] == GAP
    assert all(q == GAP_TEXT for g in gaps for q in g.source_quotes)
    assert all(g.reason == 'uncovered_speech' and g.status == 'draft_unverified' for g in gaps)
    assert [t for g in gaps for t in g.source_timestamps] == [i * 4.0 for i in GAP]
    coverage = read(tmp_path / 'source-coverage.json')
    assert coverage['phase'] == 'after_recovery_gate_draft' and coverage['draft_mode'] is True
    assert coverage['gate_uncovered_source_ids'] == GAP and coverage['draft_gap_source_ids'] == GAP
    decisions = read(tmp_path / 'source-review-dispositions.json')
    assert decisions['draft_mode'] is True and [i for g in decisions['draft_gaps'] for i in g['source_ids']] == GAP
    # The draft gaps are acknowledged places, so the slide stage's coverage
    # check does not re-block them; they are never "covered".
    assert atomic_content.coverage_gaps(content, lecture()) == []
    assert not set(GAP) & atomic_content.covered_sources(content)


def test_proven_formal_error_blocks_even_in_draft_mode(monkeypatch, tmp_path):
    # The recovery's only proposal is a proven formal error; the recovery then
    # has no claim at all. That error must still block the draft.
    stub_model(monkeypatch, recovery='formal_error')
    with pytest.raises(StructureError):
        extract(tmp_path, draft_on_gate_block=True)
    coverage = read(tmp_path / 'source-coverage.json')
    assert coverage['phase'] == 'after_recovery_gate_stopped' and coverage['draft_mode'] is False


def test_draft_content_is_never_cached(monkeypatch, tmp_path):
    from app.services import academic_cache, pipeline_cache
    stub_model(monkeypatch)
    content = extract(tmp_path, draft_on_gate_block=True)
    pipeline_cache.write(tmp_path, 'signature', content)
    academic_cache.write(tmp_path, 'signature', content, lecture())
    assert not (tmp_path / 'content-cache.json').exists() and not (tmp_path / 'academic-cache.json').exists()


def test_quick_draft_defers_recovery_but_keeps_all_first_pass_checks(monkeypatch, tmp_path):
    stub_model(monkeypatch)
    calls = []
    events = []
    for module, name in [(llm, 'request_json'), (llm, 'review_claims'), (slide_critic, 'inspect_claims')]:
        original = getattr(module, name)

        def tracked(*args, name=name, original=original, **kwargs):
            calls.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, tracked)
    content = extract(tmp_path, quick_draft=True, draft_on_gate_block=True, audit=events.append)
    assert calls == ['request_json', 'review_claims', 'inspect_claims']
    assert {claim.text for claim in content.claims} == set(COVERED)
    assert [i for gap in content.draft_gaps for i in gap.source_ids] == GAP
    assert [e['source_ids'] for e in events if e['stage'] == 'coverage_recovery_deferred'] == [GAP]


# ---- job flag -------------------------------------------------------------
def test_flag_default_is_false_and_never_inherited(client, monkeypatch):  # noqa: F811
    assert JobOptions().draft_on_gate_block is False
    monkeypatch.setattr(jobs, 'submit', lambda *a: None)
    created = {}
    for flag in (None, 'true'):
        data = {} if flag is None else {'draft_on_gate_block': flag}
        response = client.post('/api/jobs', files={'file': ('lecture.mp4', b'fixture', 'video/mp4')}, data=data)
        assert response.status_code == 202
        created[flag] = response.json()['job_id']
    assert storage.get(created[None])['draft_on_gate_block'] is False
    assert storage.get(created['true'])['draft_on_gate_block'] is True
    job_id = created['true']
    transcript = lecture().model_dump()
    storage.write_json(storage.folder(job_id) / 'result.json', dict(transcript=transcript, raw_transcript=transcript, cleaning_complete=True))
    for endpoint in ('regenerate', 'retry'):
        storage.update(job_id, status='draft', stage='quality', draft_on_gate_block=True)
        assert client.post(f'/api/jobs/{job_id}/{endpoint}?draft_on_gate_block=true').status_code == 202
        assert storage.get(job_id)['draft_on_gate_block'] is True
        storage.update(job_id, status='draft', stage='quality')
        assert client.post(f'/api/jobs/{job_id}/{endpoint}').status_code == 202
        assert storage.get(job_id)['draft_on_gate_block'] is False


# ---- full job path (model stubs, no server) --------------------------------
def run_job(client, monkeypatch, flag, *, quick=False, automatic=False, block_deck=False, exclude=None):  # noqa: F811
    from app.models.content import QualityReport
    from app.models.schemas import Deck, Slide
    from app.services import academic_cache, academic_writing, pipeline_cache
    stub_model(monkeypatch)
    job_id = str(uuid4()); directory = storage.folder(job_id); directory.mkdir()
    raw = lecture().model_dump()
    storage.save(dict(id=job_id, status='queued', stage='queued', presentation_language='ru', name='Матрицы',
                      **({'draft_on_gate_block': True} if flag else {}),
                      **({'verification_mode': 'quick_draft' if quick else 'automatic'} if quick or automatic else {})))
    storage.write_json(directory / 'original-transcript.json', raw)
    storage.write_json(directory / 'result.json', dict(transcript=raw, raw_transcript=raw, cleaning_complete=True))
    monkeypatch.setattr(jobs, 'transcript_gate', lambda t: None)
    monkeypatch.setattr(pipeline_cache, 'key', lambda *a: None)
    monkeypatch.setattr(academic_cache, 'key', lambda *a: None)
    def reviewed(content, *args, **kwargs):
        return content.model_copy(update={'claims':[c for c in content.claims if c.text != exclude]})
    monkeypatch.setattr(academic_writing, 'write_claims', reviewed)
    if quick:
        from app.config import settings
        from app.services import academic_notes
        def deferred(*args, **kwargs):
            pytest.fail('Quick Draft invoked a deferred model stage')
        monkeypatch.setattr(settings, 'deep_academic_notes', True)
        monkeypatch.setattr(academic_notes, 'build', deferred)
        monkeypatch.setattr(academic_writing, 'write_claims', deferred)
        monkeypatch.setattr(academic_cache, 'key', deferred)
    monkeypatch.setattr(academic_writing, 'editorial_gate', lambda deck: dict(status='passed', issues=[]))
    deck = Deck(lecture_title='Матрицы', language='ru', keywords=['матрица'], slides=[
        Slide(title='Матрицы', layout='title', source_timestamps=[0]),
        Slide(title='Матрица', bullets=[COVERED[0]], claim_ids=[0], source_timestamps=[0])])
    report = QualityReport(status='passed', issues=[], checks=[], generator_model='fixture', verifier_model='fixture')
    monkeypatch.setattr(jobs, 'generate_deck',
        (lambda *a: (_ for _ in ()).throw(QualityError('Verified slide grouping blocked')))
        if block_deck else (lambda *a: (deck, report)))
    monkeypatch.setattr(jobs, 'render', lambda *a: (_ for _ in ()).throw(AssertionError('verified export must not be rendered')))
    jobs.process(job_id, True)
    return job_id, directory


def test_automatic_mode_keeps_strict_failure_and_exports_only_draft(client, monkeypatch):  # noqa: F811
    job_id, directory = run_job(client, monkeypatch, flag=False, automatic=True, block_deck=True)
    value=jobs.read_result(job_id)
    assert storage.get(job_id)['status']=='draft'
    assert value['quality']['status']=='draft'
    assert value['draft_mode']['gate']=='automatic_quality_fallback'
    assert read(directory/'quality-report.json')['status']=='draft'
    assert value['deck'] is None and value['slides_stale']
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==200
    assert client.get(f'/api/jobs/{job_id}/notes.docx').status_code==200


def test_automatic_fallback_cannot_use_rejected_claim_to_meet_minimum(client, monkeypatch):
    job_id, directory = run_job(client, monkeypatch, flag=False, automatic=True, block_deck=True, exclude=COVERED[0])
    assert storage.get(job_id)['status']=='needs_review'
    assert 'Too few complete source-grounded topics' in read(directory/'quality-report.json')['issues'][-1]
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code==409


def test_automatic_mode_reports_failed_draft_export(client, monkeypatch):  # noqa: F811
    from app.services import draft_presentation

    def fail_render(*args):
        raise ValueError('PDF renderer failed')

    monkeypatch.setattr(draft_presentation, 'render', fail_render)
    job_id, directory = run_job(client, monkeypatch, flag=False, automatic=True, block_deck=True)
    job = storage.get(job_id)
    result = jobs.read_result(job_id)
    assert job['status'] == 'needs_review'
    assert 'PDF renderer failed' in job['error']
    assert read(directory / 'quality-report.json')['issues'] == [
        'Verified slide grouping blocked', 'Automatic Draft fallback: PDF renderer failed',
    ]
    assert result['notes']['sections']
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code == 409
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code == 409


def test_quick_draft_defers_deep_checks_and_can_request_full(client, monkeypatch):  # noqa: F811
    job_id, directory = run_job(client, monkeypatch, flag=False, quick=True)
    value = jobs.read_result(job_id)
    assert storage.get(job_id)['status'] == 'draft'
    assert value['verification_pending'] == value['draft_mode']['pending_checks']
    assert 'full_notes_coverage' in value['verification_pending']
    assert value['deck'] is None and value['draft_presentation']['verified'] is False
    assert not (directory / 'academic-notes.json').exists()
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code == 200
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code == 409
    assert value['notes']['draft_notes_format'] == 1
    assert client.get(f'/api/jobs/{job_id}/notes.docx').status_code == 200
    queued = []
    monkeypatch.setattr(jobs, 'submit', lambda *args: queued.append(args))
    response = client.post(f'/api/jobs/{job_id}/retry?verification_mode=full')
    assert response.json()['resumed_transcript'] is True
    assert storage.get(job_id)['verification_mode'] == 'full'
    assert queued == [(job_id, True, True)]


def test_a_later_run_without_the_flag_drops_the_old_draft_record(client, monkeypatch):  # noqa: F811
    job_id, directory = run_job(client, monkeypatch, flag=True)
    assert jobs.read_result(job_id)['draft_mode']['enabled'] is True
    storage.update(job_id, draft_on_gate_block=False)
    jobs.process(job_id, True)
    job = storage.get(job_id)
    assert job['status'] == 'needs_review' and job['draft_mode'] is False
    assert 'draft_mode' not in jobs.read_result(job_id)


def test_flag_off_job_regression(client, monkeypatch):  # noqa: F811
    job_id, directory = run_job(client, monkeypatch, flag=False)
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['status'] == 'needs_review' and job['error_code'] == 'content_quality' and job['failed_stage'] == 'concepts'
    assert not job.get('draft_mode') and not job.get('draft_on_gate_block')
    value = jobs.read_result(job_id)
    assert 'draft_mode' not in value and 'draft_presentation' not in value
    assert not (directory / 'draft').exists()


def test_draft_mode_job_reaches_notes_and_ends_as_draft(client, monkeypatch):  # noqa: F811
    job_id, directory = run_job(client, monkeypatch, flag=True)
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['status'] == 'draft' and job['error_code'] == 'draft_only' and job['failed_stage'] is None
    assert job['draft_on_gate_block'] is True and job['draft_mode'] is True
    value = jobs.read_result(job_id)
    assert value['draft_mode']['enabled'] is True and value['draft_mode']['gate'] == 'draft_slide_planning'
    assert [i for g in value['draft_mode']['draft_gaps'] for i in g['source_ids']] == GAP
    assert len(value['draft_mode']['unverified_places']) >= 1
    assert value['draft_presentation']['status'] == 'draft_needs_review' and value['draft_presentation']['verified'] is False
    assert value['quality']['status'] == 'draft' and value['deck'] is None
    assert read(directory / 'quality-report.json')['status'] == 'draft' and read(directory / 'quality-report.json')['draft_mode'] is True
    assert read(directory / 'source-coverage.json')['draft_mode'] is True
    marks = [s for s in value['notes']['sections'] if s['title'] == 'Требует проверки']
    assert {i for s in marks for ids in s['paragraph_source_ids'] for i in ids} == set(GAP)
    assert all(GAP_TEXT in s['text'][0] for s in marks)
    assert value['notes']['draft'] is True
    assert not (directory / 'presentation.pptx').exists() and not (directory / 'preview').exists()
    assert client.get(f'/api/jobs/{job_id}/draft/pptx').status_code == 200


def test_draft_mode_blocks_verified_export_even_with_forged_quality(client, monkeypatch):  # noqa: F811
    from app.presentation_status import presentation_ready
    job_id, directory = run_job(client, monkeypatch, flag=True)
    for kind in ('pptx', 'pdf'):
        assert client.get(f'/api/jobs/{job_id}/download/{kind}').status_code == 409
    # Forge every field the verified export normally checks.
    value = jobs.read_result(job_id)
    value.update(deck=jobs.read_result(job_id)['draft_presentation']['deck'], slides_stale=False,
                 quality=dict(status='passed', content_engine='atomic-v1', manual_edits=True,
                              language_report=dict(status='passed', requested='ru')),
                 notes={**value['notes'], 'notes_quality': 'passed'})
    value.pop('notes_error', None)
    storage.write_json(directory / 'result.json', value)
    (directory / 'presentation.pptx').write_bytes(b'forged')
    storage.update(job_id, status='completed', stage='completed')
    assert presentation_ready(value) is False
    for kind in ('pptx', 'pdf'):
        response = client.get(f'/api/jobs/{job_id}/download/{kind}')
        assert response.status_code == 409 and 'draft' in response.json()['detail'].casefold()
    listed = {j['id']: j for j in client.get('/api/jobs').json()['items']}
    assert listed[job_id]['presentation_ready'] is False


def test_draft_notes_docx_carries_the_draft_label_on_every_page(client, monkeypatch):  # noqa: F811
    from app.services import draft_presentation
    job_id, directory = run_job(client, monkeypatch, flag=True)
    response = client.get(f'/api/jobs/{job_id}/notes.docx')
    assert response.status_code == 200
    from xml.etree.ElementTree import fromstring
    w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with ZipFile(directory / 'notes.docx') as package:
        raw = package.read('word/document.xml').decode()
        headers = [package.read(n).decode() for n in package.namelist() if n.startswith('word/header')]
    assert headers and all(draft_presentation.MARKER in h for h in headers)
    sections = list(fromstring(raw).iter(w + 'sectPr'))
    assert sections and all(s.find(w + 'headerReference') is not None for s in sections)
    assert draft_presentation.MARKER in raw and GAP_TEXT in raw and 'Требует проверки' in raw


def test_failed_presentation_still_labels_notes_that_need_review(client):
    from app.services import academic_notes, draft_presentation, study
    from test_academic_notes import source

    transcript, content, education = source()
    notes = study.from_verified(content, transcript, education, 'Lecture')
    first = transcript.segments[0]
    notes['sections'] = [dict(title='Alphabet', origin='lecture', text=[first.text], paragraph_source_ids=[[0]],
        source_excerpts=[first.text], source_timestamps=[first.start], citations=[], formula='', matrix=[], result_matrix=[])]
    notes.update(origin='deep_academic_notes', notes_quality='needs_review',
                 source_sha256=academic_notes.digest(transcript.model_dump()),
                 content_sha256=academic_notes.digest(content.model_dump()))
    notes.pop('key', None)
    notes['key'] = academic_notes.digest(notes)
    job_id = str(uuid4())
    directory = storage.folder(job_id)
    directory.mkdir()
    storage.save(dict(id=job_id, status='failed', stage='failed', error_code='inference_budget'))
    storage.write_json(directory / 'result.json', dict(transcript=transcript.model_dump(), notes=notes,
        verified_content=content.model_dump(), educational_content=education.model_dump()))

    response = client.get(f'/api/jobs/{job_id}/notes.docx')

    assert response.status_code == 200, response.text
    assert response.headers['x-lectureflow-verification'] == 'draft-not-verified'
    assert study.draft_label_present(directory / 'notes.docx', draft_presentation.MARKER)
    saved = jobs.read_result(job_id)
    saved['notes_scientific_hold_ids'] = [0]
    storage.write_json(directory / 'result.json', saved)
    exported = client.get(f'/api/jobs/{job_id}/notes.docx')
    assert exported.status_code == 200
    with ZipFile(directory / 'notes.docx') as package:
        body = package.read('word/document.xml').decode()
    assert 'withheld pending scientific review' in body and first.text not in body
    assert client.get(f'/api/jobs/{job_id}/result').json()['notes']['sections'][0]['source_excerpts'] == []
    assert jobs.read_result(job_id)['notes'] == notes


def test_a_package_without_the_header_is_rejected_and_not_created(monkeypatch, tmp_path):
    from app.services import draft_presentation, study
    value = dict(title='Матрицы', language='ru', scope='x', sections=[], draft=True)
    monkeypatch.setattr(study, 'draft_label_present', lambda *a: False)   # simulate a lost header
    with pytest.raises(ValueError, match='DRAFT'):
        study.write_docx(value, tmp_path / 'notes.docx', draft_label=draft_presentation.MARKER)
    assert not list(tmp_path.glob('*.docx'))


def test_draft_notes_are_never_written_without_the_label(monkeypatch, tmp_path):
    from app.models.content import EducationalContent
    from app.services import study
    stub_model(monkeypatch)
    content = extract(tmp_path, draft_on_gate_block=True)
    notes = study.from_verified(content, lecture(), EducationalContent(language='ru'), 'Матрицы')
    assert notes['draft'] is True
    path = tmp_path / 'notes.docx'
    with pytest.raises(ValueError, match='DRAFT'):
        study.write_docx(notes, path)
    assert not path.exists() and not list(tmp_path.glob('notes*.docx'))


# ---- status 'draft' in lists and filters ------------------------------------
def test_draft_status_is_listed_filtered_and_retryable(client):  # noqa: F811
    job_id = str(uuid4()); storage.folder(job_id).mkdir()
    storage.save(dict(id=job_id, status='draft', stage='quality', name='Матрицы'))
    listing = client.get('/api/jobs?status=draft')
    assert listing.status_code == 200 and [j['id'] for j in listing.json()['items']] == [job_id]
    assert listing.json()['counts']['draft'] == 1 and listing.json()['items'][0]['status'] == 'draft'
    assert 'draft' not in storage.ACTIVE

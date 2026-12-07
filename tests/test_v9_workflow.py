"""V9 workflow invariants. These fixtures are not real recognition results."""
from copy import deepcopy
from uuid import uuid4
import pytest
from app import storage
from app.models.schemas import Deck,Slide,Transcript,Segment,JobOptions
from app.models.content import EducationalContent
from app.services.endmatter import append_endmatter
from app.services.presentation_design import select_theme
from app.services import llm
from app.presentation_status import current_assertion_issues,presentation_ready
from test_api import client


def sample():
    texts=['A matrix arranges entries in rows and columns.','A scalar multiplies every entry in the matrix.']
    transcript=Transcript(language='en',device='fixture',model='fixture',segments=[
        Segment(start=i*3,end=i*3+2,text=text) for i,text in enumerate(texts)])
    deck=Deck(lecture_title='Matrix operations',language='en',keywords=['matrix'],slides=[
        Slide(title='Matrix operations',layout='title',source_timestamps=[0]),
        Slide(title='Matrix structure',bullets=[texts[0]],claim_ids=[0],source_timestamps=[0]),
        Slide(title='Scalar multiplication',bullets=[texts[1]],claim_ids=[1],source_timestamps=[3])])
    return deck,transcript


def test_auto_theme_uses_actual_visual_content_and_respects_override():
    deck,_=sample()
    assert JobOptions().template=='auto' and JobOptions().speech_language=='auto'
    assert select_theme(deck)=='academic'
    deck.slides[1].formula='A + B'
    assert select_theme(deck)=='scientific'
    assert select_theme(deck,'dark')=='dark'


def test_compiled_recap_and_sources_cannot_introduce_new_facts_or_links():
    deck,transcript=sample();education=EducationalContent(language='en')
    original=deepcopy(deck.slides[1].bullets+deck.slides[2].bullets)
    append_endmatter(deck,education)
    assert deck.slides[-2].recap and deck.slides[-2].bullets==original
    assert deck.slides[-1].layout=='references' and deck.slides[-1].citations==[]
    llm.validate_sources(deck,transcript,education)
    deck.slides[-2].bullets[0]='Every matrix is invertible.'
    with pytest.raises(ValueError,match='recap'):llm.validate_sources(deck,transcript,education)
    deck.slides[-2].bullets=original
    deck.slides[-1].citations=['https://invented.example/source']
    with pytest.raises(ValueError,match='Bibliography'):llm.validate_sources(deck,transcript,education)


def test_old_model_pass_cannot_export_currently_known_bad_science(client):
    deck,transcript=sample()
    bad='Қатар мен баған саны бірдей элементтер бас диагональ болып табылады'
    value=dict(deck=deck.model_dump(),transcript=transcript.model_dump(),slides_stale=False,
        quality=dict(status='passed',content_engine='atomic-v1',language_report=dict(status='passed',requested='en')))
    value['deck']['slides'][1]['bullets']=[bad]
    assert current_assertion_issues(value) and not presentation_ready(value)
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    storage.save(dict(id=job_id,status='completed',stage='completed'))
    storage.write_json(folder/'result.json',value)
    target=folder/'presentation.pptx';target.write_bytes(b'Existing artifact fixture')
    before=(folder/'result.json').read_bytes()
    assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409
    assert client.get(f'/api/jobs/{job_id}/result').json()['current_quality_issues']
    assert target.read_bytes()==b'Existing artifact fixture'
    assert (folder/'result.json').read_bytes()==before


@pytest.mark.parametrize('text',['Матрицадағы барлық сандар бөлек сандар.','Бұл матрицалар векторлар деп аталады',
    'Содан кейін 1, минус 3, минус 2, нөліп, сондай-ақ үлкендер'])
def test_actual_ru_kk_counterexamples_are_rejected(text):
    from app.services.academic_guard import validate_assertion
    with pytest.raises(ValueError):validate_assertion(text,text)


def test_specific_entry_example_and_row_vector_definition_are_allowed():
    from app.services.academic_guard import validate_assertion
    for text in ['Берілген матрицадағы барлық сандар әртүрлі.',
                 'Бір жолдан тұратын матрица жолдық вектор деп аталады.']:
        validate_assertion(text,text)


def test_closed_terminology_normalization_preserves_values_and_quoted_literals():
    from app.services.claim_translation import normalize_kazakh_terms
    text='Матрицей деп аталатын бұл 3 × 3 таблица.'
    assert normalize_kazakh_terms(text)=='Матрица деп аталатын бұл 3 × 3 кесте.'
    quoted='Кодтағы "таблица" атауы өзгермейді.'
    assert normalize_kazakh_terms(quoted)==quoted


@pytest.mark.parametrize('text',['Сабақты ұнатсаңыз, каналға тапсырыңыз.',
    'Подписывайтесь на канал.','Subscribe to the channel.',
    'Матрицаның барлық сандары 3-ке бөлінеді.'])
def test_observed_narration_and_unscoped_divisibility_are_not_academic_facts(text):
    from app.services.academic_guard import validate_assertion
    with pytest.raises(ValueError):validate_assertion(text,text)


def test_status_remains_responsive_during_export_and_same_job_mutation_is_blocked(client,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from test_v5_product import save_job,fixture_result
    from app.services import jobs
    job_id,folder=save_job();deck=fixture_result()['deck'];deck['theme']='dark'
    def render(*a,**kw):
        executor=ThreadPoolExecutor(max_workers=1)
        try:
            status=executor.submit(client.get,f'/api/jobs/{job_id}').result(timeout=2)
            assert status.json()['exporting'] and status.json()['status']=='running'
            assert client.post(f'/api/jobs/{job_id}/regenerate').status_code==409
            assert client.get(f'/api/jobs/{job_id}/download/pptx').status_code==409
        finally:executor.shutdown(wait=False)
        return dict(status='passed',seconds=.1)
    monkeypatch.setattr(jobs,'render',render)
    assert client.put(f'/api/jobs/{job_id}/slides',json=deck).status_code==200
    assert job_id not in jobs.exporting


def test_missing_publisher_snapshot_is_verified_cached_and_offline_safe(tmp_path,monkeypatch):
    import httpx
    from app.services import knowledge
    monkeypatch.setattr(knowledge,'CACHE',tmp_path)
    raw=b'<html><body>'+b''.join(b'<p>'+sentence+b'</p>' for sentence in [
        b'A matrix is a rectangular array of numbers, arranged in rows and columns.',
        b'Matrix dimensions describe the number of rows and columns in this example.',
        b'The location of an entry is specified by its row and column indices.',
        b'Scalar multiplication changes every numerical entry by the same multiplier.'])+b'</body></html>'
    calls=[];real_client=httpx.Client
    def handle(request):
        calls.append(request)
        assert str(request.url)==knowledge.CATALOG['matrices']['url']
        return httpx.Response(200,content=raw,headers={'content-type':'text/html'})
    monkeypatch.setattr(httpx,'Client',lambda **kw:real_client(**kw,transport=httpx.MockTransport(handle)))
    first=knowledge.ensure_evidence('matrices');second=knowledge.ensure_evidence('matrices')
    assert first.snapshot_sha256==second.snapshot_sha256 and len(calls)==1
    assert first.url==knowledge.CATALOG['matrices']['url']
    (tmp_path/'matrices.html').write_bytes(b'tampered')
    with pytest.raises(ValueError,match='checksum'):knowledge.ensure_evidence('matrices')
    assert len(calls)==1
    def offline(request):raise httpx.ConnectError('Offline control',request=request)
    monkeypatch.setattr(httpx,'Client',lambda **kw:real_client(**kw,transport=httpx.MockTransport(offline)))
    assert knowledge.ensure_evidence('newton') is None

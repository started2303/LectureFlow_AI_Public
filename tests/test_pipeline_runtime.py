import httpx
import pytest
from app.config import settings
from app.models.content import Review
from app.services import llm,ollama_service
from app.services.performance import budget_status
from app.services.pipeline_cache import review_code,language_source_code


def test_existing_ollama_is_reused_without_second_process(monkeypatch):
    names={settings.ollama_model,settings.verification_model,settings.academic_writer_model,
        settings.scientific_critic_model,settings.academic_review_model,
        settings.academic_example_review_model,settings.language_verification_model}-{''}
    monkeypatch.setattr(ollama_service,'tags',lambda:[dict(name=n) for n in names])
    monkeypatch.setattr(ollama_service.subprocess,'Popen',lambda *a,**k:pytest.fail('Existing service must be reused'))
    assert ollama_service.ensure()['reused']
    monkeypatch.setattr(ollama_service,'tags',lambda:[])
    with pytest.raises(ValueError,match='models are missing'):ollama_service.ensure()


def test_model_switch_waits_for_previous_release(monkeypatch):
    calls=[]
    def post(self,path,**kwargs):
        calls.append(kwargs['json']['model'])
        return httpx.Response(200,json={'message':{'content':'{"issues":[]}'}},request=httpx.Request('POST',settings.ollama_url+path))
    monkeypatch.setattr(httpx.Client,'post',post)
    monkeypatch.setattr(llm,'release_model',lambda model:False)
    with llm.model_session():
        llm.request_json(Review,'first',model='first')
        with pytest.raises(llm.LocalInferenceError,match='not released VRAM'):
            llm.request_json(Review,'second',model='second')
    assert calls==['first']


def test_session_request_budget_stops_before_another_model_is_loaded(monkeypatch):
    calls=[]
    def post(self,path,**kwargs):
        calls.append(kwargs['json']['model'])
        return httpx.Response(200,json={'message':{'content':'{"issues":[]}'}},request=httpx.Request('POST',settings.ollama_url+path))
    monkeypatch.setattr(httpx.Client,'post',post)
    monkeypatch.setattr(llm,'release_model',lambda model:True)
    monkeypatch.setattr(settings,'max_llm_requests',1)
    with llm.model_session() as _:
        llm.request_json(Review,'first',model='first')
        with pytest.raises(llm.LocalInferenceError,match='budget exceeded'):
            llm.request_json(Review,'second',model='second')
        assert llm.MODEL_SESSION.get()['model']=='first'
    assert calls==['first']


def test_budget_reports_the_actual_delayed_stage_without_cancelling(monkeypatch):
    monkeypatch.setattr(settings,'pipeline_target_seconds',600)
    result=budget_status(dict(status='running',stage='notes',started_at=100,stage_started_at=150,
        stage_durations={'transcription':50}),now=750)
    assert result['over_target'] and result['current_stage']==result['slowest_stage']=='notes'
    assert result['elapsed_seconds']==650


def test_source_cache_ignores_transport_and_slide_language_only_edits():
    llm_before='SYSTEM_KK="source"\ndef request_json():return 1\ndef _review_claims():return "old policy"'
    assert review_code(llm_before)==review_code(llm_before.replace('return 1','return 2'))
    assert review_code(llm_before)!=review_code(llm_before.replace('old policy','new policy'))
    language='LANGUAGES={}\ndef language_name():return "Kazakh"\ndef reassess_language():return 1'
    assert language_source_code(language)==language_source_code(language.replace('return 1','return 2'))

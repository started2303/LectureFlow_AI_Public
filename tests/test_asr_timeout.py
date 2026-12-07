"""Subprocess budget regression. Mocked processes do not prove recognition."""
import subprocess
import pytest
from app.config import settings
from app.services import transcription


def test_crop_timeout_does_not_start_another_full_cpu_budget(tmp_path,monkeypatch):
    (tmp_path/'fixture').mkdir()
    (tmp_path/'fixture/model.bin').touch()
    monkeypatch.setattr(settings,'model_dir',tmp_path)
    monkeypatch.setattr(settings,'asr_device','auto')
    calls=[]
    def timeout(*args,**kwargs):
        calls.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args[0],kwargs['timeout'])
    monkeypatch.setattr(transcription.subprocess,'run',timeout)
    with pytest.raises(ValueError,match='original wording preserved'):
        transcription.transcribe(tmp_path/'audio.wav','en',model_name='fixture',timeout_seconds=180)
    # Subtracting two monotonic floating-point timestamps can add a few ulps.
    assert len(calls)==1 and 0<calls[0]<=180+1e-6

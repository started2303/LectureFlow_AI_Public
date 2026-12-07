"""Exercise real local media without FFmpeg executables or inference."""
from pathlib import Path

import pytest

from app.services import video


def test_pyav_fallback_probes_extracts_audio_and_frame(tmp_path, monkeypatch):
    source=Path(__file__).resolve().parents[1]/'data/quality/v163-pass11-rerun/e2e-data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8/input.mp4'
    if not source.is_file():pytest.skip('Saved full lecture is unavailable')
    monkeypatch.setattr(video.shutil,'which',lambda _:None)
    assert 510 < video.probe(source) < 512
    audio=tmp_path/'audio.wav';frame=tmp_path/'frame.jpg'
    video.extract_audio(source,audio)
    video.extract_frame(source,frame,490)
    assert 510 < video.audio_stats(audio)['duration_seconds'] < 512
    assert video.audio_stats(audio)['peak_pcm16']>0
    assert frame.stat().st_size>1000


def test_external_media_tools_remain_preferred(monkeypatch,tmp_path):
    called=[]
    monkeypatch.setattr(video.shutil,'which',lambda _:r'C:\ffmpeg.exe')
    monkeypatch.setattr(video,'run',lambda args,timeout=180:called.append(args) or
        ('{"format":{"duration":"600"},"streams":[{"codec_type":"audio"},{"codec_type":"video"}]}') )
    source=tmp_path/'input.mp4';source.write_bytes(b'x')
    assert video.probe(source)==600
    assert called[0][0]==video.settings.ffprobe


def test_short_extension_video_can_pass_without_lowering_web_upload_minimum(monkeypatch, tmp_path):
    monkeypatch.setattr(video.shutil, 'which', lambda _: 'ffprobe')
    monkeypatch.setattr(video, 'run', lambda *args: '{"format":{"duration":"279"},"streams":[{"codec_type":"audio"},{"codec_type":"video"}]}')
    monkeypatch.setattr(video.settings, 'min_duration_seconds', 300)
    source = tmp_path / 'input.webm'
    source.write_bytes(b'fixture')
    with pytest.raises(ValueError):
        video.probe(source)
    assert video.probe(source, min_duration_seconds=60) == 279

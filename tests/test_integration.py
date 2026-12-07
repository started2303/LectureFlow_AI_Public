import subprocess
import shutil
import wave
from types import SimpleNamespace
import numpy as np
import pytest
from app.services import video
from app.models.schemas import Transcript, Segment


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='FFmpeg not available to this process')
def test_real_ffmpeg(tmp_path,monkeypatch):
    monkeypatch.setattr(video.settings,'min_duration_seconds',1)
    source=tmp_path/'media.mp4'
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','color=s=320x240:r=10','-f','lavfi','-i','sine=frequency=440:sample_rate=16000','-t','1','-c:v','libx264','-c:a','aac',str(source)],check=True,timeout=30)
    assert 0 < video.probe(source) < 2
    audio=tmp_path/'audio.wav';video.extract_audio(source,audio)
    with wave.open(str(audio),'rb') as stream:
        assert (stream.getframerate(),stream.getnchannels(),stream.getsampwidth()) == (16000,1,2)
    frame=tmp_path/'frame.jpg';video.extract_frame(source,frame,.3)
    assert frame.stat().st_size>0


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='FFmpeg not available to this process')
def test_real_silent_video_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr(video.settings,'min_duration_seconds',1)
    source=tmp_path/'silent.mp4'
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','color=s=320x240:r=10','-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','1','-c:v','libx264','-c:a','aac',str(source)],check=True,timeout=30)
    assert video.probe(source)>0
    with pytest.raises(ValueError,match='сандық тыныштық'):
        video.extract_audio(source,tmp_path/'audio.wav')


def test_pcm_passed_without_pyav(tmp_path, monkeypatch):
    from app.services import asr_worker
    audio=tmp_path/'audio.wav';output=tmp_path/'result.json'
    with wave.open(str(audio),'wb') as stream:
        stream.setparams((1,2,16000,0,'NONE','not compressed'))
        stream.writeframes(b'\0\0'*16000)
    class Model:
        def __init__(self,*args,**kwargs):assert kwargs['local_files_only']
        def transcribe(self,samples,**kwargs):
            assert isinstance(samples,np.ndarray)
            assert kwargs['task']=='transcribe' and kwargs['language']=='kk' and kwargs['vad_filter']
            assert 'initial_prompt' not in kwargs
            return [SimpleNamespace(start=0,end=1,text='Қазақша мәтін')],SimpleNamespace(language='kk')
    monkeypatch.setattr(asr_worker,'WhisperModel',Model)
    monkeypatch.setattr('sys.argv',['worker','model',str(audio),str(output),'kk','cpu'])
    asr_worker.main()
    assert Transcript.model_validate_json(output.read_text(encoding='utf-8')).language=='kk'


def test_cuda_fallback(tmp_path, monkeypatch):
    from app.services import transcription
    from app.config import settings
    monkeypatch.setattr(settings,'model_dir',tmp_path)
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    monkeypatch.setattr(settings,'asr_device','auto')
    monkeypatch.setattr(settings,'asr_kazakh_model','')
    (tmp_path/settings.asr_model).mkdir();(tmp_path/settings.asr_model/'model.bin').touch()
    devices=[]
    def run(args,**kwargs):
        devices.append(args[-1])
        assert kwargs['env']['HF_HUB_OFFLINE']=='1'
        if args[-1]=='cuda':return SimpleNamespace(returncode=1,stderr=b'CUDA DLL unavailable')
        transcript=Transcript(language='kk',device='cpu',model='fixture',segments=[Segment(start=0,end=1,text='Қазақша')])
        (tmp_path/'asr-output.json').write_text(transcript.model_dump_json(),encoding='utf-8')
        return SimpleNamespace(returncode=0,stderr=b'')
    monkeypatch.setattr('subprocess.run',run)
    result=transcription.transcribe(tmp_path/'audio.wav','kk')
    assert devices==['cuda','cpu'] and result.device=='cpu' and result.warning


def test_silence_diagnostic(tmp_path):
    audio=tmp_path/'silence.wav'
    with wave.open(str(audio),'wb') as stream:
        stream.setparams((1,2,16000,0,'NONE','not compressed'))
        stream.writeframes(b'\0\0'*16000)
    stats=video.audio_stats(audio)
    assert stats['digital_silence'] and stats['peak_pcm16']==0 and stats['duration_seconds']==1


def test_no_speech_does_not_retry_as_cuda_error(tmp_path, monkeypatch):
    from app.services import transcription
    from app.config import settings
    monkeypatch.setattr(settings,'model_dir',tmp_path)
    monkeypatch.setattr(settings,'asr_device','auto')
    monkeypatch.setattr(settings,'asr_kazakh_model','')
    (tmp_path/settings.asr_model).mkdir();(tmp_path/settings.asr_model/'model.bin').touch()
    calls=[]
    def run(args,**kwargs):
        calls.append(args[-1])
        (tmp_path/'asr-output.json').write_text('{"error":"No speech found"}',encoding='utf-8')
        return SimpleNamespace(returncode=3,stderr=b'')
    monkeypatch.setattr('subprocess.run',run)
    with pytest.raises(ValueError,match='No speech found'):
        transcription.transcribe(tmp_path/'audio.wav','kk')
    assert calls==['cuda']

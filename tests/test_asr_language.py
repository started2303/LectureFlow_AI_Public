"""Probe selection regressions; synthetic arrays do not prove ASR accuracy."""
import numpy as np
from app.services.asr_language import speech_probes,detect_speech_language


def test_probes_skip_silence_keep_offsets_and_do_not_repeat_short_speech():
    samples=np.zeros(100*16000,dtype=np.float32)
    samples[40*16000:50*16000]=1
    probes=speech_probes(samples,[dict(start=40*16000,end=50*16000)])
    assert len(probes)==5
    assert all(np.all(audio==1) for audio,_ in probes)
    assert [offsets for _,offsets in probes]==[[[40+2*i,42+2*i]] for i in range(5)]
    assert speech_probes(samples,[])==[]
    assert speech_probes(samples,[dict(start=0,end=16000)])==[]


def detect(answers):
    class Model:
        def detect_language(self,**kwargs):
            language,probability=next(stream)
            return language,probability,[]
    stream=iter(answers)
    return detect_speech_language(Model(),np.ones(50*16000),[dict(start=0,end=50*16000)])


def test_single_foreign_probe_does_not_switch_whole_lecture_to_mixed():
    selected,mixed,rows=detect([('ru',.95)]*4+[('en',.99)])
    assert selected=='ru' and not mixed and len(rows)==5


def test_repeated_confident_code_switching_keeps_multilingual_asr():
    selected,mixed,_=detect([('kk',.9)]*3+[('ru',.9)]*2)
    assert selected is None and mixed


def test_low_confidence_does_not_force_a_language():
    selected,mixed,_=detect([('ru',.6)]*5)
    assert selected is None and not mixed


def test_probes_cross_silent_gaps_without_losing_original_locations():
    samples=np.zeros(100*16000)
    samples[:5*16000]=1;samples[90*16000:95*16000]=2
    probes=speech_probes(samples,[dict(start=0,end=5*16000),dict(start=90*16000,end=95*16000)])
    audio,offsets=probes[2]
    assert offsets==[[4,5],[90,91]] and set(audio)=={1,2}

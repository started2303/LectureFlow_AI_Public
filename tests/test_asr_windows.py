from dataclasses import dataclass
from types import SimpleNamespace
import numpy as np
from app.services.asr_windows import transcribe_windows


@dataclass
class Word:
    start:float
    end:float
    word:str


@dataclass
class Caption:
    id:int
    start:float
    end:float
    text:str
    words:list


def test_overlapping_windows_keep_every_word_once_including_repetitions():
    rate=10;duration=65
    original=[Word(i+.1,i+.9,' бір') for i in range(duration)]
    calls=[]
    class Model:
        def transcribe(self,samples,**options):
            start=samples[0]/rate;stop=(samples[-1]+1)/rate
            calls.append((start,stop))
            words=[Word(w.start-start,w.end-start,w.word) for w in original if start<=w.start and w.end<=stop]
            return [Caption(0,0,len(samples)/rate,'',words)],SimpleNamespace(language='kk')
    segments,_=transcribe_windows(Model(),np.arange(duration*rate),{},sample_rate=rate)
    words=[w for segment in segments for w in segment.words]
    assert words==original
    assert calls==[(0,28),(24,52),(48,65)]

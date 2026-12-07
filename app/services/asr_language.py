"""Bounded language probes from VAD speech, with original audio offsets."""
from collections import Counter
import numpy as np


def speech_probes(samples, intervals, sample_rate=16000):
    """Sample up to five disjoint regions of speech time, at most 8 s each.

    Concatenation is for language detection only. ASR still receives the full
    original waveform, so silence removal cannot shift transcript timestamps.
    """
    spans=[(max(0,int(s['start'])),min(len(samples),int(s['end']))) for s in intervals]
    spans=[(a,b) for a,b in spans if b>a]
    total=sum(b-a for a,b in spans)
    count=min(5,total//(2*sample_rate))
    if not count:return []
    probes=[]
    for index in range(count):
        left=index*total//count;right=(index+1)*total//count
        width=min(right-left,8*sample_rate)
        left+=(right-left-width)//2;right=left+width
        position=0;pieces=[];offsets=[]
        for start,end in spans:
            a=max(left,position);b=min(right,position+end-start)
            if b>a:
                begin=start+a-position;stop=start+b-position
                pieces.append(samples[begin:stop]);offsets.append([begin/sample_rate,stop/sample_rate])
            position+=end-start
        probes.append((np.concatenate(pieces),offsets))
    return probes


def detect_speech_language(model, samples, intervals):
    rows=[]
    for audio,offsets in speech_probes(samples,intervals):
        language,probability,_=model.detect_language(audio=audio)
        rows.append(dict(at=offsets[0][0],intervals=offsets,language=language,
                         probability=float(probability),speech_seconds=len(audio)/16000))
    votes=Counter(row['language'] for row in rows if row['probability']>=.7)
    # A single foreign term or erroneous probe cannot make a lecture mixed.
    mixed=sum(count>=2 for count in votes.values())>=2
    selected=None
    if votes and not mixed:
        winner,count=votes.most_common(1)[0]
        if count>=2 and count>len(rows)/2:selected=winner
    return selected,mixed,rows

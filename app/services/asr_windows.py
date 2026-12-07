"""Overlapping acoustic windows; keep word centres in non-overlapping regions."""
from dataclasses import replace
import re


def transcribe_windows(model,samples,options,window_seconds=28,overlap_seconds=4,sample_rate=16000):
    if not 0<overlap_seconds<window_seconds:raise ValueError('Invalid ASR window overlap')
    duration=len(samples)/sample_rate
    step=window_seconds-overlap_seconds
    starts=list(range(0,len(samples),int(step*sample_rate)))
    first,info=model.transcribe(samples[:int(window_seconds*sample_rate)],**options)
    fixed_options={**options,'language':info.language}
    def generate():
        previous=None;sequence=0
        for index,start in enumerate(starts):
            offset=start/sample_rate
            stop=min(len(samples),start+int(window_seconds*sample_rate))
            left=0 if index==0 else offset+overlap_seconds/2
            right=duration if stop==len(samples) else offset+window_seconds-overlap_seconds/2
            if index==0:segments=first
            else:segments,_=model.transcribe(samples[start:stop],**fixed_options)
            for segment in segments:
                selected=[]
                for word in segment.words or []:
                    absolute=replace(word,start=word.start+offset,end=word.end+offset)
                    if not left<=(absolute.start+absolute.end)/2<right:continue
                    key=lambda w:re.sub(r'\W','',w.word.casefold())
                    if previous and key(absolute) and key(absolute)==key(previous):
                        overlap=min(absolute.end,previous.end)-max(absolute.start,previous.start)
                        if overlap>0 and overlap>.5*min(absolute.end-absolute.start,previous.end-previous.start):continue
                    selected.append(absolute);previous=absolute
                if selected and selected[-1].end>selected[0].start:
                    yield replace(segment,id=sequence,start=selected[0].start,end=selected[-1].end,text=''.join(w.word for w in selected).strip(),words=selected)
                    sequence+=1
    return generate(),info

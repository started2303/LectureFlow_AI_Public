"""Split long ASR captions at aligned word boundaries without dropping words."""
import re
from app.models.schemas import Segment


def split_long_segment(segment:Segment):
    words=segment.words
    # Never rebuild text if the decoder's word alignment omits part of it.
    compact=lambda value:re.sub(r'\s+','',value)
    if segment.end-segment.start<=18 or not words or compact(''.join(w['word'] for w in words))!=compact(segment.text):
        return [segment]
    groups=[];current=[]
    for index,word in enumerate(words):
        current.append(word)
        duration=word['end']-current[0]['start']
        next_start=words[index+1]['start'] if index+1<len(words) else word['end']
        if duration>=14 or (duration>=8 and (next_start-word['end']>=.25 or word['word'].rstrip().endswith(('.', '?', '!')))):
            groups.append(current);current=[]
    if current:groups.append(current)
    output=[]
    for index,group in enumerate(groups):
        start=segment.start if index==0 else group[0]['start']
        end=segment.end if index==len(groups)-1 else group[-1]['end']
        if end<=start:return [segment]
        output.append(segment.model_copy(update={'text':''.join(w['word'] for w in group).strip(),'words':group,'start':start,'end':end}))
    return output

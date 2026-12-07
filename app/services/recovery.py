"""Acoustic reanalysis; language-model guesses cannot select recovered words."""
import json
import re
import wave
from difflib import SequenceMatcher
from pathlib import Path
from app.config import settings
from app import storage
from app.services.transcription import transcribe
from app.services.cleaning import KNOWN_CORRUPTION,UNCERTAIN


def normalize(text):
    return ' '.join(re.findall(r'\w+',text.casefold()))


def suspicious(segment):
    reasons=[]
    if segment.needs_review or UNCERTAIN in segment.text:reasons.append('marked_for_review')
    if segment.avg_logprob is not None and segment.avg_logprob<-.8:reasons.append('low_segment_probability')
    probabilities=[float(w.get('probability',0)) for w in segment.words]
    if probabilities and sum(p<.5 for p in probabilities)/len(probabilities)>.2:reasons.append('low_word_probability')
    # A single uncertain educational term can be hidden by a confident
    # segment average. Keep it for targeted acoustic review, not correction.
    if any(len(str(w.get('word','')).strip())>=4 and float(w.get('probability',1))<.65
           for w in segment.words):reasons.append('uncertain_content_word')
    if KNOWN_CORRUPTION.search(segment.text) or '\ufffd' in segment.text:reasons.append('decoder_corruption')
    return reasons


def audio_crop(audio,target,start,end):
    with wave.open(str(audio),'rb') as src:
        rate=src.getframerate();src.setpos(round(start*rate))
        frames=src.readframes(round((end-start)*rate))
        with wave.open(str(target),'wb') as dst:
            dst.setparams(src.getparams());dst.writeframes(frames)


def aligned_candidate(hypothesis,start,end,offset):
    words=[]
    for segment in hypothesis.segments:
        for original in segment.words:
            word=dict(original,start=float(original['start'])+offset,end=float(original['end'])+offset)
            if start<=(word['start']+word['end'])/2<end:words.append(word)
    text=''.join(w['word'] for w in words).strip()
    probability=sum(float(w.get('probability',0)) for w in words)/len(words) if words else 0
    return dict(text=text,words=words,word_probability=probability,model=hypothesis.model,device=hypothesis.device)


def select_consensus(candidates):
    """Require two acoustically decoded, aligned hypotheses and word confidence.

    Agreement is evidence, not a calibrated accuracy estimate. Ambiguous math
    notation remains speech; no equation is reconstructed by the language model.
    """
    usable=[c for c in candidates if c['text'] and c['words'] and c['word_probability']>=.65
            and not KNOWN_CORRUPTION.search(c['text']) and UNCERTAIN not in c['text']]
    best=None;score=0
    for i,left in enumerate(usable):
        for right in usable[i+1:]:
            similarity=SequenceMatcher(None,normalize(left['text']),normalize(right['text'])).ratio()
            # A near-match can disagree precisely on a historical name or
            # technical term. Such alternatives are not acoustic consensus.
            content_words=lambda c:[w for w in normalize(c['text']).split() if len(w)>=4]
            if content_words(left)!=content_words(right):continue
            # Different mathematical digits/signs are never smoothed away.
            notation=lambda c:re.findall(r'\d+(?:[.,]\d+)?|[+\-−–=≠<>≤≥×*÷/^²³]',c['text'])
            if similarity>=.88 and notation(left)==notation(right) and similarity>score:
                best=max((left,right),key=lambda c:c['word_probability']);score=similarity
    return best,score


def reanalyze(audio,original,directory,progress=lambda *_:None,domain_hint='',indices=None,round_name='initial'):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    requested=list(indices) if indices is not None else [i for i,s in enumerate(original.segments) if suspicious(s)]
    changed=original.model_copy(deep=True);audit=[]
    with wave.open(str(audio),'rb') as src:duration=src.getnframes()/src.getframerate()
    models=[m for m in [settings.asr_kazakh_model,settings.asr_reanalysis_model] if m and (settings.model_dir/m/'model.bin').is_file()]
    models=list(dict.fromkeys(models))
    if len(models)==1:models=models*2
    for number,index in enumerate(requested):
        progress(number,len(requested))
        source=original.segments[index];start=max(0,source.start-4);end=min(duration,source.end+4)
        entry=dict(source_id=index,start=source.start,end=source.end,reasons=suspicious(source),hypotheses=[],accepted=False)
        work=directory/f'{round_name}-{index:04d}';work.mkdir(exist_ok=True)
        crop=work/'audio.wav';audio_crop(audio,crop,start,end)
        for attempt,model in enumerate(models[:2]):
            try:
                hypothesis=transcribe(crop,'auto' if original.language=='mixed' else original.language,
                    domain_hint=domain_hint,model_name=model,diagnostics=False,
                    timeout_seconds=settings.asr_reanalysis_timeout_seconds,
                    decoding={'ASR_BEAM_SIZE':8 if attempt==0 else 10,'ASR_VAD_ENABLED':'false',
                              'ASR_OVERLAP_WINDOWS':'false'},output_name=f'hypothesis-{attempt}.json')
                candidate=aligned_candidate(hypothesis,source.start,source.end,start)
                candidate['decoding_attempt']=attempt;entry['hypotheses'].append(candidate)
            except ValueError as exc:
                entry.setdefault('errors',[]).append(str(exc)[:250])
        best,agreement=select_consensus(entry['hypotheses'])
        entry['agreement']=agreement
        if best:
            changed.segments[index]=source.model_copy(update=dict(text=best['text'],words=best['words'],
                needs_review=False,review_reason=''))
            entry.update(accepted=True,selected_model=best['model'],selected_text=best['text'])
        else:
            changed.segments[index]=source.model_copy(update=dict(needs_review=True,
                review_reason='Acoustic hypotheses do not establish the wording; compare the saved audio'))
            entry['reason']='No high-confidence acoustic consensus; wording not guessed'
        audit.append(entry)
        storage.write_json(directory/f'{round_name}-audit.json',audit)
        progress(number+1,len(requested))
    storage.write_json(directory/f'{round_name}-audit.json',audit)
    changed.recognition_settings={**changed.recognition_settings,'reanalysis_round':round_name,
        'reanalysis_models':list(dict.fromkeys(models)),'reanalysis_intervals':requested}
    storage.write_json(directory/f'{round_name}-transcript.json',changed.model_dump())
    return changed,audit

import json
import re
from app.models.schemas import Transcript
from app.models.content import CleanBatch,Review,QualityError
from app.services.llm import request_json,numbers,review_claims,language_system
from app.config import settings
from app.services.grounding import source_vocabulary_guard

CLEANING_INSTRUCTIONS=(
    'Орфографияны, тыныс белгілерін және анық бұзылған терминдерді абайлап түзет. '
    'Жаңа факт қоспа. '
    'source_id мен сегменттер санын сақта; ойды басқа сегментке көшірме. '
    'Сәлемдесуді жаңа мазмұнмен алмастырма. '
    'Әріп/индекс/формула түсініксіз болса оны болжау орнына [анықталмады] деп белгіле. '
    'Тек үтір қоюмен шектелме: анық орфографиялық қате мен жалғауды түзет. '
    'Дәрісте жоқ дайын анықтама қоспа. '
    'uncertain=false болса reason бос жол болсын; reason тек анықталмаған тұстың қысқа себебі үшін. '
    'uncertain=true тек мағыналы сөзді қалпына келтіру мүмкін болмаған кезде. '
)

UNCERTAIN='[анықталмады]'
# Observed decoding failures are warnings, never a replacement dictionary.
KNOWN_CORRUPTION=re.compile(r'матеретс|құрыментіст|ұстадент|мағызды|қайлың|жиәртмен|\bяң\b',re.I)
SPELLINGS={'мағызды':'маңызды','бейгілейміз':'белгілейміз','аретінде':'ретінде','сәйкесінші':'сәйкесінше','бағандан':'бағаннан'}


def normalize_spelling(text):
    # A small orthographic lexicon, not a lecture/fact replacement table.
    def replace(match):
        word=match.group();value=SPELLINGS.get(word.lower(),word)
        return value[:1].upper()+value[1:] if word[:1].isupper() else value
    return re.sub(r'\b(?:'+ '|'.join(SPELLINGS)+r')\b',replace,text,flags=re.I)


def batches_with_ids(transcript,limit=1400):
    current=[];size=0
    for index,segment in enumerate(transcript.segments):
        if current and size+len(segment.text)>limit:
            yield current;current=[];size=0
        current.append((index,segment));size+=len(segment.text)
    if current:yield current


def source_record(index,segment):
    """Keep context tied to the immutable ASR segment and its time range."""
    return dict(source_id=index,start=segment.start,end=segment.end,text=segment.text,
                asr_needs_review=segment.needs_review)


def editing_context(raw,index):
    # Only adjacent, temporally continuous segments. Bound the prompt without
    # silently cutting a quotation or claiming a shorter text has full timing.
    target=raw.segments[index];context=[]
    for neighbor in (index-1,index+1):
        if not 0<=neighbor<len(raw.segments):continue
        segment=raw.segments[neighbor]
        gap=target.start-segment.end if neighbor<index else segment.start-target.end
        if gap>2 or len(segment.text)>600:continue
        context.append(source_record(neighbor,segment))
    return context


def annotated_text(item):
    """Apply only explicit, literal whole-word uncertainty selections."""
    if item.uncertain_spans and not item.uncertain:
        raise ValueError(f'source_id={item.source_id}: uncertain_spans requires uncertain=true')
    patterns=[]
    for span in sorted(set(item.uncertain_spans),key=len,reverse=True):
        if not span.strip() or UNCERTAIN in span:
            raise ValueError(f'source_id={item.source_id}: select actual unrecoverable words, not the marker')
        pattern=(r'(?<!\w)' if span[0].isalnum() else '')+re.escape(span)+(r'(?!\w)' if span[-1].isalnum() else '')
        if not re.search(pattern,item.text):
            raise ValueError(f'source_id={item.source_id}: uncertain_spans must be verbatim whole words in text')
        patterns.append(pattern)
    text=item.text
    for pattern in patterns:
        text=UNCERTAIN.join(re.sub(pattern,lambda _:UNCERTAIN,part) for part in text.split(UNCERTAIN))
    if item.uncertain and UNCERTAIN not in text:
        raise ValueError(f'source_id={item.source_id}: locate the unrecoverable phrase in uncertain_spans or with {UNCERTAIN} in text; preserve the intelligible remainder')
    return text


def clean_transcript(raw:Transcript,progress=lambda *_:None,model=None,target_language=None,indices=None):
    from app.services import checkpoints
    checkpoint_context=checkpoints.cleaning_context(model)
    selected=set(range(len(raw.segments))) if indices is None else set(indices)
    if any(type(i) is not int or not 0<=i<len(raw.segments) for i in selected):raise ValueError('Invalid correction source index')
    if indices is not None and target_language not in {None,raw.language}:raise ValueError('Partial correction cannot translate the whole transcript')
    cleaned=[s.model_copy(deep=True) for s in raw.segments];audit=[]
    batches=[[(i,s) for i,s in batch if i in selected] for batch in batches_with_ids(raw)]
    batches=[batch for batch in batches if batch]
    for done,batch in enumerate(batches,1):
        progress(done-1,len(batches))
        originals={index:segment for index,segment in batch}
        contexts={index:editing_context(raw,index) for index,_ in batch}
        data=[dict(**source_record(index,s),editing_text=normalize_spelling(s.text),
                   context_only=contexts[index]) for index,s in batch]
        # Context IDs are readable evidence, never editing targets. Constrain
        # Ollama's JSON grammar as well as validating the returned IDs in Python.
        response_schema=CleanBatch.model_json_schema()
        response_schema['$defs']['CleanItem']['properties']['source_id']['enum']=sorted(originals)
        response_schema['properties']['segments'].update(minItems=len(originals),maxItems=len(originals))
        def validate(value):
            if sorted(s.source_id for s in value.segments)!=sorted(originals):raise ValueError('Return each input source_id exactly once; do not merge or omit segments')
            for item in value.segments:
                original=originals[item.source_id].text
                added=numbers(item.text)-numbers(original)
                missing=numbers(original)-numbers(item.text)
                if added:raise ValueError(f'Do not add or change digits: source_id={item.source_id}, added={sorted(added)}; preserve original number notation or mark the unclear part [анықталмады]')
                if missing and not (item.uncertain or UNCERTAIN in item.text):raise ValueError(f'Do not omit source numbers: source_id={item.source_id}, missing={sorted(missing)}; keep them or mark the unclear part uncertain')
                if '=' in item.text and '=' not in original:
                    raise ValueError(f'source_id={item.source_id}: do not reconstruct equations from speech. The source contains no written equals sign; preserve spoken letters and numbers in words, or mark the unclear phrase uncertain.')
                from app.services.numeric_evidence import numeric_guard,formula_guard
                numeric_guard(item.text,original);numeric_guard(original,item.text)
                formula_guard(item.text,original);formula_guard(original,item.text)
                if len(item.text)>max(100,len(original)*2):raise ValueError('Do not expand source content')
        checkpoint_path=checkpoints.address(checkpoint_context,data,raw.language,target_language or raw.language)
        restored=checkpoints.read(checkpoint_path)
        if restored:
            try:
                draft=CleanBatch.model_validate(restored['draft']);validate(draft)
                review=Review.model_validate(restored['review'])
                if any(issue.item_id not in originals for issue in review.issues):raise ValueError('Checkpoint review IDs changed')
            except (ValueError,KeyError,TypeError):restored=None
        if not restored:
            draft=request_json(CleanBatch,CLEANING_INSTRUCTIONS+'Тіл: '+(target_language or raw.language)+
            '\nSource language: '+raw.language+'. Preserve meaning; translate accurately only if the requested output language differs. '+
            f'\nFor uncertain=true, select the actual unrecoverable whole words in uncertain_spans, copied exactly from your text. '
            f'The application inserts {UNCERTAIN} for those spans. Keep intelligible parts; do not put uncertainty only in reason.\n'
            'Each top-level record is an editing target. text is the exact original ASR; editing_text offers spelling normalization. '
            'context_only contains neighboring ASR segments with their own source_id and time range, including across batch boundaries. '
            'Use context only to understand grammar and sentence continuity. It is unverified ASR, not independent confirmation. '
            'Do not copy its facts, numbers, words or formulas into the target, complete a sentence with its words, or return extra segments for context_only. '
            'Preserve each target time range and word ownership; ambiguous mathematical indices still require review.\n'
            +json.dumps(data,ensure_ascii=False),validate,model=model,format_schema=response_schema,
            system=language_system(target_language or raw.language))
            comparison=[dict(item_id=item.source_id,claim=annotated_text(item),evidence=[originals[item.source_id].text]) for item in draft.segments]
            review=review_claims(comparison,'This is transcript editing: spelling, punctuation and obvious grammar correction are allowed. '
            'Meaning, numbers and important ideas must be preserved. The edited text must be intelligible in the requested language ('+(target_language or raw.language)+'). Accurate translation is allowed when source and output languages differ. Do not repeat garbled ASR. '
            'An explicit [анықталмады] marker is an acknowledged gap, not a factual claim. Check the meaning of the remaining text against the evidence; do not guess the gap. '
            'If the original is unintelligible and the edited text repeats gibberish, return unclear. Do not guess missing mathematical indices or definitions.')
        if any(issue.item_id not in originals for issue in review.issues):raise QualityError('Мәтінді тексеруші жарамсыз сегмент нөмірін қайтарды.')
        checkpoints.write(checkpoint_path,draft,review)
        rejected={issue.item_id:issue.reason for issue in review.issues}
        unclear_source={issue.item_id for issue in review.issues if issue.verdict=='unclear'}
        model_rejected=set(rejected);vocabulary_rejected=set()
        for item in sorted(draft.segments,key=lambda s:s.source_id):
            original=originals[item.source_id]
            if not item.uncertain and (target_language or raw.language)==raw.language:
                try:source_vocabulary_guard(normalize_spelling(item.text),normalize_spelling(original.text))
                except ValueError as exc:
                    rejected[item.source_id]=str(exc);vocabulary_rejected.add(item.source_id)
            text=original.text if item.source_id in rejected else normalize_spelling(annotated_text(item))
            uncertain=original.needs_review or item.uncertain or item.source_id in unclear_source or UNCERTAIN in text or bool(KNOWN_CORRUPTION.search(text))
            text=KNOWN_CORRUPTION.sub(UNCERTAIN,text)
            reason=rejected.get(item.source_id,item.reason if uncertain else '')
            # Repeated syllables and decoder replacement characters are not facts.
            if '\ufffd' in text or re.search(r'(\w{4,24})\1\1',text,re.I):
                text=re.sub(r'\S*\ufffd\S*',UNCERTAIN,text)
                text=re.sub(r'(\w{4,24})\1\1',UNCERTAIN,text,flags=re.I);uncertain=True
                reason='Decoder corruption or repeated token sequence; compare with audio'
            cleaned[item.source_id]=original.model_copy(update={'text':text,'needs_review':uncertain,'review_reason':reason})
            audit.append(dict(source_id=item.source_id,original=original.text,clean=text,needs_review=uncertain,reason=reason,
                source_start=original.start,source_end=original.end,context_only=contexts[item.source_id],
                draft_text=item.text,draft_uncertain=item.uncertain,draft_reason=item.reason,uncertain_spans=item.uncertain_spans,
                review_rejected=item.source_id in model_rejected,vocabulary_rejected=item.source_id in vocabulary_rejected,
                review_reason=rejected.get(item.source_id,''),asr_needs_review=original.needs_review))
        if restored and checkpoint_context:
            with (checkpoint_context['directory']/'cleaning-checkpoint-hits.jsonl').open('a',encoding='utf-8') as stream:
                stream.write(json.dumps(dict(batch=done,source_ids=sorted(originals),checkpoint=checkpoint_path.name,revalidated=True))+'\n')
        progress(done,len(batches))
    return raw.model_copy(update={'segments':cleaned,'language':target_language or raw.language}),audit


def merge_corrections(previous,corrected,indices):
    """Жаңа акустикалық дәлелі бар аралықтарды ғана ауыстырады."""
    if len(previous.segments)!=len(corrected.segments):raise ValueError('Correction alignment changed')
    result=previous.model_copy(deep=True)
    for i in indices:
        old,new=previous.segments[i],corrected.segments[i]
        if (old.start,old.end)!=(new.start,new.end):raise ValueError('Correction timestamps changed')
        result.segments[i]=new.model_copy(deep=True)
    return result


def prepare_evidence(raw:Transcript,progress=lambda *_:None,target_language=None):
    """Keep ASR as evidence; academic wording is written once during extraction.

    Only the closed orthographic lexicon is applied here. Raw words, uncertainty,
    timestamps and confidence metadata remain available separately and unchanged.
    """
    if target_language not in {None,raw.language}:raise ValueError('Evidence preparation cannot translate the transcript')
    result=raw.model_copy(deep=True);audit=[]
    from app.services.numeric_evidence import numeric_guard,formula_guard
    for index,(before,after) in enumerate(zip(raw.segments,result.segments)):
        text=normalize_spelling(before.text)
        numeric_guard(text,before.text);numeric_guard(before.text,text)
        formula_guard(text,before.text);formula_guard(before.text,text)
        after.text=text
        audit.append(dict(source_id=index,original=before.text,clean=text,
            source_start=before.start,source_end=before.end,needs_review=before.needs_review,
            reason=before.review_reason,method='closed_orthographic_lexicon_only',llm_calls=0))
    progress(len(raw.segments),len(raw.segments))
    return result,audit


def transcript_gate(transcript):
    reliable=[(i,s) for i,s in enumerate(transcript.segments) if not s.needs_review and UNCERTAIN not in s.text and not KNOWN_CORRUPTION.search(s.text)]
    # [unknown] is short: use raw word weights so replacing 90% of the lecture
    # with markers cannot make the remaining 10% look sufficiently reliable.
    weight=lambda s:max(len(s.text),len(''.join(w.get('word','') for w in s.words)))
    total=sum(weight(s) for s in transcript.segments);usable=sum(weight(s) for _,s in reliable)
    if len(reliable)<3 or usable<max(120,total*.65):
        raise QualityError('Мәтін сапасы презентация жасауға жеткіліксіз. [анықталмады] деп белгіленген тұстарды бейнемен салыстырып түзетіңіз немесе анық дыбысы бар бейне жүктеңіз.')
    return reliable

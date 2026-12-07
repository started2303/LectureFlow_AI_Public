"""Per-claim translation validation with one bounded evidence-bound repair."""
import json
import re
from collections import defaultdict
from app.models.claims import ClaimTranslations
from app.services import llm
from app.services.content import evidence_guard
from app.services.numeric_evidence import formula_guard,numeric_guard
from app.services.academic_guard import validate_assertion
from app.services.languages import check_script
from app.services.grounding import translation_term_guard


def normalize_kazakh_terms(text):
    # Closed lexical substitutions only. Never guess corrupted ASR words,
    # change quoted literals, or create a missing mathematical condition.
    if any(mark in text for mark in ('`','"','«','»')):return text
    text=re.sub(r'\bматрицей(?=\s+деп\b)',lambda m:'Матрица' if m[0][0].isupper() else 'матрица',text,flags=re.I)
    return re.sub(r'\bтаблица\b',lambda m:'Кесте' if m[0][0].isupper() else 'кесте',text,flags=re.I)


def translate_claims(claims,language):
    accepted={};events=[]

    def request(ids,repair=False):
        records=[dict(claim_id=i,text=claims[i].text,source_ids=claims[i].source_ids) for i in ids]
        target={'kk':'Kazakh (қазақ тілі)','ru':'Russian','en':'English'}[language]
        task='Correct only these rejected or missing translations using their original assertions.' if repair else 'Translate every supplied assertion.'
        prompt=(task+' Target language: '+target+'. Return each claim_id unchanged and put ONLY its translated sentence in text. '
            'The input text fields are SOURCE sentences, never output to copy. Do not explain the translation. '
            'Preserve mathematical meaning, numerical roles, qualifications and source notation. '
            'Do not introduce formulas, symbols, examples, commentary or facts absent from the source sentence. '
            'For Kazakh use native terms жол, баған, өлшем for row, column, dimensions. '
            'Translate a general scalar as сан, without adding the number one.\n'+json.dumps(records,ensure_ascii=False))
        if repair:
            prompt+='\nValidation findings: '+json.dumps([e for e in events if e.get('claim_id') in ids],ensure_ascii=False)[-2500:]
        try:
            value=llm.request_json(ClaimTranslations,prompt,lambda _:None,
                system=llm.language_system(language),max_attempts=1 if repair else 2)
            events.extend(dict(stage='translation_structure',**r) for r in value._rejections)
            return value.claims
        except ValueError as exc:
            events.append(dict(stage='translation_structure',reason=str(exc)[:1500]))
            return []

    def validate(items,expected,stage):
        grouped=defaultdict(list)
        for item in items:
            if item.claim_id not in expected:
                events.append(dict(stage=stage,claim_id=item.claim_id,reason='Unknown or unrequested claim_id; ignored'))
            else:
                grouped[item.claim_id].append(item.text)
        ready={}
        for i in expected:
            texts=set(grouped[i])
            if len(texts)!=1:
                events.append(dict(stage=stage,claim_id=i,reason='Missing or conflicting duplicate translation'))
                continue
            text=next(iter(texts))
            try:
                check_script(text,language)
                normalize=lambda s:' '.join(re.findall(r'\w+',s.casefold()))
                prose=any(len(w)>=3 for w in re.findall(r'[^\W\d_]+',claims[i].text))
                if prose and normalize(text)==normalize(claims[i].text):raise ValueError('The original prose was copied instead of translated into '+language)
                if language=='kk':
                    normalized_text=normalize_kazakh_terms(text)
                    if normalized_text!=text:events.append(dict(stage='terminology_normalization',claim_id=i,before=text,after=normalized_text))
                    text=normalized_text
                evidence_guard(text,claims[i].text)
                # Translation must retain stated quantities, unlike extraction
                # of one assertion from a longer multi-fact source segment.
                numeric_guard(claims[i].text,text)
                formula_guard(claims[i].text,text)
                translation_term_guard(text,claims[i].text)
                validate_assertion(text,claims[i].text)
            except ValueError as exc:
                events.append(dict(stage=stage,claim_id=i,draft=text,reason=str(exc)))
                continue
            ready[i]=text
        if ready:
            try:
                review=llm.review_claims([dict(item_id=i,claim=text,evidence=[claims[i].text]) for i,text in ready.items()],
                    ('Independently reassess this repaired translation against its original source. ' if stage=='translation_repair' else '')+
                    'Check faithful multilingual translation with identical mathematical meaning. Requested output language: '+language+'. Reject copied prose in another language. Match ordinal labels, row/column roles and indices; reject swapped roles, altered values, formulas or new facts.',scientific=True)
                rejected={issue.item_id:issue.reason for issue in review.issues}
                # A malformed reviewer ID cannot authorize unrelated items.
                if any(i not in ready for i in rejected):raise ValueError('Translation reviewer returned an unknown claim_id')
            except ValueError as exc:
                rejected={i:'Semantic review could not be validated: '+str(exc)[:500] for i in ready}
            for i,text in ready.items():
                if i in rejected:
                    events.append(dict(stage=stage,claim_id=i,draft=text,reason=rejected[i]))
                else:
                    accepted[i]=text

    ids=list(claims)
    for at in range(0,len(ids),6):
        batch=ids[at:at+6]
        validate(request(batch),batch,'translation_validation')
        missing=[i for i in batch if i not in accepted]
        if missing:
            validate(request(missing,repair=True),missing,'translation_repair')
    excluded=[i for i in ids if i not in accepted]
    return accepted,dict(events=events,excluded_claim_ids=excluded,
        source_ids={str(i):claims[i].source_ids for i in ids},repair_limit='one repair per failed claim; valid neighbours retained')

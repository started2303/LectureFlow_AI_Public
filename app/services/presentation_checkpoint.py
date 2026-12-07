"""A verified presentation checkpoint survives renderer/export failures.

Theme is deliberately excluded: changing design must not run analysis again.
Checksums, code/model digests, exact claims and current source guards are checked
before restoring a deck. Failed or incomplete quality reports are never cached.
"""
import hashlib
import json
import httpx
from app import storage
from app.config import ROOT,settings
from app.models.schemas import Deck
from app.models.content import QualityReport


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def key(writing_signature,content,language,education):
    if not writing_signature:return None
    name=settings.language_verification_model or settings.verification_model
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            response=client.get(settings.ollama_url+'/api/tags');response.raise_for_status()
        model=next(m['digest'] for m in response.json()['models'] if name in {m.get('name'),m.get('model')})
    except (httpx.HTTPError,ValueError,KeyError,TypeError,StopIteration):return None
    paths=['atomic_content.py','languages.py','claim_translation.py','storyboard.py',
           'presentation_design.py','education.py','endmatter.py','content.py','presentation_checkpoint.py']
    code={p:hashlib.sha256((ROOT/'app/services'/p).read_bytes()).hexdigest() for p in paths}
    return digest(dict(version=1,writing=writing_signature,content=content.model_dump(),language=language,
                       language_model=model,education=education.model_dump(),code=code))


def read(directory,signature,content,transcript,education,language):
    if not signature:return None
    try:
        record=json.loads((directory/'presentation-checkpoint.json').read_text(encoding='utf8'))
        if record['key']!=signature or digest(record['payload'])!=record['sha256']:return None
        deck=Deck.model_validate(record['payload']['deck']);report=QualityReport.model_validate(record['payload']['quality'])
        if deck.language!=language or report.status!='passed':return None
        if report.language_report.get('status')!='passed' or report.language_report.get('requested')!=language:return None
        expected={c.id for c in content.claims if c.duplicate_of is None}
        assigned=[i for s in deck.slides if s.origin=='lecture' and not s.recap for i in s.claim_ids]
        if len(assigned)!=len(expected) or set(assigned)!=expected:return None
        texts={int(i):text for i,text in report.claim_report['texts'].items()}
        if language==content.language and texts!={c.id:c.text for c in content.claims if c.duplicate_of is None}:return None
        for slide in deck.slides:
            if slide.origin!='lecture' or slide.layout in {'title','references'}:continue
            if slide.bullets!=[texts[i] for i in slide.claim_ids]:return None
        from app.services.content import structural_quality
        from app.services.academic_writing import editorial_gate
        structural_quality(deck,transcript,education)
        if editorial_gate(deck)['status']!='passed':return None
        return deck,report
    except (OSError,ValueError,KeyError,TypeError,IndexError):return None


def write(directory,signature,deck,report):
    if not signature or report.status!='passed':return
    payload=dict(deck=deck.model_dump(),quality=report.model_dump())
    storage.write_json(directory/'presentation-checkpoint.json',dict(key=signature,sha256=digest(payload),payload=payload))

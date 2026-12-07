"""Validated academic writing checkpoint, independent of slide planning."""
import hashlib
import json
import httpx
from app import storage
from app.config import ROOT,settings
from app.models.content import VerifiedLecture


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def key(source_signature):
    if not source_signature:return None
    names={settings.academic_writer_model or settings.ollama_model,settings.verification_model,
           settings.scientific_critic_model or settings.verification_model}
    names.update(n for n in [settings.academic_review_model,settings.academic_example_review_model] if n)
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            response=client.get(settings.ollama_url+'/api/tags');response.raise_for_status()
        installed=response.json()['models']
        models={name:next((m['digest'] for m in installed if name in {m.get('name'),m.get('model')}),None) for name in names}
        if not all(models.values()):return None
    except (httpx.HTTPError,ValueError,KeyError,TypeError):return None
    paths=['services/academic_writing.py','services/academic_guard.py','services/numeric_evidence.py',
           'services/grounding.py','services/llm.py','services/academic_cache.py']
    code={name:hashlib.sha256((ROOT/'app'/name).read_bytes()).hexdigest() for name in paths}
    from app.services.pipeline_cache import review_code
    code['services/llm.py']=hashlib.sha256(review_code((ROOT/'app/services/llm.py').read_text(encoding='utf8')).encode()).hexdigest()
    knowledge={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'data/knowledge').glob('*') if p.is_file()}
    return digest(dict(version=1,source=source_signature,models=models,code=code,knowledge=knowledge))


def read(directory,signature,transcript):
    if not signature:return None
    try:
        value=json.loads((directory/'academic-cache.json').read_text(encoding='utf-8'))
        if value['key']!=signature or value['sha256']!=digest(value['content']):return None
        content=VerifiedLecture.model_validate(value['content'])
        if content.draft_gaps:return None
        from app.services.atomic_content import coverage_gaps
        from app.services.academic_writing import editorial_problems,check_symbol_case,EDITORIAL_FUNCTION_WORDS
        from app.services.content import evidence_guard
        from app.services.grounding import source_vocabulary_guard
        canonical={c.id for c in content.claims if c.duplicate_of is None}
        if len(canonical)<3 or coverage_gaps(content,transcript):return None
        from app.services.lecture_coverage import analyze
        if analyze(content,transcript)['missing_units']:return None
        for claim in content.claims:
            if len(claim.source_ids)!=len(claim.source_quotes) or len(claim.source_ids)!=len(claim.source_timestamps):return None
            if claim.duplicate_of is not None and claim.duplicate_of not in canonical:return None
            for index,quote,at in zip(claim.source_ids,claim.source_quotes,claim.source_timestamps):
                if not 0<=index<len(transcript.segments):return None
                source=transcript.segments[index]
                if source.text!=quote or source.start!=at or source.needs_review:return None
            if claim.duplicate_of is not None:continue
            if editorial_problems(claim.text):return None
            proof=' '.join(claim.source_quotes)
            evidence_guard(claim.text,proof);source_vocabulary_guard(claim.text,proof+' '+EDITORIAL_FUNCTION_WORDS)
            check_symbol_case(claim.text,proof)
        return content
    except (OSError,ValueError,KeyError,TypeError,IndexError):return None


def write(directory,signature,content,transcript):
    # Draft-mode content (unverified gate places) never enters the cache.
    if not signature or getattr(content,'draft_gaps',None):return
    from app.services.atomic_content import coverage_gaps
    if coverage_gaps(content,transcript):return
    from app.services.lecture_coverage import analyze
    if analyze(content,transcript)['missing_units']:return
    value=content.model_dump()
    storage.write_json(directory/'academic-cache.json',dict(key=signature,sha256=digest(value),content=value))

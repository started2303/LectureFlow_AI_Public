"""Per-job cache of validated intermediate data, keyed by content, code and model digests."""
import hashlib
import ast
import json
import httpx
from app.config import ROOT,settings
from app import storage
from app.models.content import VerifiedLecture,EducationalContent


def extraction_code(source):
    """Fingerprint analysis functions, without coupling them to slide planning.

    Include module-level imports/assignments and every function preceding the
    generate_deck boundary. New analysis helpers are therefore included too.
    """
    tree=ast.parse(source)
    selected=[]
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name=='generate_deck':break
        selected.append(node)
    return ast.dump(ast.Module(body=selected,type_ignores=[]),include_attributes=False)


def review_code(source):
    """Approved facts depend on review policy, not transport timing/counters."""
    tree=ast.parse(source)
    names={'language_system','review_claims','_review_claims'}
    selected=[n for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom)) or
              isinstance(n,(ast.Assign,ast.AnnAssign)) and any(
                  isinstance(t,ast.Name) and t.id.startswith('SYSTEM_') for t in getattr(n,'targets',[getattr(n,'target',None)])) or
              isinstance(n,ast.FunctionDef) and n.name in names]
    return ast.dump(ast.Module(body=selected,type_ignores=[]),include_attributes=False)


def language_source_code(source):
    tree=ast.parse(source)
    selected=[n for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom,ast.Assign,ast.AnnAssign)) or
              isinstance(n,ast.FunctionDef) and n.name in {'language_name','check_script'}]
    return ast.dump(ast.Module(body=selected,type_ignores=[]),include_attributes=False)


def key(transcript):
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            response=client.get(settings.ollama_url+'/api/tags');response.raise_for_status()
            models=response.json()['models']
        names=[settings.ollama_model,settings.verification_model,settings.scientific_critic_model or settings.verification_model]
        digests={name:next((m.get('digest') for m in models if name in {m.get('name'),m.get('model')}),None) for name in names}
        if not all(digests.values()):return None
    except (httpx.HTTPError,ValueError,KeyError):return None
    files=['services/numeric_evidence.py','services/structured_output.py','services/lecture_coverage.py',
           'services/academic_guard.py','services/grounding.py','services/cleaning.py','services/content.py',
           'services/llm.py','services/languages.py','services/slide_critic.py','models/content.py','models/claims.py','models/schemas.py']
    files+=['services/source_disposition.py','services/lecture_coverage.py']
    codes={name:hashlib.sha256((ROOT/'app'/name).read_bytes()).hexdigest() for name in files}
    for name,project in [('services/llm.py',review_code),('services/languages.py',language_source_code)]:
        codes[name]=hashlib.sha256(project((ROOT/'app'/name).read_text(encoding='utf8')).encode()).hexdigest()
    code=extraction_code((ROOT/'app/services/atomic_content.py').read_text(encoding='utf-8'))
    codes['services/atomic_content.py:source_analysis']=hashlib.sha256(code.encode()).hexdigest()
    value=dict(version=4,transcript=transcript.model_dump(),models=digests,code=codes,
               analysis_window_chars=settings.analysis_window_chars,
               think=settings.ollama_think,context=8192)
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def read(directory,signature,transcript):
    path=directory/'content-cache.json'
    if not signature or not path.is_file() or (directory/'artifact-review.json').is_file():return None
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        if value['key']!=signature:return None
        checksum=hashlib.sha256(json.dumps(value['content'],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        if checksum!=value.get('payload_sha256'):return None
        content=VerifiedLecture.model_validate(value['content'])
        if content.draft_gaps:return None
        from app.services.source_disposition import limitations
        if content.source_limitations!=limitations(transcript):return None
        if not content.claims:return None
        from app.services.grounding import heading_vocabulary_guard
        for unit in content.learning_units:
            ids=unit.source_ids+unit.context_source_ids
            if any(not 0<=i<len(transcript.segments) or transcript.segments[i].needs_review for i in ids):return None
            if any(not any(abs(i-j)<=4 and abs(transcript.segments[i].start-transcript.segments[j].start)<=30
                           for j in unit.source_ids) for i in unit.context_source_ids):return None
            heading_vocabulary_guard(unit.title,' '.join(transcript.segments[i].text for i in ids))
        from app.services.atomic_content import coverage_gaps
        if coverage_gaps(content,transcript):return None
        from app.services.lecture_coverage import analyze
        if analyze(content,transcript)['missing_units']:return None
        from app.services.content import evidence_guard
        from app.services.grounding import source_vocabulary_guard
        from app.services.academic_guard import validate_assertion
        for claim in content.claims:
            if len(claim.source_ids)!=len(claim.source_quotes) or len(claim.source_ids)!=len(claim.source_timestamps):return None
            for index,quote,timestamp in zip(claim.source_ids,claim.source_quotes,claim.source_timestamps):
                if not 0<=index<len(transcript.segments):return None
                segment=transcript.segments[index]
                if segment.needs_review or quote!=segment.text or timestamp!=segment.start:return None
            proof=' '.join(claim.source_quotes)
            evidence_guard(claim.text,proof);source_vocabulary_guard(claim.text,proof);validate_assertion(claim.text,proof)
        return content
    except (ValueError,KeyError,IndexError,TypeError):return None


def write(directory,signature,content):
    # Draft-mode content (unverified gate places) never enters the cache.
    if getattr(content,'draft_gaps',None):return
    if signature:
        value=content.model_dump()
        digest=hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        storage.write_json(directory/'content-cache.json',dict(key=signature,content=value,payload_sha256=digest))

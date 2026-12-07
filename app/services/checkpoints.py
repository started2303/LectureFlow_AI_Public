"""Versioned, checksummed checkpoints for individually validated model batches."""
import hashlib
import json
import httpx
from app import storage
from app.config import ROOT,settings
from app.services import llm


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def cleaning_context(model=None):
    directory=llm.AUDIT_DIRECTORY.get()
    if directory is None:return None
    names={model or settings.ollama_model,settings.verification_model}
    try:
        with httpx.Client(timeout=3,trust_env=False) as client:
            response=client.get(settings.ollama_url+'/api/tags');response.raise_for_status()
        models={m['name']:m.get('digest') for m in response.json()['models']}
        if any(not models.get(name) for name in names):return None
    except (httpx.HTTPError,ValueError,KeyError,TypeError):return None
    dependencies=['services/cleaning.py','services/checkpoints.py','services/llm.py',
        'services/numeric_evidence.py','services/grounding.py','models/content.py','models/schemas.py']
    code={name:hashlib.sha256((ROOT/'app'/name).read_bytes()).hexdigest() for name in dependencies}
    return dict(directory=directory,policy=dict(version=1,models={n:models[n] for n in sorted(names)},code=code,
        think=settings.ollama_think,num_ctx=8192,num_batch=settings.ollama_num_batch))


def address(context,data,source_language,target_language):
    if not context:return None
    signature=digest(dict(policy=context['policy'],input=data,source_language=source_language,target_language=target_language))
    return context['directory']/'cleaning-checkpoints'/(signature+'.json')


def read(path):
    if path is None or not path.is_file():return None
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        if value['version']!=1 or digest(value['payload'])!=value['sha256']:return None
        return value['payload']
    except (ValueError,KeyError,TypeError):return None


def write(path,draft,review):
    if path is None:return
    path.parent.mkdir(parents=True,exist_ok=True)
    payload=dict(draft=draft.model_dump(),review=review.model_dump())
    storage.write_json(path,dict(version=1,payload=payload,sha256=digest(payload)))

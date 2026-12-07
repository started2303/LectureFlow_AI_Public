"""Explicit offline migration after notes orchestration changes; never promote drafts.

Reconstruct both policies, require unchanged review dependencies and concepts key,
then revalidate every payload. Originals remain intact. No model/network calls.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.check_resume_cache import offline_tags,install_offline


def migrate(directory,old_services,models_dir,apply=False):
    tags=offline_tags(models_dir);install_offline(tags)
    from app.config import settings
    from app import storage
    from app.models.schemas import Transcript
    from app.services import academic_notes as n,pipeline_cache
    current=Path(n.__file__).parent
    names=['academic_notes.py','llm.py','numeric_evidence.py','slide_critic.py','academic_guard.py','languages.py','study.py','source_disposition.py']
    hashes=lambda base:{name:hashlib.sha256((base/name).read_bytes()).hexdigest() for name in names}
    before,after=hashes(old_services),hashes(current)
    if any(before[name]!=after[name] for name in names if name!='academic_notes.py'):
        raise ValueError('Review dependencies changed; migration cannot reuse accepted verdicts')
    result=json.loads((directory/'result.json').read_text(encoding='utf8'))
    t=Transcript.model_validate(result['transcript'] if result.get('cleaning_complete') or result.get('edited') else result.get('raw_transcript',result['transcript']))
    content=pipeline_cache.read(directory,pipeline_cache.key(t),t)
    if content is None:raise ValueError('Current concepts cache must validate')
    models={name:next(r['digest'] for r in tags if r['name']==name) for name in
        {settings.notes_writer_model(t.language),settings.verification_model,settings.scientific_critic_model or settings.verification_model}}
    common=dict(models=models,think=settings.ollama_think,source=n.digest(t.model_dump()),content=n.digest(content.model_dump()),language=t.language)
    batches=n.source_sections(content,t);entries=[]
    for index,batch in enumerate(batches):
        context=n.passage_context(batches,index);source={r['source_id']:r['text'] for r in context}
        keys=[n.digest(dict(policy=dict(**common,code=code),batch=batch,context=context)) for code in (before,after)]
        for suffix,validator in [('.json',n.validate_section),('.draft.json',n.validate_draft)]:
            old=directory/'notes-checkpoints'/(keys[0]+suffix)
            target=old.with_name(keys[1]+suffix)
            if not old.is_file():continue
            entry=dict(section=index+1,kind='draft' if suffix.startswith('.draft') else 'accepted',source=old.name,target=target.name)
            try:
                saved=json.loads(old.read_text(encoding='utf8'))
                if saved['sha256']!=n.digest(saved['payload']):raise ValueError('Checksum mismatch')
                validator(n.NotesSection.model_validate(saved['payload']),source,t.language)
                if target!=old and target.exists():
                    if json.loads(target.read_text(encoding='utf8'))['payload']!=saved['payload']:raise ValueError('Target differs; refusing overwrite')
                elif apply and target!=old:
                    storage.write_json(target,dict(**saved,migration=dict(source=old.name,old_code=before,new_code=after)))
                entry['status']='validated'
            except (ValueError,KeyError,TypeError) as exc:entry.update(status='rejected',reason=str(exc))
            entries.append(entry)
    return dict(applied=apply,network='blocked',concepts='hit',entries=entries)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('job_dir',type=Path);p.add_argument('--old-services',type=Path,required=True)
    p.add_argument('--models-dir',type=Path,default=Path.home()/'.ollama/models')
    p.add_argument('--apply',action='store_true');p.add_argument('--report',type=Path,required=True)
    a=p.parse_args();report=migrate(a.job_dir,a.old_services,a.models_dir,a.apply)
    a.report.parent.mkdir(parents=True,exist_ok=True)
    a.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print('Validated:',sum(e['status']=='validated' for e in report['entries']),'Rejected:',sum(e['status']=='rejected' for e in report['entries']))

"""Prepare an isolated, unapproved notes revision without inference.

Only a NEW output directory is written. The production notes builder will read
the replacement as a draft and must bind sources and run its scientific critic.
The merged notes preview is for review only and is never a manual-notes override.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.models.content import EducationalContent,VerifiedLecture
from app.models.schemas import Transcript
from app.services import academic_notes as notes,pipeline_cache


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def write_new(path,value):
    with path.open('x',encoding='utf8') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2)
        stream.write('\n')


def file_hash(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def inventory(directory):
    return {p.relative_to(directory).as_posix():file_hash(p) for p in sorted(directory.rglob('*')) if p.is_file()}


def checkpoint_key(content,transcript,models,index):
    # Match academic_notes.build exactly; do not alter its cache policy.
    names=['academic_notes.py','llm.py','numeric_evidence.py','slide_critic.py','academic_guard.py','languages.py','study.py','source_disposition.py']
    code={name:file_hash(Path(notes.__file__).parent/name) for name in names}
    policy=dict(models=models,code=code,think=settings.ollama_think,
        source=notes.digest(transcript.model_dump()),content=notes.digest(content.model_dump()),language=transcript.language)
    batches=notes.source_sections(content,transcript)
    if not 0<=index<len(batches):raise ValueError('Section number is outside the source partition')
    context=notes.passage_context(batches,index)
    return notes.digest(dict(policy=policy,batch=batches[index],context=context)),batches[index],context


def prepare(source,output,audit_path,models,section=6):
    source=source.resolve();output=output.resolve()
    if output==source or source in output.parents or output in source.parents:
        raise ValueError('Revision directory must be separate from the source job')
    if output.exists():raise FileExistsError('Revision already exists; choose a new version, never overwrite it')
    before=inventory(source)
    result=read(source/'result.json')
    if not (result.get('cleaning_complete') or result.get('edited')):
        raise ValueError('A completed/edited transcript is required; no ASR is permitted here')
    transcript=Transcript.model_validate(result['transcript'])
    content=VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
    education=EducationalContent.model_validate(result.get('notes_education') or result['educational_content'])
    signature=pipeline_cache.key(transcript)
    cached=pipeline_cache.read(source,signature,transcript) if signature else None
    if cached is None or cached.model_dump()!=content.model_dump():
        raise ValueError('Current concepts cache must match the notes source content')
    base=read(source/'academic-notes.json');notes.validate_saved(base,content,transcript,education)
    audit=read(audit_path)
    if audit.get('status')!='needs_review':raise ValueError('Input must be an unapproved revision proposal')
    for source_id,text in audit['source_quotes'].items():
        i=int(source_id)
        if not 0<=i<len(transcript.segments) or transcript.segments[i].text!=text:
            raise ValueError('Proposal evidence changed')
    key,batch,context=checkpoint_key(content,transcript,models,section-1)
    draft_name=key+'.draft.json';old_draft=source/'notes-checkpoints'/draft_name
    if (source/'notes-checkpoints'/(key+'.json')).exists():
        raise ValueError('The target section already has an accepted checkpoint; explicit replacement review is required')
    original=read(old_draft)
    if original['sha256']!=notes.digest(original['payload']):raise ValueError('Original draft checksum mismatch')
    proposal=notes.NotesSection.model_validate(audit['proposal'])
    proof={r['source_id']:r['text'] for r in context}
    if any(transcript.segments[i].needs_review for p in proposal.paragraphs for i in p.source_ids if i in proof):
        raise ValueError('Proposal cites uncertain source evidence')
    notes.validate_section(proposal,proof,transcript.language)
    primary={r['source_id'] for r in batch}
    if not proposal.paragraphs or any(not primary.intersection(p.source_ids) for p in proposal.paragraphs):
        raise ValueError('Every proposed paragraph must explain this primary passage')
    # A pending replacement must not silently duplicate or replace accepted prose.
    if any(primary.intersection(ids) for s in base['sections'] if s['origin']=='lecture' for ids in s['paragraph_source_ids']):
        raise ValueError('Target passage already has lecture prose; prepare an explicit span replacement instead')
    payload=proposal.model_dump()
    revision_id=notes.digest(dict(base=base['key'],original=original['sha256'],proposal=payload,checkpoint=key))
    ids=sorted({i for p in proposal.paragraphs for i in p.source_ids})
    pending=dict(title=proposal.title,origin='lecture',text=[p.text for p in proposal.paragraphs],
        paragraph_source_ids=[p.source_ids for p in proposal.paragraphs],
        source_timestamps=[transcript.segments[i].start for i in ids],source_excerpts=[transcript.segments[i].text for i in ids],
        citations=[],formula='',matrix=[],result_matrix=[],review_status='needs_review',revision_id=revision_id)
    merged=copy.deepcopy(base)
    insert=next((i for i,s in enumerate(merged['sections']) if min((j for group in s.get('paragraph_source_ids',[]) for j in group),default=10**9)>min(ids)),len(merged['sections']))
    merged['sections'].insert(insert,pending)
    merged.update(status='partial_source_checked',notes_quality='needs_review',draft=True,
        review_method='pending_section_revision',
        pending_revision=dict(id=revision_id,section=section,source_ids=ids,verified=False),
        coverage=dict(status='needs_review',review_reasons=[dict(kind='pending_section_revision',source_ids=ids,
            reason='New prose needs independent source binding, scientific review and a fresh complete coverage audit.')],
            previous_report_sha256=notes.digest(base.get('coverage'))))
    for name in ['automation_policy','timings','key']:merged.pop(name,None)
    merged['key']=notes.digest(merged)
    notes.validate_saved(merged,content,transcript,education)
    output.mkdir(parents=True,exist_ok=False)
    baseline=output/'baseline';baseline.mkdir()
    run=output/'run';run.mkdir()
    # Baseline artifacts and the rejected draft remain byte-for-byte available.
    for name in ['result.json','academic-notes.json','notes.docx','academic-notes-report.json','notes-coverage-report.json']:
        if (source/name).is_file():shutil.copy2(source/name,baseline/name)
    shutil.copy2(old_draft,baseline/draft_name)
    shutil.copy2(audit_path,baseline/'proposal-audit.json')
    # Copy only caches/inputs. Old completion reports/results must not be
    # mistaken for review of the new prose. Accepted notes files are unchanged.
    for name in ['content-cache.json','academic-cache.json','result.json','verified-content.json','educational-content.json']:
        if (source/name).is_file():shutil.copy2(source/name,run/name)
    for name in ['notes-checkpoints','notes-coverage-checkpoints']:
        if (source/name).is_dir():
            (run/name).mkdir()
            for p in (source/name).iterdir():
                if p.is_file() and not (name=='notes-checkpoints' and p.name==draft_name):shutil.copy2(p,run/name/p.name)
    write_new(run/'notes-checkpoints'/draft_name,dict(payload=payload,sha256=notes.digest(payload),
        revision=dict(id=revision_id,status='needs_review',original_sha256=original['sha256'],verified=False)))
    write_new(output/'notes-revision.json',merged)
    lines=['# DRAFT · NOT VERIFIED · Конспект требует проверки','',
        'Раздел '+str(section)+' включён как предложение. Научная проверка и полное покрытие ещё не подтверждены.','']
    for s in merged['sections']:
        lines.extend(['## '+s['title'],''])
        if s.get('revision_id'):lines.extend(['**Исправленный раздел: needs_review.**',''])
        for text,refs in zip(s['text'],s.get('paragraph_source_ids',[[] for _ in s['text']])):
            lines.extend([text,'Источники: '+', '.join(map(str,refs)) if refs else 'Дополнительный материал; не цитата лекции.',''])
        if s.get('formula'):lines.extend(['Формула: '+s['formula'],''])
        for field,label in [('matrix','Матрица'),('result_matrix','Результат')]:
            if s.get(field):lines.extend([label+':','```',*[' '.join(map(str,row)) for row in s[field]],'```',''])
        if s.get('citations'):lines.extend(['Источники дополнения: '+json.dumps(s['citations'],ensure_ascii=False),''])
    with (output/'notes-revision.md').open('x',encoding='utf8') as stream:stream.write('\n'.join(lines))
    after=inventory(source)
    if before!=after:raise RuntimeError('Source job changed during preparation; revision must not be used')
    manifest=dict(version=1,id=revision_id,status='needs_review',verified=False,source_directory=str(source),
        section=section,primary_source_ids=sorted(primary),paragraph_source_ids=[p.source_ids for p in proposal.paragraphs],
        source_sha256=notes.digest(transcript.model_dump()),content_sha256=notes.digest(content.model_dump()),
        models=models,concepts_key=signature,original_draft=draft_name,proposal_sha256=notes.digest(payload),
        original_files=before,original_files_unchanged=True,revision_files=inventory(output),
        required_checks=['source_binding','scientific_critic','complete_notes_coverage','slide_quality_gates','draft_label_and_render'],
        scope='Offline preparation only. The merged preview is not loaded as manual-notes.json. Run uses only the new draft and ordinary production checks.')
    write_new(output/'revision-manifest.json',manifest)
    return manifest


def verify_prepared_revision(manifest_path,source,run):
    """Fail before inference if the staged version or its original input changed."""
    manifest_path=manifest_path.resolve();root=manifest_path.parent
    value=read(manifest_path)
    if value['status']!='needs_review' or value['verified'] is not False:
        raise ValueError('Revision is not an unapproved draft')
    if source.resolve()!=Path(value['source_directory']) or run.resolve()!=root/'run':
        raise ValueError('Revision input/output directory mismatch')
    if inventory(source)!=value['original_files']:raise ValueError('Original job changed after revision preparation')
    files=inventory(root);files.pop(manifest_path.name,None)
    if files!=value['revision_files']:raise ValueError('Prepared revision files changed or preparation is incomplete')
    result=read(run/'result.json');t=Transcript.model_validate(result['transcript'])
    content=VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
    key,_,context=checkpoint_key(content,t,value['models'],value['section']-1)
    if key+'.draft.json'!=value['original_draft']:raise ValueError('Current notes cache policy differs from this revision')
    record=read(run/'notes-checkpoints'/value['original_draft'])
    if record['sha256']!=value['proposal_sha256'] or notes.digest(record['payload'])!=record['sha256']:
        raise ValueError('Revision payload checksum mismatch')
    notes.validate_section(notes.NotesSection.model_validate(record['payload']),{r['source_id']:r['text'] for r in context},t.language)
    return value


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_dir',type=Path);parser.add_argument('--proposal',type=Path,required=True)
    parser.add_argument('--output-directory',type=Path,required=True);parser.add_argument('--section',type=int,default=6)
    parser.add_argument('--models-dir',type=Path,default=Path(os.environ.get('OLLAMA_MODELS',Path.home()/'.ollama/models')))
    args=parser.parse_args()
    from scripts.check_resume_cache import offline_tags,install_offline
    tags=offline_tags(args.models_dir);install_offline(tags)
    language=read(args.job_dir/'result.json')['transcript']['language']
    names={settings.notes_writer_model(language),settings.verification_model,settings.scientific_critic_model or settings.verification_model}
    models={name:next(t['digest'] for t in tags if t['name']==name) for name in names}
    manifest=prepare(args.job_dir,args.output_directory,args.proposal,models,args.section)
    print('Prepared',manifest['status'],'revision',manifest['id'])
    print('Original files unchanged:',len(manifest['original_files']))

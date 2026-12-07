"""Resume slide generation from validated saved notes in a separate data copy."""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from uuid import UUID

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--source-data',type=Path,required=True)
    parser.add_argument('--output-data',type=Path,required=True)
    parser.add_argument('--reuse-generated',action='store_true',
                        help='Reuse exact saved Ollama responses only when model, prompt, generation settings and validator match')
    args=parser.parse_args()
    source=args.source_data.resolve();output=args.output_data.resolve()
    quality_root=(ROOT/'data/quality').resolve()
    if (source==output or output.exists() or not source.is_relative_to(quality_root)
            or not output.is_relative_to(quality_root) or output.is_relative_to(source)):
        raise SystemExit('Use a new output directory under data/quality, separate from the source')
    if not (source/'jobs.sqlite3').is_file():raise SystemExit('Saved job database is missing')
    shutil.copytree(source,output)
    os.environ['DATA_DIR']=str(output)

    from app import storage
    from app.models.content import EducationalContent
    from app.models.schemas import Transcript
    from app.services import academic_cache,academic_notes,jobs,pipeline_cache
    from app.services.performance import inference_profile

    job_id=str(args.job_id);directory=storage.folder(job_id)
    def read(name):return json.loads((directory/name).read_text(encoding='utf-8'))
    def digest(name):return hashlib.sha256((directory/name).read_bytes()).hexdigest()
    with storage.single_instance():
        job=storage.get(job_id);result=jobs.read_result(job_id)
        if (not job or not result or job['status'] in storage.ACTIVE or
                not result.get('cleaning_complete') or not result.get('visual_evidence')):
            raise SystemExit('A completed saved transcript and inactive job are required')
        notes=read('academic-notes.json');coverage=read('notes-coverage-report.json')
        if (notes!=result.get('notes') or notes.get('coverage')!=coverage or
                notes.get('notes_quality')!='needs_review' or coverage.get('technical_failures')):
            raise SystemExit('Saved notes or coverage failed the resume preflight')
        transcript=Transcript.model_validate(result['transcript'])
        education=EducationalContent.model_validate(result['educational_content'])
        signature=pipeline_cache.key(transcript)
        content=pipeline_cache.read(directory,signature,transcript)
        writing_signature=academic_cache.key(signature)
        written=academic_cache.read(directory,writing_signature,transcript)
        if content is None or written is None:
            raise SystemExit('Current concepts or academic cache key/validation failed; no inference started')
        academic_notes.validate_saved(notes,content,transcript,education)
        before={name:digest(name) for name in (
            'original-transcript.json','asr-output.json','academic-notes.json',
            'notes-coverage-report.json','notes-completion-state.json','content-cache.json','academic-cache.json')}
        started=time.perf_counter()
        jobs.process(job_id,regenerate=True,reuse_generated=args.reuse_generated,reuse_saved_notes=True)
        final=storage.get(job_id)
        after={name:digest(name) for name in before}
        report=dict(job_id=job_id,status=final['status'],error=final.get('error'),
            seconds=round(time.perf_counter()-started,3),cache_hits=final.get('cache_hits'),
            saved_inputs_unchanged=before==after,reuse_generated=args.reuse_generated,
            hashes_before=before,hashes_after=after,
            inference=inference_profile(directory,final['started_at']),
            draft_presentation=(jobs.read_result(job_id) or {}).get('draft_presentation'))
        storage.write_json(output.parent/'resume-report.json',report)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        draft=report['draft_presentation']
        return 0 if (before==after and final['status']=='needs_review' and
                     draft and draft.get('status')=='draft_needs_review') else 1


if __name__=='__main__':raise SystemExit(main())

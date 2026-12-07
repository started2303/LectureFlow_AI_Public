"""Rebuild only detailed notes from saved sources, never ASR or slides."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
import time
from uuid import UUID

os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import storage
from app.config import settings
from app.models.schemas import Transcript
from app.models.content import VerifiedLecture, EducationalContent
from app.services import academic_notes, llm, study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id', type=UUID)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--complete-only', action='store_true', help='Audit and fill saved notes without rewriting accepted prose')
    parser.add_argument('--review-model', help='Use an already installed local reviewer for this notes run only')
    parser.add_argument('--writer-model', help='Use an already installed local writer for this notes run only')
    parser.add_argument('--think', action='store_true', help='Enable reasoning for this notes run only')
    parser.add_argument('--output-directory',type=Path,help='Run the production notes builder in an isolated folder; leave the saved job untouched')
    parser.add_argument('--revision-manifest',type=Path,help='Validate an isolated prepared revision before starting any inference')
    parser.add_argument('--reuse-generation',action='store_true',help='Diagnostic resume: revalidate identical actual local model responses in this output directory')
    args = parser.parse_args()
    if args.review_model:
        settings.verification_model=args.review_model
        settings.scientific_critic_model=args.review_model
    if args.writer_model:settings.academic_writer_model=args.writer_model
    if args.think:settings.ollama_think=True
    logging.basicConfig(level=logging.INFO)
    source_directory = storage.folder(str(args.job_id))
    directory=args.output_directory.resolve() if args.output_directory else source_directory
    if args.revision_manifest:
        if not args.output_directory:raise SystemExit('A prepared revision requires a separate output directory')
    if args.output_directory:
        if directory==source_directory.resolve():raise SystemExit('Comparison output must be separate from the saved job')
        if args.complete_only:raise SystemExit('Comparison must exercise the complete production notes builder')
        if (directory/'manual-notes.json').exists():raise SystemExit('Comparison directory contains editorial notes')
        directory.mkdir(parents=True,exist_ok=True)
    with storage.single_instance():
        if storage.get(str(args.job_id))['status'] in storage.ACTIVE:
            raise SystemExit('Project is active; notes were not started')
        if args.revision_manifest:
            from scripts.prepare_notes_revision import verify_prepared_revision
            verify_prepared_revision(args.revision_manifest,source_directory,directory)
        result = json.loads((source_directory/'result.json').read_text(encoding='utf8'))
        transcript = Transcript.model_validate(result['transcript'])
        content = VerifiedLecture.model_validate(result.get('notes_source_content') or
            json.loads((source_directory/'verified-content.json').read_text(encoding='utf8')))
        education = EducationalContent.model_validate(result.get('notes_education') or
            json.loads((source_directory/'educational-content.json').read_text(encoding='utf8')))
        protected = ['original-transcript.json', 'manual-transcript.json', 'asr-output.json', 'presentation.pptx']
        def hashes():
            return {n: hashlib.sha256((source_directory/n).read_bytes()).hexdigest()
                    for n in protected+(['notes.docx','manual-notes.json','result.json'] if args.output_directory else []) if (source_directory/n).exists()}
        before = hashes()
        started = time.perf_counter()
        token = llm.AUDIT_DIRECTORY.set(directory)
        reuse_token=llm.REUSE_GENERATED.set(args.reuse_generation)
        try:
            with llm.model_session():
                if args.complete_only:
                    from app.services.notes_coverage import complete
                    candidates=[directory/n for n in ['manual-notes.json','notes-completion-draft.json','academic-notes.json']]
                    notes = json.loads(next(p for p in candidates if p.exists()).read_text(encoding='utf8'))
                    revisions=academic_notes.normalize_titles(notes,content,transcript)
                    if revisions:
                        notes['title_revisions']=notes.get('title_revisions',[])+revisions
                        notes.pop('key',None);notes['key']=academic_notes.digest(notes)
                    academic_notes.validate_saved(notes,content,transcript,education)
                    if notes.get('review_method')!='editorial_source_review':
                        notes = complete(notes,content,transcript,education,directory)
                else:
                    notes = academic_notes.build(content, transcript, education,
                        (result.get('deck') or {}).get('lecture_title') or (result.get('notes') or {}).get('title') or 'Lecture', directory,
                        lambda i, total: print(f'Notes passage {i+1}/{total}', flush=True))
        finally:
            llm.AUDIT_DIRECTORY.reset(token)
            llm.REUSE_GENERATED.reset(reuse_token)
        after = hashes()
        if before != after:
            raise RuntimeError('Protected inputs changed')
        # Publish notes independently, preserving the existing presentation.
        result.update(notes=notes, notes_stale=False, notes_source_content=content.model_dump(),
                      notes_education=education.model_dump())
        result.pop('notes_error', None)
        storage.write_json(directory/'result.json', result)
        storage.write_json(directory/'verified-notes.json', notes)
        # A notes-only recovery may precede the first successful deck. Study
        # exercises require slides and must not turn saved notes into a failure.
        if result.get('deck'):study.bundle(directory, result)
        # Structure the display copy only after the ordinary notes checks.
        # This runner's output folder is separate from the saved source job.
        if notes.get('origin')=='deep_academic_notes':
            from app.services.notes_structure import export_docx
            export_docx(notes,directory/'notes.docx')
        elif args.complete_only:
            study.write_docx(notes,directory/'notes.docx')
        value = dict(status=notes['notes_quality'], seconds=round(time.perf_counter()-started, 3),
            review_method=notes.get('review_method','local_model_review'),
            timings=notes.get('timings',{}),docx=str(directory/'notes.docx'),
            coverage=notes.get('coverage',{}),
            sections=len(notes['sections']), lecture_sections=sum(s['origin']=='lecture' for s in notes['sections']),
            words=sum(len(t.split()) for s in notes['sections'] for t in s['text']),
            characters=sum(len(t) for s in notes['sections'] for t in s['text']),
            protected_before=before, protected_after=after, protected_unchanged=before==after)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        storage.write_json(args.report, value)
        print(json.dumps(value, ensure_ascii=True, indent=2))
        return 0 if value['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())

"""Profile real coverage checks of saved notes without rewriting them or running ASR.

Use a separate output directory. Two sequential passes measure actual validated
checkpoint reuse, including any failures that require a fresh comparison.
"""
import argparse
from collections import Counter
import hashlib
import json
import logging
from pathlib import Path
import sys
import time
from uuid import UUID

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.content import EducationalContent,VerifiedLecture
from app.models.schemas import Transcript
from app.services import academic_notes,llm,notes_coverage
from app.services.performance import inference_profile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--notes-directory',type=Path,required=True)
    parser.add_argument('--output-directory',type=Path,required=True)
    parser.add_argument('--repeat',type=int,choices=[1,2],default=2)
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    source=storage.folder(str(args.job_id)).resolve()
    notes_path=(args.notes_directory/'academic-notes.json').resolve()
    output=args.output_directory.resolve()
    if output.is_relative_to(source) or output==notes_path.parent:
        raise SystemExit('Audit output must be separate from the saved job and notes directory')
    output.mkdir(parents=True,exist_ok=True)
    protected=[p for name in ['original-transcript.json','manual-transcript.json','asr-output.json',
        'presentation.pptx','notes.docx','manual-notes.json','result.json'] if (p:=source/name).is_file()]
    protected.append(notes_path)
    def hashes():return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    with storage.single_instance():
        before=hashes()
        result=json.loads((source/'result.json').read_text(encoding='utf8'))
        transcript=Transcript.model_validate(result['transcript'])
        content=VerifiedLecture.model_validate(result.get('notes_source_content') or
            json.loads((source/'verified-content.json').read_text(encoding='utf8')))
        education=EducationalContent.model_validate(result.get('notes_education') or
            json.loads((source/'educational-content.json').read_text(encoding='utf8')))
        notes=json.loads(notes_path.read_text(encoding='utf8'))
        report=dict(category='saved_notes_coverage_without_generation_or_asr',notes=str(notes_path),
            editorial=notes.get('review_method')=='editorial_source_review',passes=[],protected_before=before)
        try:academic_notes.validate_saved(notes,content,transcript,education)
        except ValueError as exc:
            from app.services.content import evidence_guard
            failures=[]
            for paragraph in notes_coverage._paragraphs(notes):
                try:evidence_guard(paragraph['text'],' '.join(transcript.segments[i].text for i in paragraph['source_ids']))
                except ValueError as error:failures.append(dict(source_ids=paragraph['source_ids'],reason=str(error)))
            report.update(status='needs_review',failure_kind='saved_notes_validation',reason=str(exc),
                invalid_paragraphs=failures,protected_after=hashes(),protected_unchanged=before==hashes())
            storage.write_json(output/'report.json',report)
            print(json.dumps(report,ensure_ascii=True,indent=2))
            return 1
        batches=academic_notes.source_sections(content,transcript)
        log_path=output/'notes-coverage-requests.jsonl'
        for index in range(args.repeat):
            offset=len(log_path.read_text(encoding='utf8').splitlines()) if log_path.exists() else 0
            started_at=time.time();started=time.perf_counter()
            token=llm.AUDIT_DIRECTORY.set(output)
            try:
                with llm.model_session():
                    coverage=notes_coverage.audit(notes,transcript,batches,output)
            finally:llm.AUDIT_DIRECTORY.reset(token)
            activity=[json.loads(line) for line in log_path.read_text(encoding='utf8').splitlines()[offset:]] if log_path.exists() else []
            storage.write_json(output/f'coverage-pass-{index+1}.json',coverage)
            report['passes'].append(dict(pass_number=index+1,seconds=round(time.perf_counter()-started,3),
                status=coverage['status'],max_covered=max((len(r['covered']) for r in coverage['passages']),default=0),
                missing=len(coverage['missing']),invalid=len(coverage['invalid']),unresolved=len(coverage['unresolved']),
                review_reasons=Counter(r['kind'] for r in coverage['review_reasons']),
                checkpoint_outcomes=Counter(r['outcome'] for r in activity),request_activity=activity,
                inference=inference_profile(output,started_at)))
            report.update(protected_after=hashes(),protected_unchanged=before==hashes())
            storage.write_json(output/'report.json',report)
        print(json.dumps({k:v for k,v in report.items() if not k.startswith('protected_')},ensure_ascii=True,indent=2))
        return 0 if report['protected_unchanged'] and all(p['status']=='passed' for p in report['passes']) else 1


if __name__=='__main__':raise SystemExit(main())

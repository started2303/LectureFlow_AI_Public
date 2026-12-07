"""Recheck only source analysis from an immutable saved transcript; no ASR/slides."""
import argparse
import os
import hashlib
import json
import logging
from pathlib import Path
import sys
import time
from uuid import UUID

os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.schemas import Transcript
from app.models.content import QualityError
from app.services import atomic_content,llm
from app.services.lecture_coverage import analyze
from app.services.performance import inference_profile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--output-directory',type=Path,required=True)
    parser.add_argument('--reuse-generated',action='store_true')
    args=parser.parse_args();logging.basicConfig(level=logging.INFO)
    source=storage.folder(str(args.job_id)).resolve();output=args.output_directory.resolve()
    if output.is_relative_to(source):raise SystemExit('Use output outside the saved job')
    output.mkdir(parents=True,exist_ok=True)
    protected=[p for p in source.iterdir() if p.is_file() and p.name in {
        'original-transcript.json','manual-transcript.json','asr-output.json','result.json','notes.docx','presentation.pptx'}]
    def hashes():return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    with storage.single_instance():
        before=hashes();result=json.loads((source/'result.json').read_text(encoding='utf8'))
        transcript=Transcript.model_validate(result['transcript']);events=[]
        def audit(event):
            events.append(event);storage.write_json(output/'concept-audit.json',events)
        token=llm.AUDIT_DIRECTORY.set(output);reuse=llm.REUSE_GENERATED.set(args.reuse_generated)
        started_at=time.time();started=time.perf_counter()
        report=dict(category='source_analysis_without_asr',status='needs_review',protected_before=before)
        try:
            with llm.model_session():
                content=atomic_content.extract_content(transcript,audit=audit)
            storage.write_json(output/'verified-content.json',content.model_dump())
            coverage=analyze(content,transcript)
            report.update(coverage=coverage,claims=len(content.claims),status='needs_review' if coverage['missing_units'] else 'source_checked')
        except (QualityError,ValueError,llm.LocalInferenceError) as exc:report['error']=str(exc)
        finally:
            llm.REUSE_GENERATED.reset(reuse);llm.AUDIT_DIRECTORY.reset(token)
            report.update(seconds=round(time.perf_counter()-started,3),protected_after=hashes(),
                protected_unchanged=before==hashes(),inference=inference_profile(output,started_at))
            storage.write_json(output/'report.json',report)
        print(json.dumps(report,ensure_ascii=True,indent=2))
        return 0 if report['status']=='source_checked' and report['protected_unchanged'] else 1


if __name__=='__main__':raise SystemExit(main())

"""Exercise real saved-note download and checkpoint resume without ASR or server startup."""
import argparse
import asyncio
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
from uuid import UUID
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app import storage
from app.main import app
from app.models.schemas import Transcript
from app.models.content import VerifiedLecture,EducationalContent
from app.services import academic_notes


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args();job_id=str(args.job_id);directory=storage.folder(job_id)
    with storage.single_instance():
        if storage.get(job_id)['status'] in storage.ACTIVE:raise SystemExit('Project is active')
        result=json.loads((directory/'result.json').read_text(encoding='utf8'))
        notes=academic_notes.build(VerifiedLecture.model_validate(result['notes_source_content']),
            Transcript.model_validate(result['transcript']),EducationalContent.model_validate(result['notes_education']),
            result['deck']['lecture_title'],directory)
        if notes!=result['notes']:raise RuntimeError('Reviewed checkpoint changed')
        protected=['original-transcript.json','manual-transcript.json','asr-output.json','presentation.pptx']
        hashes=lambda:{n:hashlib.sha256((directory/n).read_bytes()).hexdigest() for n in protected}
        before=hashes()
        with ZipFile(directory/'notes.docx') as package:
            expected={n:package.read(n) for n in ['word/document.xml','word/styles.xml']}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8000',trust_env=False) as client:
            response=await client.get(f'/api/jobs/{job_id}/notes.docx');response.raise_for_status()
        with ZipFile(BytesIO(response.content)) as package:
            if any(package.read(n)!=v for n,v in expected.items()):raise RuntimeError('Download changed notes or styling')
        after=hashes()
        if before!=after:raise RuntimeError('Protected inputs changed')
        report=dict(status='passed',http_status=response.status_code,bytes=len(response.content),docx_xml_unchanged=True,
            reviewed_checkpoint_resume=True,protected_unchanged=True,protected_before=before,protected_after=after,
            scope='Actual saved-job ASGI HTTP endpoint and reviewed-checkpoint resume; no server startup, ASR or inference.')
        storage.write_json(args.report,report);print(json.dumps(report))


if __name__=='__main__':asyncio.run(main())

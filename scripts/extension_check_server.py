"""TEST ONLY: real HTTP/media validation; inference submission is deliberately held."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop('SSLKEYLOGFILE', None)
FIXTURES = ROOT / '.runtime/extension-integration'
test_data = Path(os.environ.get('LECTUREFLOW_EXTENSION_TEST_DATA', str(FIXTURES))).resolve()
if test_data != FIXTURES.resolve() and test_data.parent != (ROOT / '.runtime/extension-v2').resolve():
    raise RuntimeError('The extension test server requires an isolated test directory.')
os.environ['DATA_DIR'] = str(test_data)
os.environ['MIN_DURATION_SECONDS'] = '1'
os.environ['OLLAMA_AUTOSTART'] = 'false'

from app.main import app
from app import storage
from app.services import jobs, video

evidence = []


def hold_submission(job_id, *args, **kwargs):
    job = storage.get(job_id)
    if job.get('media_kind')=='captions':
        evidence.append(dict(job_id=job_id,media_kind='captions',duration=job['duration'],asr=False))
        storage.update(job_id,status='interrupted',stage='test_submission_held',error_code='test_no_inference')
        return
    source = storage.folder(job_id)/job['video_file']
    if job.get('media_kind') == 'tab_audio':
        normalized = video.finalize_tab_audio(source)
        duration = video.probe(normalized, allow_audio_only=True)
    else:
        duration = video.probe(source)
    evidence.append(dict(job_id=job_id, bytes=source.stat().st_size,
                         duration=duration, media_kind=job.get('media_kind')))
    storage.update(job_id, status='interrupted', stage='test_submission_held',
                   error_code='test_no_inference', duration=duration)


# This is only the test process, never an option in the production application.
jobs.submit = hold_submission


@app.get('/api/extension/test-evidence')
def test_evidence():
    return dict(inference=False, submissions=evidence)


@app.get('/test-lesson')
def local_lesson():
    from fastapi.responses import HTMLResponse
    return HTMLResponse('<!doctype html><title>Owned educational test</title><h1>Owned educational test</h1><video controls src="/test.webm"></video><a download href="/test.webm">Download video</a>')


@app.get('/test.webm')
def local_media():
    from fastapi.responses import FileResponse
    return FileResponse(FIXTURES/'owned-video.webm.final.webm',media_type='video/webm')


if __name__ == '__main__':
    import uvicorn
    storage.initialize()
    uvicorn.run(app, host='127.0.0.1', port=8000, lifespan='off')

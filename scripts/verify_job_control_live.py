"""Real HTTP/worker cancellation checks. Never cancels pre-existing user jobs."""
import argparse
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
import psutil
from app.config import ROOT,settings
from app import storage


def wait(client,job_id,predicate,timeout=120):
    deadline=time.perf_counter()+timeout
    while time.perf_counter()<deadline:
        row=client.get('/api/jobs/'+job_id).raise_for_status().json()
        if predicate(row):return row
        if row['status'] in {'failed','needs_review','draft','completed','cancelled','interrupted'}:
            raise RuntimeError('Unexpected state: '+json.dumps(row,ensure_ascii=True))
        time.sleep(.2)
    raise TimeoutError('Expected job state was not reached')


def upload(client,label):
    with (ROOT/'test_videos/russian_lecture.mp4').open('rb') as handle:
        response=client.post('/api/jobs',files={'file':(label,handle,'video/mp4')},
            data=dict(speech_language='ru',presentation_language='ru',template='auto'))
    return response.raise_for_status().json()['job_id']


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--asr',action='store_true');parser.add_argument('--llm',action='store_true')
    args=parser.parse_args();report=dict(scope='Real local cancellation, not ASR accuracy or presentation acceptance',checks=[])
    output=ROOT/'data/quality/v14';output.mkdir(parents=True,exist_ok=True)
    owned=[]
    with httpx.Client(base_url=f'http://127.0.0.1:{settings.port}',trust_env=False,timeout=120) as client:
        ready=client.get('/api/desktop/ready').raise_for_status().json();server_pid=ready['pid']
        if ready['active_jobs']:raise RuntimeError('Wait for existing user tasks; this test must start with an idle worker')
        try:
            if args.asr:
                first=upload(client,'QA-cancel-real-russian.mp4');owned.append(first)
                queued=upload(client,'QA-cancel-queued-russian.mp4');owned.append(queued)
                row=client.get('/api/jobs/'+queued).json()
                assert row['status']=='queued'
                assert client.post('/api/jobs/'+queued+'/cancel').raise_for_status().json()['status']=='cancelled'
                assert client.post('/api/jobs/'+queued+'/cancel').raise_for_status().json()['status']=='cancelled'
                report['checks'].append(dict(check='queued_cancel_and_repeat',passed=True,job_id=queued))
                recognizing=wait(client,first,lambda j:j.get('recognition',{}).get('state')=='recognizing' and j.get('recognition',{}).get('recognized_seconds',0)>0)
                diagnostics=client.get('/api/diagnostics/worker').json()
                controller=next(c for c in diagnostics['active'] if c['job_id']==first)
                pid=controller['owned_subprocess_pid'];process=psutil.Process(pid)
                pids=[p.pid for p in process.children(recursive=True)]+[pid]
                started=time.perf_counter();response=client.post('/api/jobs/'+first+'/cancel').raise_for_status().json()
                final=wait(client,first,lambda j:j['status']=='cancelled',timeout=25)
                assert not any(psutil.pid_exists(p) for p in pids)
                assert (storage.folder(first)/'audio.wav').is_file()
                assert client.get('/api/desktop/ready').json()['pid']==server_pid
                report['checks'].append(dict(check='real_gpu_asr_cancel',passed=True,job_id=first,
                    recognized_seconds=recognizing['recognition']['recognized_seconds'],device=recognizing['recognition']['device'],
                    cancellation_seconds=round(time.perf_counter()-started,3),initial_response=response['status'],
                    owned_processes_stopped=pids,audio_retained=True,backend_pid=server_pid))
                following=upload(client,'QA-after-cancel-russian.mp4');owned.append(following)
                wait(client,following,lambda j:j['status']=='running')
                client.post('/api/jobs/'+following+'/cancel').raise_for_status()
                wait(client,following,lambda j:j['status']=='cancelled',timeout=25)
                report['checks'].append(dict(check='new_job_after_cancel',passed=True,job_id=following))
            if args.llm:
                with httpx.Client(trust_env=False,timeout=3) as ollama:
                    tags=ollama.get(settings.ollama_url+'/api/tags').raise_for_status().json()
                assert any(m['name']==settings.ollama_model for m in tags['models'])
                from uuid import uuid4
                source=storage.folder('6efb4f14-1e4a-467c-bd34-076fa0700ce8')
                original=json.loads((source/'result.json').read_text(encoding='utf-8'))
                assert original['cleaning_complete']
                job=str(uuid4());owned.append(job);folder=storage.folder(job);folder.mkdir()
                value=dict(raw_transcript=original['raw_transcript'],transcript=original['transcript'],
                    deck=None,facts=[],edited=False,cleaning_complete=True,slides_stale=True)
                storage.write_json(folder/'result.json',value)
                storage.write_json(folder/'original-transcript.json',value['raw_transcript'])
                storage.save(dict(id=job,status='failed',stage='failed',created=time.time(),name='QA-cancel-real-Qwen',
                    video_file='input.mp4',speech_language='kk',presentation_language='kk',template='auto',mode='academic'))
                before=(folder/'original-transcript.json').read_bytes()
                client.post('/api/jobs/'+job+'/retry').raise_for_status()
                deadline=time.perf_counter()+90
                while time.perf_counter()<deadline:
                    diagnostics=client.get('/api/diagnostics/worker').json()
                    controller=next((c for c in diagnostics['active'] if c['job_id']==job),{})
                    if controller.get('operation')=='ollama_request' and controller['operation_seconds']>3:break
                    time.sleep(.2)
                else:raise TimeoutError('Real Ollama request did not start')
                started=time.perf_counter();client.post('/api/jobs/'+job+'/cancel').raise_for_status()
                wait(client,job,lambda j:j['status']=='cancelled',timeout=40)
                assert (folder/'original-transcript.json').read_bytes()==before
                assert client.get('/api/desktop/ready').json()['pid']==server_pid
                report['checks'].append(dict(check='real_ollama_request_cancel',passed=True,job_id=job,
                    cancellation_seconds=round(time.perf_counter()-started,3),raw_preserved=True,backend_pid=server_pid))
        finally:
            # Cleanup targets are restricted to IDs created by this script.
            for job_id in owned:
                row=client.get('/api/jobs/'+job_id).json()
                if row.get('status') in {'queued','running','cancelling'}:client.post('/api/jobs/'+job_id+'/cancel')
            storage.write_json(output/('live-control-'+('asr' if args.asr else 'llm')+'.json'),report)
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()

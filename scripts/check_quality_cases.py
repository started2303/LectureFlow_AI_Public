"""Controlled real-video cases; transformed speech is labelled, never fake ASR."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
import httpx
import json
import subprocess
import time


def ffmpeg(args):
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error',*args],check=True,timeout=300)


if __name__=='__main__':
    directory=Path('data/quality/refactor-cases');directory.mkdir(parents=True,exist_ok=True)
    fast=directory/'fast-kazakh-5m.mp4'
    if not fast.is_file():
        ffmpeg(['-t','420','-i','test_videos/kazakh_lecture.mp4','-filter_complex',
            '[0:v]setpts=PTS/1.35,scale=640:360,fps=10[v];[0:a]atempo=1.35[a]',
            '-map','[v]','-map','[a]','-c:v','libx264','-preset','ultrafast','-crf','28','-c:a','aac',str(fast)])
    mixed=directory/'mixed-kk-ru-5m.mp4'
    if not mixed.is_file():
        ffmpeg(['-t','150','-i','test_videos/kazakh_lecture.mp4','-t','150','-i','test_videos/russian_lecture.mp4',
            '-filter_complex','[0:v]scale=640:360,fps=10,setsar=1[v0];[1:v]scale=640:360,fps=10,setsar=1[v1];[0:a]aformat=sample_rates=16000:channel_layouts=mono[a0];[1:a]aformat=sample_rates=16000:channel_layouts=mono[a1];[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]',
            '-map','[v]','-map','[a]','-c:v','libx264','-preset','ultrafast','-crf','28','-c:a','aac',str(mixed)])
    unclear=directory/'unclear-kazakh-45s.mp4'
    if not unclear.is_file():
        ffmpeg(['-t','45','-i','test_videos/kazakh_lecture.mp4','-f','lavfi','-i','anoisesrc=color=white:amplitude=0.08:sample_rate=16000:seed=42',
            '-filter_complex','[0:a]volume=0.15[voice];[voice][1:a]amix=inputs=2:duration=first[a]',
            '-map','0:v','-map','[a]','-c:v','copy','-c:a','aac','-t','45',str(unclear)])
    report={};pending=set()
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=15,trust_env=False) as client:
        for name,path,provenance in [('fast',fast,'First 420 seconds of real user lecture, 1.35x tempo with pitch preserved'),
                ('mixed',mixed,'Real 150-second Kazakh and 150-second Russian excerpts concatenated'),
                ('unclear',unclear,'Real 45-second Kazakh excerpt with controlled additional white noise')]:
            with path.open('rb') as stream:r=client.post('/api/jobs',files={'file':(path.name,stream,'video/mp4')})
            r.raise_for_status();report[name]=dict(job_id=r.json()['job_id'],provenance=provenance);pending.add(name)
            print(name,report[name]['job_id'],flush=True)
        deadline=time.monotonic()+14400
        while pending and time.monotonic()<deadline:
            for name in list(pending):
                entry=report[name]
                try:r=client.get('/api/jobs/'+entry['job_id']);r.raise_for_status()
                except httpx.HTTPError:continue
                job=r.json()
                if job['status'] in {'queued','running'}:continue
                entry.update(status=job['status'],stage=job['stage'],error=job.get('error'),device=job.get('device'))
                response=client.get('/api/jobs/'+entry['job_id']+'/result')
                if response.status_code==200:
                    result=response.json();entry.update(segments=len(result['transcript']['segments']),
                        reanalysis_intervals=len(result.get('audio_review_indices',[])),needs_review=sum(s['needs_review'] for s in result['transcript']['segments']),
                        render=result.get('render_report',{}).get('status'),language=result['transcript']['language'])
                    raw=result['raw_transcript'];entry['detected_source_language']=raw['language']
                entry['pptx_http_status']=client.get('/api/jobs/'+entry['job_id']+'/download/pptx').status_code
                entry['end_to_end_passed']=job['status']=='completed' and entry['pptx_http_status']==200
                pending.remove(name)
                Path('data/quality/refactor-cases/report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                print(name,json.dumps(entry,ensure_ascii=True),flush=True)
            if pending:time.sleep(3)
        if pending:raise TimeoutError('Quality cases still running; they were not cancelled')

"""Explicit small public reference download. Never called by application runtime."""
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
import httpx


def main():
    root=Path(__file__).resolve().parents[1];output=root/'data/quality/v151/asr-references';output.mkdir(parents=True,exist_ok=True)
    rows=[]
    with httpx.Client(timeout=40,trust_env=False,follow_redirects=True) as client:
        for language,dataset,config,split in [('en','hf-internal-testing/librispeech_asr_dummy','clean','validation'),
                                               ('ru','bond005/sberdevices_golos_10h_crowd','default','test')]:
            response=client.get('https://datasets-server.huggingface.co/rows',params=dict(dataset=dataset,config=config,split=split,offset=0,length=3)).raise_for_status().json()
            for item in response['rows']:
                record=item['row'];reference=next((record[k] for k in ('text','transcription','sentence') if isinstance(record.get(k),str)),None)
                audio=next((v for v in record.values() if isinstance(v,list) and v and isinstance(v[0],dict) and 'src' in v[0]),None)
                if not reference or not audio:raise ValueError('Dataset row lacks human reference text or public audio')
                index=item['row_idx'];source=output/f'{language}-{index}.flac';wav=output/f'{language}-{index}.wav'
                if not source.is_file():
                    data=client.get(audio[0]['src']).raise_for_status().content
                    if len(data)>12*1024**2:raise ValueError('Reference audio exceeds setup download budget')
                    source.write_bytes(data)
                subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-i',str(source),'-ac','1','-ar','16000','-c:a','pcm_s16le',str(wav)],check=True)
                rows.append(dict(language=language,audio=str(wav),reference=reference,dataset=dataset,config=config,split=split,row_index=index,
                    source_url='https://huggingface.co/datasets/'+dataset,sha256=hashlib.sha256(wav.read_bytes()).hexdigest()))
    with (root/'tests/fixtures/meta_kazakh.tsv').open(encoding='utf-8',newline='') as handle:
        reference=next(csv.DictReader(handle,delimiter='\t'))['audio_text']
    wav=output/'kk-0.wav'
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-i',str(root/'tests/fixtures/kazakh-source.mp3'),'-ac','1','-ar','16000','-c:a','pcm_s16le',str(wav)],check=True)
    rows.append(dict(language='kk',audio=str(wav),reference=reference,dataset='Speech-data/Kazakh-Speech-Dataset',
                     source_url='https://huggingface.co/datasets/Speech-data/Kazakh-Speech-Dataset',sha256=hashlib.sha256(wav.read_bytes()).hexdigest()))
    (output/'manifest.json').write_text(json.dumps(dict(samples=rows,scope='Small human-labelled references, not scientific lectures or general ASR acceptance'),ensure_ascii=False,indent=2),encoding='utf-8')
    print('Prepared',len(rows),'real audio references.',flush=True)


if __name__=='__main__':main()

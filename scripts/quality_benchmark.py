"""Real local model comparisons. Reference metrics only for the supplied TSV."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app import storage
from app.services import transcription,llm
from app.services.cleaning import clean_transcript
from app.models.schemas import Transcript
import argparse
import csv
import json
import re
import subprocess
import time


def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]


def metrics(reference,text):
    normalize=lambda t:' '.join(re.findall(r'\w+',t.casefold()))
    a,b=normalize(reference),normalize(text)
    return dict(wer=distance(a.split(),b.split())/max(1,len(a.split())),cer=distance(a,b)/max(1,len(a)),
                reference_words=len(a.split()))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--text-models',nargs='*',default=[])
    parser.add_argument('--asr',action='store_true');args=parser.parse_args()
    directory=Path('data/quality/refactor-model-comparison').resolve();directory.mkdir(parents=True,exist_ok=True)
    settings.data_dir=directory
    with Path('tests/fixtures/meta_kazakh.tsv').open(encoding='utf-8',newline='') as stream:reference=next(csv.DictReader(stream,delimiter='\t'))['audio_text']
    audio=directory/'reference.wav'
    if not audio.is_file():
        subprocess.run([settings.ffmpeg,'-nostdin','-y','-v','error','-i','tests/fixtures/kazakh-source.mp3','-ac','1','-ar','16000',str(audio)],check=True,timeout=60)
    report_path=directory/'report.json';report=json.loads(report_path.read_text(encoding='utf-8')) if report_path.is_file() else {}
    if args.asr:
        report['asr']=[]
        for model in ['kazakh-turbo','large-v3']:
            started=time.perf_counter()
            value=transcription.transcribe(audio,'kk',model_name=model,decoding={'ASR_BEAM_SIZE':8,'ASR_OVERLAP_WINDOWS':'false'},output_name=model+'.json')
            row=dict(model=model,device=value.device,seconds=round(time.perf_counter()-started,3),
                     **metrics(reference,' '.join(s.text for s in value.segments)))
            report['asr'].append(row);print(json.dumps(row),flush=True)
            storage.write_json(report_path,report)
    if args.text_models:
        source=directory/'kazakh-turbo.json'
        if not source.is_file():raise ValueError('Run --asr first')
        raw=Transcript.model_validate_json(source.read_text(encoding='utf-8'));report['text']=[]
        for model in args.text_models:
            work=directory/re.sub(r'[^\w.-]','_',model);work.mkdir(exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(work);started=time.perf_counter()
            try:
                with llm.model_session():
                    corrected,audit=clean_transcript(raw,model=model,target_language='kk')
                row=dict(model=model,passed=True,seconds=round(time.perf_counter()-started,3),
                         needs_review=sum(s.needs_review for s in corrected.segments),
                         **metrics(reference,' '.join(s.text for s in corrected.segments)))
                storage.write_json(work/'corrected.json',corrected.model_dump());storage.write_json(work/'audit.json',audit)
            except Exception as exc:
                row=dict(model=model,passed=False,seconds=round(time.perf_counter()-started,3),error_type=type(exc).__name__)
            finally:llm.AUDIT_DIRECTORY.reset(token)
            report['text'].append(row);print(json.dumps(row),flush=True);storage.write_json(report_path,report)
    print('These metrics cover one public recording, not general lecture accuracy.',flush=True)


if __name__=='__main__':main()

"""Finite local model/decoder comparison against independent saved reference text."""
import argparse
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.config import ROOT,settings
from app.services import transcription
from quality_benchmark import metrics


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--models',nargs='+',default=['small','medium','large-v3','kazakh-turbo'])
    parser.add_argument('--batches',nargs='+',type=int,default=[1]);args=parser.parse_args()
    output=ROOT/'data/quality/v151/asr-models';output.mkdir(parents=True,exist_ok=True)
    samples=json.loads((ROOT/'data/quality/v151/asr-references/manifest.json').read_text(encoding='utf-8'))['samples']
    rows=[]
    with storage.single_instance():
        for model in args.models:
            if not (settings.model_dir/model/'model.bin').is_file():continue
            for batch in args.batches:
                for index,sample in enumerate(samples):
                    audio=Path(sample['audio']);started=time.perf_counter()
                    try:
                        transcript=transcription.transcribe(audio,sample['language'],model_name=model,diagnostics=False,
                            decoding={'ASR_BATCH_SIZE':batch,'ASR_OVERLAP_WINDOWS':'false'},output_name=f'{model}-batch{batch}-{index}.json',timeout_seconds=180)
                        text=' '.join(s.text for s in transcript.segments)
                        row=dict(model=model,batch_size=batch,language=sample['language'],sample_index=index,device=transcript.device,
                            seconds=round(time.perf_counter()-started,3),text=text,reference=sample['reference'],
                            asr_profile=transcript.recognition_settings.get('asr_profile'),**metrics(sample['reference'],text))
                    except ValueError as exc:row=dict(model=model,batch_size=batch,language=sample['language'],sample_index=index,error=str(exc),seconds=round(time.perf_counter()-started,3))
                    rows.append(row)
                    storage.write_json(output/'report.json',dict(runs=rows,runtime_model_selection_changed=False,
                        scope='Cold isolated subprocess per sample; small reference set, not a lecture accuracy guarantee'))
                    print(json.dumps({k:v for k,v in row.items() if k not in {'text','reference','asr_profile'}},ensure_ascii=True),flush=True)


if __name__=='__main__':main()

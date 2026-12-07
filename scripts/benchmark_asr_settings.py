"""Finite real ASR comparison on the supplied 36-second reference recording.

This is not a lecture acceptance test. It never changes runtime settings.
"""
import csv
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import settings,ROOT
from app import storage
from app.services import transcription,video
from quality_benchmark import metrics


def main():
    output=ROOT/'data/quality/v10/asr-settings';output.mkdir(parents=True,exist_ok=True)
    with (ROOT/'tests/fixtures/meta_kazakh.tsv').open(encoding='utf-8',newline='') as handle:
        reference=next(csv.DictReader(handle,delimiter='\t'))['audio_text']
    audio=output/'reference.wav'
    video.extract_audio(ROOT/'tests/fixtures/kazakh-smoke.mp4',audio)
    rows=[]
    for model in dict.fromkeys([settings.asr_kazakh_model,settings.asr_model]):
        if not model or not (settings.model_dir/model/'model.bin').is_file():continue
        for beam in (5,3,8):
            started=time.perf_counter()
            result=transcription.transcribe(audio,'kk',model_name=model,diagnostics=False,
                decoding={'ASR_BEAM_SIZE':beam,'ASR_OVERLAP_WINDOWS':'false'},output_name=f'{model}-beam{beam}.json')
            rows.append(dict(model=model,beam=beam,device=result.device,seconds=round(time.perf_counter()-started,3),
                **metrics(reference,' '.join(s.text for s in result.segments))))
            storage.write_json(output/'report.json',dict(runs=rows,runtime_changed=False,
                limitation='One short reference recording; not a lecture or proof of general Kazakh accuracy'))
            print(json.dumps(rows[-1]),flush=True)
    candidates=[]
    for model in {r['model'] for r in rows}:
        baseline=next(r for r in rows if r['model']==model and r['beam']==5)
        eligible=[r for r in rows if r['model']==model and r['wer']<=baseline['wer'] and r['cer']<=baseline['cer']]
        best=min(eligible,key=lambda r:r['seconds'])
        candidates.append(dict(model=model,reference_best=best['beam'],seconds=best['seconds'],wer=best['wer'],cer=best['cer']))
    storage.write_json(output/'report.json',dict(runs=rows,reference_candidates=candidates,runtime_changed=False,
        limitation='One short reference recording. Runtime beam remains unchanged pending a broader lecture reference set. Windows OS file cache and run order affect timings.'))


if __name__=='__main__':
    with storage.single_instance():main()

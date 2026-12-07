"""Real same-audio experiment; no reference text or substituted recognition."""
import argparse
import json
import sys
import time
import wave
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.gpu import configure_cuda
configure_cuda()
from faster_whisper import WhisperModel
import numpy as np


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',required=True)
    parser.add_argument('--audio',type=Path,default=Path('data/quality/sample.wav'))
    parser.add_argument('--device',default='cuda')
    parser.add_argument('--beam',type=int,default=5)
    parser.add_argument('--language',choices=['kk','en','auto'],default='kk')
    parser.add_argument('--vad',action=argparse.BooleanOptionalAction,default=True)
    parser.add_argument('--hints',action='store_true')
    parser.add_argument('--windowed',action='store_true')
    parser.add_argument('--production-params',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    with wave.open(str(args.audio),'rb') as stream:
        samples=np.frombuffer(stream.readframes(stream.getnframes()),dtype='<i2').astype(np.float32)/32768
    started=time.monotonic()
    model=WhisperModel(str(Path('models')/args.model),device=args.device,compute_type='int8_float16' if args.device=='cuda' else 'int8',local_files_only=True,cpu_threads=4)
    options=dict(language=None if args.language=='auto' else args.language,task='transcribe',beam_size=args.beam,vad_filter=args.vad,condition_on_previous_text=False,word_timestamps=True)
    if args.production_params:
        from app.config import settings
        options.update(vad_parameters=dict(threshold=settings.asr_vad_threshold,min_silence_duration_ms=500,speech_pad_ms=settings.asr_speech_pad_ms),hallucination_silence_threshold=2.0)
    if args.hints:
        options.update(initial_prompt='Қазақ тіліндегі математика дәрісі. Матрица, матрицалар, жол, баған, элемент, өлшем, вектор, диагональ, қосу, азайту, көбейту, транспонирлеу.',hotwords='матрица матрицалар жол баған диагональ вектор')
    if args.windowed:
        from app.services.asr_windows import transcribe_windows
        segments,info=transcribe_windows(model,samples,options)
    else:segments,info=model.transcribe(samples,**options)
    data=[dict(start=s.start,end=s.end,text=s.text.strip(),avg_logprob=s.avg_logprob,no_speech_prob=s.no_speech_prob,words=[dict(start=w.start,end=w.end,word=w.word,probability=w.probability) for w in s.words or []]) for s in segments]
    report=dict(model=args.model,device=args.device,options=options,language=info.language,language_probability=info.language_probability,seconds=round(time.monotonic()-started,2),segments=data)
    report['windowing']=dict(window_seconds=28,overlap_seconds=4) if args.windowed else None
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()

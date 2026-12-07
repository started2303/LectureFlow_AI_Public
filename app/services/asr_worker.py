"""Isolated process: a missing CUDA DLL can terminate native inference on Windows."""
import json
import sys
import wave
import gc
import os
import time
import numpy as np
from pathlib import Path
from app.services.gpu import configure_cuda
configure_cuda()
from faster_whisper import WhisperModel
from app.models.schemas import Transcript, Segment
from app.config import settings
from app.services.segmentation import split_long_segment


class ResultStorageError(OSError):
    pass


def save_result(path,value):
    from app.storage import write_json
    try:write_json(Path(path),value)
    except OSError as exc:raise ResultStorageError('ASR result storage failed') from exc


def main():
    started=time.perf_counter();profile={}
    model_path, audio, output, language, device = sys.argv[1:]
    from app.storage import write_json
    progress_path = Path(output).with_name('asr-progress.json')
    def progress(state, **values):
        try:
            write_json(progress_path, dict(state=state, pid=os.getpid(), device=device,
                       model=Path(model_path).name, updated_at=time.time(), **values))
        except OSError:
            print('ASR progress telemetry write failed; inference continues',file=sys.stderr)
    progress('loading')
    model = WhisperModel(model_path, device=device, compute_type='int8' if device == 'cpu' else 'int8_float16', local_files_only=True, cpu_threads=4)
    profile['initial_model_load_seconds']=round(time.perf_counter()-started,3)
    read_started=time.perf_counter()
    # FFmpeg already created mono PCM16/16 kHz. Reading PCM directly also avoids
    # faster-whisper 1.2.1's incompatible metadata_errors argument with PyAV 19.
    with wave.open(audio, 'rb') as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000):
            raise ValueError('Expected mono 16 kHz PCM16 WAV')
        samples = np.frombuffer(stream.readframes(stream.getnframes()), dtype='<i2').astype(np.float32) / 32768.0
    profile['wave_read_seconds']=round(time.perf_counter()-read_started,3)
    options = dict(language=None if language == 'auto' else language, task='transcribe', vad_filter=settings.asr_vad_enabled,
                   beam_size=settings.asr_beam_size, condition_on_previous_text=False, word_timestamps=True,
                   vad_parameters={'threshold':settings.asr_vad_threshold,'min_silence_duration_ms':500,'speech_pad_ms':settings.asr_speech_pad_ms},
                   hallucination_silence_threshold=2.0)
    language_samples=[];selected_language=None;mixed=False;detection_started=time.perf_counter()
    if language=='auto':
        from faster_whisper.vad import get_speech_timestamps
        from app.services.asr_language import detect_speech_language
        progress('detecting_language')
        speech=get_speech_timestamps(samples,threshold=settings.asr_vad_threshold,
                                     min_silence_duration_ms=500,speech_pad_ms=0)
        if not speech:
            save_result(output,{'error':'Сөйлеу табылмады. Дыбысы анық бейнені таңдаңыз.'})
            sys.exit(3)
        selected_language,mixed,language_samples=detect_speech_language(model,samples,speech)
        if selected_language:options['language']=selected_language
    if mixed:options['multilingual']=True
    profile['language_detection_seconds']=round(time.perf_counter()-detection_started,3)
    if settings.asr_domain_hint:
        # Full sentences in initial_prompt were echoed during writing pauses.
        # Only a short vocabulary list is permitted, never a fabricated preamble.
        options['hotwords']=' '.join(settings.asr_domain_hint.split()[:16])
    prepare_started=time.perf_counter()
    effective=options['language'];segments=None;initial_probability=None
    if effective is None:
        segments,info=model.transcribe(samples,**options)
        effective=info.language;initial_probability=getattr(info,'language_probability',None)
    kazakh_path=settings.model_dir/settings.asr_kazakh_model if settings.asr_kazakh_model else None
    if language=='auto' and not mixed and effective=='kk' and kazakh_path and (kazakh_path/'model.bin').is_file() and Path(model_path).resolve()!=kazakh_path.resolve():
        # Detection uses the multilingual model. Release it before specialized ASR.
        segments=None
        del model
        gc.collect()
        specialized_started=time.perf_counter()
        model_path=str(kazakh_path)
        model=WhisperModel(model_path,device=device,compute_type='int8' if device=='cpu' else 'int8_float16',local_files_only=True,cpu_threads=4)
        profile['specialized_model_load_seconds']=round(time.perf_counter()-specialized_started,3)
        options['language']='kk'
    windowed=settings.asr_overlap_windows and kazakh_path and Path(model_path).resolve()==kazakh_path.resolve()
    if windowed:
        from app.services.asr_windows import transcribe_windows
        segments,info=transcribe_windows(model,samples,{**options,'language':effective},settings.asr_window_seconds,settings.asr_window_overlap_seconds)
    batched=device=='cuda' and settings.asr_batch_size>1 and not windowed
    if batched:
        from faster_whisper import BatchedInferencePipeline
        segments,info=BatchedInferencePipeline(model).transcribe(samples,**options,batch_size=settings.asr_batch_size)
    elif segments is None:
        segments,info=model.transcribe(samples,**options)
    detected_probability=(sum(row['probability'] for row in language_samples if row['language']==selected_language)/
                          sum(row['language']==selected_language for row in language_samples)) if selected_language else initial_probability if initial_probability is not None else getattr(info,'language_probability',None)
    profile['decode_preparation_seconds']=round(time.perf_counter()-prepare_started,3)
    items=[]
    recognized_seconds=0
    progress('recognizing', recognized_seconds=0, total_seconds=len(samples)/16000)
    decode_started=time.perf_counter()
    for s in segments:
        if not s.text.strip():continue
        low=getattr(s,'avg_logprob',0)<-1.2 or getattr(s,'no_speech_prob',0)>.65
        item=Segment(start=s.start,end=s.end,text=s.text.strip(),avg_logprob=getattr(s,'avg_logprob',None),no_speech_prob=getattr(s,'no_speech_prob',None),
                             words=[dict(start=w.start,end=w.end,word=w.word,probability=w.probability) for w in getattr(s,'words',[]) or []],
                             needs_review=low,review_reason='ASR confidence requires review' if low else '')
        items.extend(split_long_segment(item))
        recognized_seconds=max(recognized_seconds,s.end)
        progress('recognizing', recognized_seconds=recognized_seconds, total_seconds=len(samples)/16000,
                 segments=len(items))
    if not items:
        save_result(output,{'error':'Сөйлеу табылмады. Дыбысы анық бейнені таңдаңыз.'})
        sys.exit(3)
    profile['decode_and_word_alignment_seconds']=round(time.perf_counter()-decode_started,3)
    profile['worker_total_seconds']=round(time.perf_counter()-started,3)
    profile['batch_size']=settings.asr_batch_size if batched else 1
    import ctranslate2
    profile['ctranslate2_version']=ctranslate2.__version__
    transcript = Transcript(language='mixed' if mixed else info.language, segments=items, device=device, model=Path(model_path).name,
                            language_probability=detected_probability,recognition_settings={**options,'asr_profile':profile,'language_samples':language_samples,'language_detection_method':'vad_speech_vote_v1' if language=='auto' else 'manual','language_probability_scope':'mean_probe_probability' if selected_language else 'whisper','acoustic_window_seconds':settings.asr_window_seconds if windowed else None,'acoustic_overlap_seconds':settings.asr_window_overlap_seconds if windowed else None})
    save_result(output,transcript.model_dump())
    progress('completed', recognized_seconds=recognized_seconds, total_seconds=len(samples)/16000, segments=len(items))


if __name__ == '__main__':
    try:
        main()
    except ResultStorageError:
        import traceback
        traceback.print_exc()
        sys.exit(4)

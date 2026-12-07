import logging
import os
import subprocess
import sys
import json
import time
from app.config import ROOT, settings
from app.models.schemas import Transcript

log = logging.getLogger(__name__)


def transcribe(audio, language, progress=lambda _: None, domain_hint='', *, model_name=None, decoding=None, output_name='asr-output.json', diagnostics=True, timeout_seconds=None):
    model_path = settings.model_dir/model_name if model_name else settings.model_dir / settings.asr_kazakh_model if language == 'kk' and settings.asr_kazakh_model else settings.asr_path
    if not (model_path / 'model.bin').is_file():
        raise ValueError('Whisper моделі жоқ. scripts/download_models.py іске қосыңыз.')
    output = audio.with_name(output_name)
    audio.with_name('asr-progress.json').unlink(missing_ok=True)
    devices = ['cpu'] if settings.asr_device == 'cpu' else ['cuda', 'cpu']
    warning = ''
    # A crop has one bounded budget across CUDA and CPU, unlike a full lecture.
    deadline=time.monotonic()+min(settings.asr_timeout_seconds,timeout_seconds) if timeout_seconds is not None else None
    for device in devices:
        remaining=deadline-time.monotonic() if deadline is not None else settings.asr_timeout_seconds
        if remaining<=0:raise ValueError('Acoustic reanalysis time budget exceeded; original wording preserved for review.')
        progress(device)
        started = time.monotonic()
        log.info('Whisper start model=%s device=%s compute=%s timeout=%s', model_path.name, device,
                 'int8' if device == 'cpu' else 'int8_float16', round(remaining,1))
        env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
        env['ASR_DOMAIN_HINT']=domain_hint or settings.asr_domain_hint
        if model_name:env['ASR_KAZAKH_MODEL']=''
        for key,value in (decoding or {}).items():
            env[key]=str(value)
        try:
            from app.services.job_control import run
            result = run([sys.executable, '-m', 'app.services.asr_worker', str(model_path.resolve()), str(audio.resolve()), str(output.resolve()), language, device], cwd=ROOT, env=env, capture_output=True, timeout=remaining)
        except subprocess.TimeoutExpired:
            log.error('ASR %s timed out', device)
            if deadline is not None:
                raise ValueError('Acoustic reanalysis time budget exceeded; original wording preserved for review.')
            if device == 'cpu':
                raise ValueError('Whisper CPU өңдеу уақыты аяқталды. Қысқарақ бейнемен қайталаңыз немесе ASR_TIMEOUT_SECONDS шегін тексеріңіз.')
            warning = 'GPU өңдеу уақыты аяқталды. CPU режиміне ауысу.'
            continue
        if result.returncode == 0:
            transcript = Transcript.model_validate_json(output.read_text(encoding='utf-8'))
            transcript.warning = warning
            log.info('Whisper end model=%s device=%s seconds=%.3f segments=%s', transcript.model,
                     device, time.monotonic()-started, len(transcript.segments))
            from app.storage import write_json
            if diagnostics:
                write_json(settings.data_dir / 'asr-diagnostics.json', {'last_device': device, 'cuda_inference_verified': device == 'cuda', 'warning': warning, 'model':transcript.model})
            return transcript
        if result.returncode == 3:
            raise ValueError(json.loads(output.read_text(encoding='utf-8'))['error'])
        if result.returncode == 4:
            raise ValueError('ASR нәтижесін дискіге сақтау мүмкін болмады. Жазу рұқсатын және бос орынды тексеріңіз.')
        log.error('ASR %s exit=%s stderr=%s', device, result.returncode, result.stderr.decode('utf-8', errors='replace')[-1500:])
        if device == 'cuda':
            detail=result.stderr.decode('utf-8',errors='replace').casefold()
            native_failure=result.returncode<0 or result.returncode>2**30
            if not native_failure and not any(word in detail for word in ['cuda','cublas','cudnn','nvidia','gpu']):
                raise ValueError('Whisper бағдарламалық қатемен тоқтады; бұл CUDA ақауы емес. data/app.log журналын тексеріңіз.')
            warning = 'CUDA іске қосылмады. CPU режимі қолданылды; өңдеу баяу болуы мүмкін.'
            log.warning(warning)
    raise ValueError('Сөйлеуді тану орындалмады. Модельді, дыбысты және data/app.log журналын тексеріңіз.')

import json
import math
import shutil
import subprocess
import wave
import logging
import numpy as np
from pathlib import Path
from app.config import settings

EXTENSIONS = {'.mp4', '.mov', '.webm'}
log = logging.getLogger(__name__)


def run(args, timeout=180):
    try:
        from app.services.job_control import run as controlled_run
        result = controlled_run(args, capture_output=True, timeout=timeout, check=True)
        return result.stdout
    except FileNotFoundError as exc:
        raise ValueError('FFmpeg/ffprobe табылмады. Орнатылуын тексеріңіз.') from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        stderr = getattr(exc, 'stderr', None) or b''
        log.error('Media command=%s error=%s stderr=%s', Path(args[0]).name,
                  type(exc).__name__, stderr.decode('utf-8', errors='replace')[-2000:])
        raise ValueError('Бейне өңделмеді: файлды және FFmpeg орнатылуын тексеріңіз.') from exc


def validate_name(name):
    if Path(name).suffix.lower() not in EXTENSIONS:
        raise ValueError('MP4, MOV немесе WEBM бейнесін таңдаңыз.')


def probe(path, *, allow_audio_only=False, min_duration_seconds=None):
    validate_name(path.name)
    if not 0 < path.stat().st_size <= settings.max_upload_mb * 1024**2:
        raise ValueError('Файл бос немесе көлемі рұқсат етілген шектен асты.')
    try:
        if shutil.which(settings.ffprobe):
            info = json.loads(run([settings.ffprobe, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], 30))
            duration = float(info['format']['duration'])
            streams = {s['codec_type'] for s in info['streams']}
        else:
            import av
            with av.open(str(path)) as container:
                duration = float(container.duration) / 1_000_000 if container.duration is not None else float('nan')
                streams = {stream.type for stream in container.streams}
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError('Бейне туралы ақпарат оқылмады.') from exc
    minimum = settings.min_duration_seconds if min_duration_seconds is None else min_duration_seconds
    if not math.isfinite(duration) or not minimum <= duration <= settings.max_duration_seconds:
        raise ValueError(f'Бейне ұзақтығы {minimum/60:g}–{settings.max_duration_seconds/60:g} минут болуы керек.')
    if not ({'audio'} if allow_audio_only else {'audio', 'video'}) <= streams:
        raise ValueError('Бейнеде бейне және дыбыс жолдары болуы керек.')
    return duration


def finalize_tab_audio(source):
    """Remux MediaRecorder's unseekable WebM; retain the original uploaded bytes."""
    import av
    target = source.with_name('tab-audio.webm')
    try:
        with av.open(str(source)) as incoming, av.open(str(target), 'w', format='webm') as outgoing:
            if not incoming.streams.audio or incoming.streams.video:
                raise ValueError('Expected tab audio only')
            stream = incoming.streams.audio[0]
            output = outgoing.add_stream_from_template(stream)
            for packet in incoming.demux(stream):
                if packet.dts is None: continue
                if packet.pts is not None and float(packet.pts * packet.time_base) > settings.max_duration_seconds + 2:
                    raise ValueError('Recording exceeds duration limit')
                packet.stream = output
                outgoing.mux(packet)
        return target
    except Exception:
        target.unlink(missing_ok=True)
        raise


def extract_audio(video, output):
    if shutil.which(settings.ffmpeg):
        run([settings.ffmpeg, '-nostdin', '-y', '-v', 'error', '-i', str(video), '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(output)], 300)
    else:
        import av
        with av.open(str(video)) as container, wave.open(str(output), 'wb') as wav:
            if not container.streams.audio:raise ValueError('Бейнеде дыбыс жолы жоқ.')
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(16000)
            resampler=av.audio.resampler.AudioResampler(format='s16',layout='mono',rate=16000)
            for frame in container.decode(container.streams.audio[0]):
                for part in resampler.resample(frame):wav.writeframes(part.to_ndarray().tobytes())
            for part in resampler.resample(None):wav.writeframes(part.to_ndarray().tobytes())
    stats = audio_stats(output)
    output.with_name('audio-diagnostics.json').write_text(json.dumps(stats, indent=2), encoding='utf-8')
    if stats['peak_pcm16'] == 0:
        raise ValueError('Бейненің дыбыс жолында дыбыс жоқ (сандық тыныштық). Микрофон немесе жүйелік дыбыс жазылған бейнені жүктеңіз. Мәтін мен презентация жасалған жоқ.')


def audio_stats(path):
    with wave.open(str(path), 'rb') as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000):
            raise ValueError('Expected mono PCM16 WAV at 16 kHz')
        count=stream.getnframes()
        samples=np.frombuffer(stream.readframes(count),dtype='<i2').astype(np.float64)
    peak=int(np.max(np.abs(samples))) if samples.size else 0
    rms=float(np.sqrt(np.mean(samples**2))) if samples.size else 0
    return {'duration_seconds':count/16000, 'peak_pcm16':peak, 'rms_pcm16':rms, 'digital_silence':peak==0}


def extract_frame(video, output, timestamp):
    if shutil.which(settings.ffmpeg):
        run([settings.ffmpeg, '-nostdin', '-y', '-v', 'error', '-ss', str(timestamp), '-i', str(video), '-frames:v', '1', '-vf', 'scale=960:-2', str(output)], 30)
    else:
        import av
        with av.open(str(video)) as container:
            if not container.streams.video:raise ValueError('Бейнеде бейне жолы жоқ.')
            stream=container.streams.video[0]
            container.seek(max(0,int(timestamp*1_000_000)),backward=True)
            frame=next((frame for frame in container.decode(stream) if frame.time is not None and frame.time>=timestamp),None)
            if frame is None:raise ValueError('Бейне кадры алынбады.')
            height=round(frame.height*960/frame.width/2)*2
            frame.reformat(width=960,height=height).to_image().save(output)
    if not output.is_file():
        raise ValueError('Бейне кадры алынбады.')


def available():
    external={name: bool(shutil.which(getattr(settings, name))) for name in ('ffmpeg', 'ffprobe')}
    try:import av;external['pyav_media_fallback']=True
    except ImportError:external['pyav_media_fallback']=False
    return external

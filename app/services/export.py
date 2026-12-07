from pathlib import Path
from app.models.schemas import Transcript


def stamp(seconds):
    milliseconds = round(seconds * 1000)
    hours, milliseconds = divmod(milliseconds, 3600000)
    minutes, milliseconds = divmod(milliseconds, 60000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f'{hours:02}:{minutes:02}:{secs:02},{milliseconds:03}'


def export_transcript(transcript: Transcript, folder: Path):
    (folder / 'transcript.txt').write_text('\n'.join(s.text for s in transcript.segments) + '\n', encoding='utf-8')
    srt = '\n\n'.join(f'{i}\n{stamp(s.start)} --> {stamp(s.end)}\n{s.text}' for i, s in enumerate(transcript.segments, 1))
    (folder / 'transcript.srt').write_text(srt + '\n', encoding='utf-8')

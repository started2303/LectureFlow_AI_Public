"""Experimental real-frame OCR. Never supplies content to production slides."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from pydantic import Field

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE',None)
from app.models.schemas import StrictModel
from app.services.video import extract_frame
from app.services.llm import request_json,AUDIT_DIRECTORY


class BoardReading(StrictModel):
    text: str = Field(max_length=2000)
    formulas: list[str] = Field(max_length=12)
    uncertain: bool
    issues: list[str] = Field(max_length=12)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('video',type=Path)
    parser.add_argument('--timestamp',type=float,required=True)
    parser.add_argument('--model',default='hf.co/mradermacher/Qwen3.5-9B-Kazakh-GGUF:Q4_K_M')
    parser.add_argument('--output-dir',type=Path,default=Path('data/quality/board-probe'))
    args=parser.parse_args()
    if args.timestamp<0:parser.error('timestamp must be nonnegative')
    args.output_dir.mkdir(parents=True,exist_ok=True)
    stem=f'frame-{args.timestamp:g}'
    frame=args.output_dir/(stem+'.jpg')
    extract_frame(args.video,frame,args.timestamp)
    token=AUDIT_DIRECTORY.set(args.output_dir)
    report=dict(video=str(args.video),timestamp=args.timestamp,frame=str(frame),model=args.model,
        status='unverified_experiment',used_for_slides=False,
        video_sha256=hashlib.file_digest(args.video.open('rb'),'sha256').hexdigest())
    try:
        reading=request_json(BoardReading,
            'Transcribe ONLY legible text and mathematical notation actually visible on the whiteboard in this frame. '
            'Do not supply missing indices, unseen entries, a lecture explanation or a definition from general knowledge. '
            'Preserve visible ellipses. Mark an unreadable span [unreadable] and uncertain=true. '
            'If no notation is legible, return empty text and formulas, uncertain=true. '
            'Use text for literal board labels and formulas for literal visible formulas. '
            'Do not describe the person. This is an unverified OCR experiment, not a transcript correction.',
            model=args.model,images=[frame])
        report['reading']=reading.model_dump()
    except Exception as exc:
        report.update(status='failed',error=str(exc))
    finally:AUDIT_DIRECTORY.reset(token)
    target=args.output_dir/(stem+'.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    return 1 if report['status']=='failed' else 0


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())

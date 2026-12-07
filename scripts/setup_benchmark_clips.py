"""Explicit preparation of real lecture excerpts; no repetition or synthetic speech."""
import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('--output',type=Path,default=Path('test_videos/v151'))
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    for minutes in (5,10,20):
        path=args.output/f'lecture-{minutes}m.mp4'
        if not path.is_file():
            subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(args.source),'-t',str(minutes*60+.05),
                            '-map','0:v:0','-map','0:a:0','-c','copy',str(path)],check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','json',str(path)]))
        duration=float(info['format']['duration'])
        if abs(duration-minutes*60)>2:raise ValueError('Excerpt duration does not match the requested real media duration')
        rows.append(dict(minutes=minutes,path=str(path.resolve()),duration_seconds=duration,
                         sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    report=dict(source=str(args.source.resolve()),source_sha256=hashlib.sha256(args.source.read_bytes()).hexdigest(),
                method='First 5/10/20 minutes of the same real lecture, stream copy; no repeated or generated media',clips=rows)
    (args.output/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()

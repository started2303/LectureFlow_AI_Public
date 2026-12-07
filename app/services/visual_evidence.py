"""Bounded CPU frame selection and local OCR; unverified formulas never become lecture facts."""
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from uuid import uuid4
from PIL import Image,ImageChops,ImageFilter,ImageStat
from app import storage
from app.config import ROOT,settings
from app.services.job_control import run,checkpoint

VERSION='scene-sampling-ocr-v1'


def informative(paths,maximum):
    scored=[];previous=None
    for index,path in enumerate(paths):
        with Image.open(path) as source:
            thumb=source.convert('L').resize((256,144))
            edge=ImageStat.Stat(thumb.filter(ImageFilter.FIND_EDGES)).mean[0]
            change=ImageStat.Stat(ImageChops.difference(previous,thumb)).mean[0] if previous is not None else 255
            previous=thumb
        # A blank image or repeated static image provides no extra OCR evidence.
        if edge<3 or change<2:continue
        scored.append((edge+min(change,30),index,path))
    # Spread selection over the complete lecture instead of only its busy start.
    selected=[]
    for section in range(maximum):
        candidates=[s for s in scored if section*len(paths)/maximum<=s[1]<(section+1)*len(paths)/maximum]
        if candidates:selected.append(max(candidates,key=lambda s:s[0]))
    return sorted(selected,key=lambda s:s[1])


def analyze(video,transcript,directory):
    started=time.perf_counter();directory=Path(directory);target=directory/'visual-evidence';target.mkdir(exist_ok=True)
    signature=hashlib.sha256((VERSION+str(settings.visual_max_frames)+transcript.language+
        hashlib.sha256(Path(video).read_bytes()).hexdigest()).encode()).hexdigest()
    cached=target/'report.json'
    if cached.is_file():
        value=json.loads(cached.read_text(encoding='utf-8'))
        if value.get('key')==signature and all(Path(f['path']).is_file() for f in value.get('frames',[])):
            return {**value,'cache_hit':True,'seconds':round(time.perf_counter()-started,3)}
    build=target/('sample-'+uuid4().hex);build.mkdir()
    try:
        # One low-rate pass, not a multimodal model call for every video frame.
        run([settings.ffmpeg,'-nostdin','-v','error','-i',str(video),'-an','-vf',
             'fps=1/20,scale=960:-2','-frames:v','180','-q:v','3',str(build/'frame-%04d.jpg')],
            timeout=90,capture_output=True,check=True)
        paths=sorted(build.glob('frame-*.jpg'));frames=[]
        for _,index,path in informative(paths,settings.visual_max_frames):
            checkpoint('visual_frame_selection')
            final=target/f'frame-{index:04d}.jpg';shutil.copyfile(path,final)
            at=min(transcript.segments[-1].end,index*20+10)
            frames.append(dict(path=str(final.resolve()),at=at,image_sha256=hashlib.sha256(final.read_bytes()).hexdigest(),
                source_ids=[i for i,s in enumerate(transcript.segments) if s.start<=at+10 and s.end>=at-10]))
        manifest=target/'ocr-request.json';ocr=target/'ocr-result.json'
        storage.write_json(manifest,dict(language=transcript.language,frames=frames))
        result=dict(status='unavailable',frames=[],reason='Windows OCR is unavailable on this platform')
        if os.name=='nt' and frames:
            try:
                run(['powershell.exe','-NoProfile','-File',str(ROOT/'scripts/ocr_frames.ps1'),
                     '-Manifest',str(manifest.resolve()),'-Output',str(ocr.resolve())],timeout=60,capture_output=True,check=True)
                result=json.loads(ocr.read_text(encoding='utf-8-sig'))
            except Exception as exc:
                from app.services.job_control import JobCancelled
                if isinstance(exc,JobCancelled):raise
                result=dict(status='unavailable',frames=[],reason=type(exc).__name__)
        by_path={f['path']:f for f in result.get('frames',[])}
        for frame in frames:
            frame['ocr']=by_path.get(frame['path'],{}).get('text','')
            frame['formula_candidates']=[line for line in by_path.get(frame['path'],{}).get('lines',[]) if re.search(r'[=∑∫×²³]',line)]
            frame['verification']='unverified_image_transcription'
        value=dict(key=signature,version=VERSION,status=result['status'],frames=frames,sampled_frames=len(paths),
            ocr={k:v for k,v in result.items() if k!='frames'},seconds=round(time.perf_counter()-started,3),cache_hit=False,
            limitation='Images and OCR are time-aligned evidence candidates. No OCR formula is promoted to a scientific claim without independent validation.')
        storage.write_json(cached,value);return value
    finally:
        if build.resolve().parent!=target.resolve():raise ValueError('Unsafe visual staging path')
        shutil.rmtree(build,ignore_errors=True)

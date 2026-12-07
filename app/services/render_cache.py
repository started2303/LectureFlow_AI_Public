"""Content-addressed local export reuse. Every restored artifact is hash checked."""
import hashlib
import json
import os
import shutil
from pathlib import Path
from uuid import uuid4
from app import storage
from app.config import ROOT


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def key(deck,source_url):
    from app.services.slide_rendering import executable
    renderer=executable()
    codes={name:digest(ROOT/'app/services'/name) for name in
           ['slides.py','slide_layouts.py','layout_engine.py','professional_layouts.py','presentation_themes.py','slide_rendering.py','render_cache.py','render_pages.py']}
    fonts=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
    metadata={name:(path.stat().st_size,path.stat().st_mtime_ns) for name in ['arial.ttf','times.ttf','cambria.ttc']
              if (path:=fonts/name).is_file()}
    value=dict(version=1,deck=deck.model_dump(),source_url=source_url,code=codes,fonts=metadata,
               renderer=(str(renderer),renderer.stat().st_mtime_ns) if renderer else None)
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def files(deck,report=None):
    count=len((report or {}).get('page_map') or deck.slides)
    return ['presentation.pptx','presentation.pdf','render-report.json']+[f'slide-{i}.png' for i in range(count)]


def restore(directory,signature,deck,*,target=None):
    directory=Path(directory);cached=directory/'export-cache'/signature;manifest=cached/'manifest.json'
    if not manifest.is_file():return None
    try:
        value=json.loads(manifest.read_text(encoding='utf-8'))
        report=json.loads((cached/'render-report.json').read_text(encoding='utf-8'))
        names=files(deck,report)
        if value['key']!=signature or set(value['hashes'])!=set(names):return None
        if any(digest(cached/name)!=value['hashes'][name] for name in names):return None
        if report.get('page_map'):
            from app.services.render_pages import page_slides
            page_slides(deck,report['page_map'])
        if report['status']!='passed' or len(report['pages'])!=len(names)-3:return None
        if any(page.get('png_sha256') and page['png_sha256']!=value['hashes'][f'slide-{index}.png']
               for index,page in enumerate(report['pages'])):return None
        if any(report.get(key)!=value['hashes'][name] for key,name in
               (('pptx_sha256','presentation.pptx'),('pdf_sha256','presentation.pdf'))):return None
        destination=target or directory
        preview=destination/'preview';preview.mkdir(exist_ok=True)
        for name in [n for n in names if n!='presentation.pptx']+['presentation.pptx']:
            output=destination/name if name.endswith('.pptx') else preview/name
            temporary=output.with_name('.cache-'+uuid4().hex+'-'+output.name)
            shutil.copyfile(cached/name,temporary);storage.atomic_replace(temporary,output)
        return {**report,'cache_hit':True,'verification':'matching content/code/fonts/renderer key and every artifact SHA256'}
    except (OSError,ValueError,KeyError,TypeError):return None


def save(directory,signature,deck):
    directory=Path(directory);root=directory/'export-cache';cached=root/signature
    # Keep a finite eight-entry per-job cache. New content still exports normally
    # when the cache is full; no user artifact is deleted to reclaim space.
    root.mkdir(exist_ok=True)
    if not cached.is_dir() and sum(p.is_dir() for p in root.iterdir())>=8:return
    cached.mkdir(exist_ok=True);hashes={}
    report=json.loads((directory/'preview'/'render-report.json').read_text(encoding='utf-8'))
    for name in files(deck,report):
        source=directory/name if name.endswith('.pptx') else directory/'preview'/name
        shutil.copyfile(source,cached/name);hashes[name]=digest(cached/name)
    storage.write_json(cached/'manifest.json',dict(key=signature,hashes=hashes))

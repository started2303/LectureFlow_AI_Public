"""Actual PPTX -> LibreOffice -> PDF -> PNG validation, entirely local."""
import json
import hashlib
import os
import re
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path
from uuid import uuid4
from app.config import ROOT
from app import storage


def executable():
    path=ROOT/'.runtime/slide-renderer-path.txt'
    if path.is_file():
        program=Path(path.read_text(encoding='utf-8').strip())
        if program.is_file():return program
    return None


def formula_visible(expected, rendered, *, separate_fields=False):
    """Require the actual formula glyphs and operators in PDF reading order."""
    normalize=lambda value: ''.join(unicodedata.normalize('NFKC', value).replace('−', '-').split())
    remaining = normalize(rendered)
    fields = expected.split(';') if separate_fields else [expected]
    for field in fields:
        literal = normalize(field)
        offset = remaining.find(literal)
        if offset < 0:
            return False
        remaining = remaining[offset + len(literal):]
    return True


def render_and_check(pptx,deck,directory,*,page_map=None):
    program=executable()
    if not program:raise ValueError('Слайдтарды тексеру құралы жоқ. scripts/setup_slide_renderer.py іске қосыңыз.')
    import fitz
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    build=directory/('render-'+uuid4().hex);build.mkdir()
    # LibreOffice silently exits without a PDF when its internal Windows
    # profile paths exceed legacy path limits. Keep this root short even
    # when the staged presentation is several directories below a job.
    profile=ROOT/'.runtime'/'lo'/uuid4().hex[:10]
    profile.parent.mkdir(parents=True,exist_ok=True)
    if program.with_suffix('.com').is_file():program=program.with_suffix('.com')
    command=[str(program),'-env:UserInstallation='+profile.resolve().as_uri(),'--headless','--convert-to',
             'pdf:impress_pdf_Export','--outdir',str(build.resolve()),str(Path(pptx).resolve())]
    from app.services.job_control import run as controlled_run
    process=controlled_run(command,capture_output=True,timeout=240,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    audit=dict(returncode=process.returncode,stdout=process.stdout.decode('utf-8',errors='replace')[-4000:],
        stderr=process.stderr.decode('utf-8',errors='replace')[-4000:],profile=str(profile),input=str(pptx))
    storage.write_json(build/'process.json',audit)
    pdf=build/(Path(pptx).stem+'.pdf')
    if process.returncode or not pdf.is_file():
        storage.write_json(directory/'render-failure.json',audit)
        raise ValueError('PPTX нақты рендерден өтпеді. Жергілікті LibreOffice құралының журналын тексеріңіз.')
    report=dict(engine='LibreOffice',status='passed',pages=[],
        pptx_sha256=hashlib.sha256(Path(pptx).read_bytes()).hexdigest(),
        pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())
    # PDF engines may emit subscript glyphs as separate positioned runs:
    # a₂₃ becomes "a\n₂₃". Count letters and numeric runs independently on
    # both sides instead of treating that extraction order as missing text.
    tokenize=lambda value:Counter(re.findall(r'[^\W\d_]+|\d+',unicodedata.normalize('NFKC',value.casefold().replace('\u00ad',''))))
    from app.services.render_pages import page_slides
    if page_map is None:
        page_map=[dict(slide_index=i,bullet_start=0,bullet_stop=len(s.bullets)) for i,s in enumerate(deck.slides)]
    slides=page_slides(deck,page_map)
    report['page_map']=page_map
    report['renderer_version']=18
    with fitz.open(pdf) as document:
        if len(document)!=len(slides):raise ValueError('Rendered PPTX page count does not match the deck')
        for index,(page,slide) in enumerate(zip(document,slides)):
            from app.services.professional_layouts import visible_summary, EXPLICIT_CODE
            editorial=deck.theme in {'academic','scientific'}
            summary=visible_summary(slide) if editorial else slide.summary
            bullets=[match[1] if editorial and (match:=EXPLICIT_CODE.fullmatch(value)) else value for value in slide.bullets]
            actual=page.get_text();expected=tokenize(slide.title+' '+summary+' '+' '.join(bullets)+
                (' '+' '.join(slide.teaching.bullets)+' '+slide.teaching.formula if slide.teaching else '')+' '+slide.formula)
            missing=expected-tokenize(actual)
            coverage=1-sum(missing.values())/max(1,sum(expected.values()))
            outside=[block for block in page.get_text('blocks') if block[0]<-1 or block[1]<-1 or block[2]>page.rect.width+1 or block[3]>page.rect.height+1]
            formula_ok = not slide.formula or formula_visible(slide.formula, actual,
                separate_fields=bool(slide.matrix and not slide.result_matrix and not slide.teaching))
            if coverage<.98 or outside or '\ufffd' in actual or not formula_ok:
                storage.write_json(directory/'render-failure.json',dict(index=index,text_coverage=coverage,
                    missing_tokens=dict(missing),outside=outside,formula_visible=formula_ok,extracted_text=actual))
                raise ValueError(f'Rendered slide {index+1} loses text or overflows (coverage={coverage:.3f}); shorten the slide')
            png=build/f'slide-{index}.png'
            page.get_pixmap(matrix=fitz.Matrix(1.4,1.4),alpha=False).save(png)
            report['pages'].append(dict(index=index,text_coverage=round(coverage,4),bounds='passed',
                                        png_sha256=hashlib.sha256(png.read_bytes()).hexdigest()))
    for path in build.glob('*.png'):storage.atomic_replace(path,directory/path.name)
    storage.atomic_replace(pdf,directory/pdf.name)
    storage.write_json(directory/'render-report.json',report)
    return report

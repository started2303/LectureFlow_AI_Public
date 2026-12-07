"""Verify a real local DOCX export using installed LibreOffice and PyMuPDF."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile
from xml.etree import ElementTree
from collections import Counter
from uuid import UUID,uuid4

os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import httpx
import fitz
from app.services.slide_rendering import executable


def main():
    parser=argparse.ArgumentParser();parser.add_argument('job_id');parser.add_argument('--url',default='http://127.0.0.1:8000')
    parser.add_argument('--local',action='store_true',help='Verify the saved DOCX and notes without starting a backend')
    parser.add_argument('--directory',type=Path,help='Read an isolated production notes output instead of the saved job (requires --local)')
    parser.add_argument('--output',type=Path,default=Path('data/quality/v5-notes'));args=parser.parse_args()
    job_id=str(UUID(args.job_id));args.output.mkdir(parents=True,exist_ok=True)
    if args.local:
        from app import storage
        directory=args.directory or storage.folder(job_id)
        value=json.loads((directory/'academic-notes.json').read_text(encoding='utf8'))
        data=(directory/'notes.docx').read_bytes()
    else:
        with httpx.Client(base_url=args.url,trust_env=False,timeout=30) as client:
            response=client.get(f'/api/jobs/{job_id}/notes.docx');response.raise_for_status()
            material=client.get(f'/api/jobs/{job_id}/study');material.raise_for_status()
            value=material.json()
        data=response.content
    docx=args.output/'lecture-notes.docx';docx.write_bytes(data)
    with ZipFile(docx) as package:
        root=ElementTree.fromstring(package.read('word/document.xml'))
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    paragraphs=[''.join(p.itertext()) for p in root.findall('.//w:p',ns)]
    expected_paragraphs=[value['title'],value['scope']]+[text for s in value['sections']
        for text in [s['title'],*s['text'],*([s['formula']] if s['formula'] else [])]]
    expected_paragraphs += [item['text'] for item in value.get('source_limitations',[])]
    if Counter(expected_paragraphs)-Counter(paragraphs):
        raise RuntimeError('DOCX changed or omitted an exact notes paragraph, heading or formula')
    program=executable()
    if not program:raise RuntimeError('Local LibreOffice renderer is not configured')
    if program.with_suffix('.com').is_file():program=program.with_suffix('.com')
    from app.config import ROOT
    profile=(ROOT/'.runtime'/'lo'/uuid4().hex[:10]).resolve().as_uri()
    process=subprocess.run([str(program),'-env:UserInstallation='+profile,'--headless','--convert-to','pdf:writer_pdf_Export','--outdir',str(args.output.resolve()),str(docx.resolve())],capture_output=True,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    pdf=docx.with_suffix('.pdf')
    if process.returncode or not pdf.is_file():raise RuntimeError('DOCX rendering failed: '+process.stderr.decode(errors='replace')[-400:])
    expected=' '.join([value['title'],value['scope']]+[text for section in value['sections']
        for text in [section['title'],*section['text'],section['formula']]]+
        [item['text'] for item in value.get('source_limitations',[])])
    tokens=lambda text:Counter(re.findall(r'\w+',text.casefold().replace('\u00ad','')))
    actual='';pages=[]
    with fitz.open(pdf) as document:
        for i,page in enumerate(document):
            text=page.get_text();actual+=text
            outside=[b for b in page.get_text('blocks') if b[0]<-1 or b[1]<-1 or b[2]>page.rect.width+1 or b[3]>page.rect.height+1]
            if outside or '\ufffd' in text:raise RuntimeError('DOCX text is clipped or has missing glyphs')
            page.get_pixmap(matrix=fitz.Matrix(1.4,1.4),alpha=False).save(args.output/f'page-{i+1}.png')
            pages.append(dict(page=i+1,bounds='passed'))
    missing=tokens(expected)-tokens(actual);coverage=1-sum(missing.values())/max(1,sum(tokens(expected).values()))
    if coverage<.98:raise RuntimeError(f'DOCX loses text: {coverage:.3f}')
    report=dict(job_id=job_id,status='passed',method='LibreOffice Writer -> PDF -> PyMuPDF PNG',pages=pages,text_coverage=coverage,docx_text_exact=True,
        sections=len(value['sections']),words=sum(len(t.split()) for s in value['sections'] for t in s['text']),
        characters=sum(len(t) for s in value['sections'] for t in s['text']),
        scope='Actual DOCX export and rendering; not new ASR or scientific acceptance')
    (args.output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()

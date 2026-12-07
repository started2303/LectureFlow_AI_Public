"""Explicit source ingestion, not inference. Keep exact URLs, HTML and hashes."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.knowledge import CATALOG,CACHE,extract_paragraphs
import argparse
import hashlib
import json
from datetime import datetime,timezone
import httpx
from urllib.parse import urlparse


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--topic',choices=list(CATALOG)+['all'],default='all')
    args=parser.parse_args();CACHE.mkdir(parents=True,exist_ok=True)
    with httpx.Client(timeout=45,trust_env=False,follow_redirects=True) as client:
        for key,source in CATALOG.items():
            if args.topic not in {'all',key}:continue
            response=client.get(source['url']);response.raise_for_status()
            if response.url.host!=urlparse(source['url']).hostname or len(response.content)>10*1024**2:raise ValueError('Unexpected source response')
            paragraphs=extract_paragraphs(response.content,include_tables=key=='binary_units')
            if len(paragraphs)<4:raise ValueError('Educational page has insufficient actual content')
            # Store the publisher’s stated license, rather than assuming it.
            licenses=sorted(set(__import__('re').findall(r'https?://creativecommons.org/licenses/[^"\s<>]+',response.text)))
            license_text='; '.join(licenses) if licenses else source['license']+'; see publisher page'
            (CACHE/(key+'.html')).write_bytes(response.content)
            record=dict(title=source['title'],url=source['url'],license=license_text,
                retrieved_at=datetime.now(timezone.utc).isoformat(),sha256=hashlib.sha256(response.content).hexdigest(),paragraphs=paragraphs)
            (CACHE/(key+'.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
            print(key,len(paragraphs),record['sha256'],flush=True)

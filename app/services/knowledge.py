"""Open educational snapshots. Runtime reads pinned local evidence, never web guesses."""
import hashlib
import json
import re
from pathlib import Path
from app.config import ROOT
from app.models.content import KnowledgeCitation

CATALOG={
    'binary_units':dict(title='NIST: Prefixes for binary multiples',
        url='https://physics.nist.gov/cuu/Units/binary.html',
        license='NIST public educational reference; see publisher terms',
        terms=[],search=['kibi','kilobyte','eight bits','8 bit','1000','1024']),
    'information':dict(title='Poole and Mackworth: Artificial Intelligence — Information Theory',
        url='https://www.cs.ubc.ca/~poole/aibook/html1e/ArtInt_146.html',
        license='See author and publisher terms; short cited educational excerpts',
        terms=['алфавит','ақпарат','информац','information','бит','binary digit'],
        search=['binary digit','bits can distinguish','information theory']),
    'matrices':dict(title='OpenStax College Algebra 2e: Matrices and Matrix Operations',
        url='https://openstax.org/books/college-algebra-2e/pages/7-5-matrices-and-matrix-operations',
        license='CC BY 4.0',terms=['матрица','матриц','matrix','matrices'],
        search=['rectangular array','rows and columns','matrix is','dimension']),
    'derivatives':dict(title='OpenStax Calculus Volume 1: Defining the Derivative',
        url='https://openstax.org/books/calculus-volume-1/pages/3-1-defining-the-derivative',
        license='CC BY-NC-SA 4.0',terms=['туынды','производн','derivative'],
        search=['derivative of','limit','rate of change']),
    'integrals':dict(title='OpenStax Calculus Volume 1: The Definite Integral',
        url='https://openstax.org/books/calculus-volume-1/pages/5-2-the-definite-integral',
        license='CC BY-NC-SA 4.0',terms=['интеграл','integral'],
        search=['definite integral','riemann','limit']),
    'newton':dict(title='OpenStax University Physics Volume 1: Newton’s Second Law',
        url='https://openstax.org/books/university-physics-volume-1/pages/5-3-newtons-second-law',
        license='CC BY 4.0',terms=['ньютон','newton','үдеу','ускорение'],
        search=['second law','net force','acceleration']),
}
CACHE=ROOT/'data'/'knowledge'


def extract_paragraphs(raw,include_tables=False):
    """Дәйексөз тек хеші тексерілген HTML мәтінінен алынады."""
    from lxml import html
    tree=html.fromstring(raw)
    for node in tree.xpath('//script|//style|//nav|//header|//footer'):
        node.drop_tree()
    for node in tree.xpath('//*[@aria-hidden="true"]|//*[local-name()="annotation"]'):
        if node.getparent() is not None:
            node.drop_tree()
    paragraphs=[' '.join(node.text_content().split()) for node in tree.xpath('//p|//tr' if include_tables else '//p')]
    return list(dict.fromkeys(p for p in paragraphs if 50<=len(p)<=5000))


def topic_for(text):
    text=text.casefold()
    return next((key for key,record in CATALOG.items() if any(term in text for term in record['terms'])),None)


def load_evidence(topic):
    path=CACHE/(topic+'.json')
    if topic not in CATALOG or not path.is_file():return None
    record=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(record,dict) or any(not isinstance(record.get(key),str) for key in ['url','license','sha256']):
        raise ValueError('Knowledge snapshot metadata is invalid')
    raw=CACHE/(topic+'.html')
    if not raw.is_file():
        raise ValueError('Knowledge HTML snapshot is missing')
    html_bytes=raw.read_bytes()
    if hashlib.sha256(html_bytes).hexdigest()!=record['sha256']:
        raise ValueError('Knowledge snapshot checksum mismatch')
    if record['url']!=CATALOG[topic]['url']:raise ValueError('Unknown educational source')
    paragraphs=extract_paragraphs(html_bytes,include_tables=topic=='binary_units')
    if record.get('paragraphs')!=paragraphs:
        raise ValueError('Knowledge paragraphs do not match the verified HTML snapshot')
    terms=CATALOG[topic]['search']
    ranked=sorted(enumerate(paragraphs),key=lambda pair:sum(t in pair[1].casefold() for t in terms),reverse=True)
    selected=[];size=0
    for index,text in ranked:
        if len(text)>1600 or not any(t in text.casefold() for t in terms):continue
        if size+len(text)>2200:continue
        selected.append((index,text));size+=len(text)
        if len(selected)==3:break
    if not selected:return None
    selected.sort()
    return KnowledgeCitation(source_id=topic,title=CATALOG[topic]['title'],url=record['url'],
        snapshot_sha256=record['sha256'],license=record['license'],
        retrieved_at=record.get('retrieved_at',''),
        excerpt='\n'.join(text for _,text in selected))


def available():
    return [key for key in CATALOG if (CACHE/(key+'.json')).is_file()]


def ensure_evidence(topic):
    """Use a pinned snapshot, or fetch a missing allowlisted publisher page.

    No query text, transcript or user files are sent. An unavailable publisher
    merely omits the optional supplement. Invalid existing snapshots still fail
    integrity validation; they are never silently replaced.
    """
    existing=load_evidence(topic)
    if existing or topic not in CATALOG:return existing
    import httpx
    import time
    from datetime import datetime,timezone
    from app import storage
    try:
        started=time.monotonic()
        with httpx.Client(timeout=httpx.Timeout(8,connect=3),trust_env=False,follow_redirects=False) as client:
            with client.stream('GET',CATALOG[topic]['url']) as response:
                response.raise_for_status()
                if 'text/html' not in response.headers.get('content-type',''):return None
                chunks=[];size=0
                for chunk in response.iter_bytes():
                    if time.monotonic()-started>10:return None
                    size+=len(chunk)
                    if size>4*1024**2:return None
                    chunks.append(chunk)
        raw=b''.join(chunks);paragraphs=extract_paragraphs(raw)
        if len(paragraphs)<4:return None
    except httpx.HTTPError:return None
    licenses=sorted(set(re.findall(r'https?://creativecommons.org/licenses/[^"\s<>]+',raw.decode('utf-8',errors='replace'))))
    CACHE.mkdir(parents=True,exist_ok=True)
    temporary=CACHE/(topic+'.download.tmp');temporary.write_bytes(raw)
    storage.atomic_replace(temporary,CACHE/(topic+'.html'))
    storage.write_json(CACHE/(topic+'.json'),dict(title=CATALOG[topic]['title'],url=CATALOG[topic]['url'],
        license='; '.join(licenses) or CATALOG[topic]['license']+'; see publisher page',
        retrieved_at=datetime.now(timezone.utc).isoformat(),sha256=hashlib.sha256(raw).hexdigest(),paragraphs=paragraphs))
    return load_evidence(topic)

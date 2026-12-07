"""Real local language controls, including the rejected KK lecture batch.

Hand-labelled text controls, not ASR or scientific acceptance. Run with server stopped.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.pop('SSLKEYLOGFILE', None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import settings
from app import storage
from app.services import llm
from app.services.languages import verify_deck_language


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--job-id',default='52bf729a-83f1-4b65-90cf-47ddcfae35d0')
    parser.add_argument('--model',help='Compare an already installed local verifier without changing persistent settings')
    parser.add_argument('--output',type=Path,default=Path('data/quality/v8/language-controls'))
    args=parser.parse_args()
    with httpx.Client(trust_env=False,timeout=3) as client:
        try:client.get(f'http://127.0.0.1:{settings.port}/api/health')
        except httpx.ConnectError:pass
        else:raise RuntimeError('Stop the LectureFlow server before standalone inference')
    if args.model:settings.verification_model=args.model
    records=[]
    saved=storage.folder(args.job_id)/'language-report.json'
    for path in (storage.folder(args.job_id)/'llm-audit').glob('*.json'):
        value=json.loads(path.read_text(encoding='utf-8'))
        if value.get('schema')!='LanguageDecisions':continue
        prompt=value['messages'][1]['content']
        records.extend(json.loads(prompt[prompt.index('[{"slide_index"'):]))
    # Original audit can contain multiple runs; latest text per stable page index.
    if saved.is_file():records=json.loads(saved.read_text(encoding='utf-8'))['records']
    records=sorted({r['slide_index']:r for r in records}.values(),key=lambda r:r['slide_index'])
    if not records:raise ValueError('No saved real language input found')
    controls=[('real_kk', 'kk',[r['text'] for r in records],True),
        ('ru_rejected_as_kk','kk',['Матрица состоит из строк и столбцов. Их количество определяет размер матрицы.'],False),
        ('en_rejected_as_kk','kk',['A matrix contains rows and columns. Its dimensions give their respective counts.'],False),
        ('mixed_rejected_as_kk','kk',['Матрицаның өлшемдері жолдар мен бағандар санына байланысты. Размер матрицы определяется количеством строк и столбцов.'],False),
        ('ru_accepted','ru',['Матрица состоит из строк и столбцов. Их количество определяет размер матрицы.'],True),
        ('en_accepted','en',['A matrix contains rows and columns. Its dimensions give their respective counts.'],True)]
    args.output.mkdir(parents=True,exist_ok=True)
    rows=[];started=time.perf_counter()
    with llm.model_session():
        for name,language,texts,expected in controls:
            directory=args.output/name;directory.mkdir(exist_ok=True)
            token=llm.AUDIT_DIRECTORY.set(directory)
            deck=SimpleNamespace(language=language,lecture_title='',keywords=[],slides=[
                SimpleNamespace(title=text,summary='',bullets=[],teaching=None,layout='explanation') for text in texts])
            try:
                report=verify_deck_language(deck);accepted=True;error=''
            except ValueError as exc:
                report=None;accepted=False;error=str(exc)
            finally:llm.AUDIT_DIRECTORY.reset(token)
            rows.append(dict(name=name,expected_accepted=expected,accepted=accepted,
                passed=accepted==expected,error=error,report=report))
    report=dict(model=settings.verification_model,seconds=round(time.perf_counter()-started,3),
        passed=all(r['passed'] for r in rows),controls=rows,
        limitation='Language identification controls only; no ASR or scientific acceptance')
    storage.write_json(args.output/'report.json',report)
    print(json.dumps(report,ensure_ascii=True))
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

"""Actual local Qwen validation controls; hand-labelled text, NOT an ASR test.

Run with the LectureFlow worker stopped so ASR and LLM cannot overlap.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services.content import evidence_guard
from app.services import llm
from app.config import settings
from app.models.claims import AtomicClaim
from app.services.claim_translation import translate_claims
from app.services.numeric_evidence import equivalent_ordinal_label
import httpx


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('data/quality/validation-fix/real-qwen.json'));args=parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    # A standalone diagnostic must not compete with the application's queue.
    try:
        with httpx.Client(trust_env=False,timeout=3) as client:
            response=client.get(f'http://127.0.0.1:{settings.port}/api/health')
    except httpx.ConnectError:
        pass
    else:
        raise RuntimeError('Stop the LectureFlow server before this standalone diagnostic')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    ru='Первое число – это количество строк, второе число – количество столбцов.'
    kk='Бірінші сан - бұл қатарлар саны, екінші сан - бұл бағаналар саны.'
    controls=[('ru_kk',ru,kk,True),('kk_ru',kk,ru,True),
        ('ru_en',ru,'The first number is the number of rows, the second number is the number of columns.',True),
        ('first','Первое число','Бірінші сан',True),('second','Второе число','Екінші сан',True),
        ('invented','Матрица представляет таблицу чисел.','Матрицада 999 элемент бар.',False),
        ('changed','Матрица содержит 2 строки.','Матрицада 3 жол бар.',False),
        ('formula','A+B=C','A-B=C',False),
        ('swapped_roles',ru,'Бірінші сан бағандар саны, екінші сан жолдар саны.',False)]
    rows=[];pending=[];started=time.perf_counter()
    for i,(name,source,text,expected) in enumerate(controls):
        row=dict(name=name,source=source,claim=text,expected_supported=expected)
        try:
            evidence_guard(text,source);pending.append(dict(item_id=i,claim=text,evidence=[source]))
            row['deterministic']='passed'
            row['semantic_method']='closed ordinal label grammar; no model verdict required' if equivalent_ordinal_label(text,source) else 'local Qwen'
        except ValueError as exc:
            row.update(deterministic='rejected',reason=str(exc),supported=False,semantic_method='deterministic rejection')
        rows.append(row)
    token=llm.AUDIT_DIRECTORY.set(args.output.parent)
    try:
        with llm.model_session():
            review=llm.review_claims(pending,'Check faithful multilingual meaning. Ordinal labels first/бірінші/первое and second/екінші/второе are equivalent. Row/column roles must not be swapped.',scientific=True)
            issues={item.item_id:item.reason for item in review.issues}
            for item in pending:
                i=item['item_id'];rows[i].update(supported=i not in issues,semantic_reason=issues.get(i,'supported by own source'))
            original=AtomicClaim(id=0,text=ru,topic='Размер матрицы',kind='definition',source_ids=[0],source_timestamps=[0],source_quotes=[ru])
            translated,audit=translate_claims({0:original},'kk')
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
    report=dict(model=settings.ollama_model,verifier=settings.verification_model,seconds=round(time.perf_counter()-started,3),
        controls=rows,actual_translation=translated,translation_audit=audit,
        passed=all(r['supported']==r['expected_supported'] for r in rows) and 0 in translated,
        scope='Local Qwen on full text controls plus closed-grammar ordinal labels; not real ASR or full scientific acceptance')
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()

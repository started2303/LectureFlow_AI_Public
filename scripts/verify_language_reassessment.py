"""Actual local language controls; synthetic texts are not ASR evidence."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.services import languages,llm


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',default='')
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    args.report.parent.mkdir(parents=True,exist_ok=True)
    llm.AUDIT_DIRECTORY.set(args.report.parent)
    llm.settings.language_verification_model=args.model
    controls=[
        ('kk','Дәрістегі есеп: хабарда 20 символ, алфавитте 64 символ бар. Тұрақты ұзындықты кодта бір символға 6 бит қажет. Хабар көлемі 20 × 6 = 120 бит.'),
        ('ru','Размер сообщения равен двадцати символам. Алфавит содержит 64 символа. Для кодирования одного символа нужно 6 бит.'),
        ('en','The message has twenty symbols. Each symbol needs six bits in this fixed length code.'),
        ('mixed','Хабарда жиырма символ бар. Размер сообщения рассчитывается по числу символов и длине кода.'),
    ]
    results=[]
    with llm.model_session():
        for expected,text in controls:
            record=dict(expected=expected,text=text)
            try:
                actual=languages.reassess_language({'text':text})
                record.update(actual=actual.model_dump(),passed=actual.language==expected)
            except ValueError as exc:record.update(error=str(exc),passed=False)
            results.append(record)
            storage.write_json(args.report,dict(model=args.model or llm.settings.verification_model,
                controls=results,passed=all(r['passed'] for r in results),scope='Synthetic language controls, not ASR or full translation quality'))
            print(json.dumps(record,ensure_ascii=True),flush=True)
    return 0 if all(r['passed'] for r in results) else 1


if __name__=='__main__':raise SystemExit(main())

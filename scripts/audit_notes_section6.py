"""Offline, read-only audit and a needs_review proposal for pass-11 section 6.

The proposal is written to a separate report, never to runtime checkpoints.
"""
import argparse
import json
from pathlib import Path
import socket
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.models.schemas import Transcript
from app.services import academic_notes as n


def proposal():
    return n.NotesSection(title='Умножение матриц',paragraphs=[
        dict(text='Для второго элемента первого столбца результата выбирают вторую строку первой матрицы и первый столбец второй матрицы. '
            'Первый элемент этой строки умножают на первый элемент этого столбца, второй элемент строки — на второй элемент столбца. '
            'Полученные произведения складывают.',source_ids=[52,53,54,55]),
        dict(text='Для второго элемента первой строки результата берут второй столбец второй матрицы, '
            'умножают соответствующие элементы и складывают полученные произведения.',source_ids=[56,57]),
        dict(text='Для второго элемента второго столбца результата используют вторую строку первой матрицы и второй столбец второй матрицы: '
            'складывают произведения соответствующих элементов.',source_ids=[58,59])])


def audit(directory,checkpoint):
    raw=json.loads((directory/'result.json').read_text(encoding='utf8'))
    t=Transcript.model_validate(raw['transcript'])
    saved=json.loads(checkpoint.read_text(encoding='utf8'))
    if saved['sha256']!=n.digest(saved['payload']):raise ValueError('Checkpoint checksum mismatch')
    value=n.NotesSection.model_validate(saved['payload']);results=[]
    for paragraph in value.paragraphs:
        try:
            n.validate_section(value.model_copy(update={'paragraphs':[paragraph]}),
                {i:t.segments[i].text for i in paragraph.source_ids},t.language)
            result=dict(deterministic_guard='passed')
        except ValueError as exc:result=dict(deterministic_guard='rejected',reason=str(exc))
        results.append(dict(**paragraph.model_dump(),**result))
    # A reference-only change removes the deterministic veto, but still leaves
    # an omitted product. Report this distinction rather than certify it.
    rebound=value.model_copy(deep=True);rebound.paragraphs[0].source_ids=[49,50,51]
    n.validate_section(rebound.model_copy(update={'paragraphs':rebound.paragraphs[:1]}),
        {i:t.segments[i].text for i in [49,50,51]},t.language)
    proposed=proposal()
    n.validate_section(proposed,{i:t.segments[i].text for i in range(52,60)},t.language)
    return dict(status='needs_review',checkpoint=str(checkpoint),source_quotes={str(i):t.segments[i].text for i in range(47,65)},
        original_paragraphs=results,reference_only_test='passes numeric guard for [49,50,51]; incomplete as a standalone explanation (first product is in 48)',
        proposal=proposed.model_dump(),proposal_guard='passed',
        required_review='Independent source grounding, scientific clarity and complete coverage remain required before acceptance.',
        formulas=dict(C11='A11*B11 + A12*B21',C21='A21*B11 + A22*B21',C12='A11*B12 + A12*B22',C22='A21*B12 + A22*B22'),
        limitation='Symbolic product formulas explain index order; they are not literal equations quoted from the lecture. No numeric matrix entries reconstructed from video.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_dir',type=Path);parser.add_argument('checkpoint',type=Path);parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    def blocked(*a,**k):raise AssertionError('Network forbidden during section audit')
    socket.socket.connect=blocked
    report=audit(args.job_dir,args.checkpoint)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print('Original guards:',[r['deterministic_guard'] for r in report['original_paragraphs']])
    print('Proposal:',report['proposal_guard'],report['status'])

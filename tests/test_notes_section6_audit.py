"""Deterministic index checks and optional private saved-data audit. No inference."""
import json
from pathlib import Path
import pytest
from sympy import Matrix,symbols
from scripts.audit_notes_section6 import audit,proposal
from app.services import academic_notes as n


def test_product_index_order_and_reject_transposed_factors():
    a11,a12,a21,a22,b11,b12,b13,b21,b22,b23=symbols('a11 a12 a21 a22 b11 b12 b13 b21 b22 b23')
    product=Matrix([[a11,a12],[a21,a22]])*Matrix([[b11,b12,b13],[b21,b22,b23]])
    assert product[0,0]==a11*b11+a12*b21
    assert product[1,0]==a21*b11+a22*b21
    assert product[0,1]==a11*b12+a12*b22
    assert product[1,1]==a21*b12+a22*b22
    assert product[1,0]!=a12*b11+a22*b21  # A12 is the wrong row.
    assert product[1,1]!=a21*b21+a22*b22  # B21 is the wrong column.
    assert product[1,0]!=a22*b21         # The first product must survive.


def test_saved_section6_revision_keeps_each_result_position_and_review_status():
    root=Path(__file__).resolve().parents[1]
    directory=root/'data/quality/v163-pass11-rerun/e2e-data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    revision=root/'data/quality/v163-section6-revision-20261106-v2'
    if not (directory/'result.json').is_file() or not (revision/'notes-revision.json').is_file():
        pytest.skip('Private local lecture and revision are unavailable')
    original=json.loads((directory/'result.json').read_text(encoding='utf8'))
    segments=original['transcript']['segments']
    assert all(not segments[i].get('needs_review') for i in range(47,60))
    assert [round(segments[i]['start'],2) for i in (47,52,53,56,58,59)]==[
        231.95,258.09,269.67,285.65,304.31,313.01]
    assert 'первую строку' in segments[47]['text']
    assert 'первый элемент' in segments[48]['text']
    assert 'вторую строку' in segments[52]['text']
    assert 'второй столбец' in segments[56]['text']
    assert 'вторую строку' in segments[58]['text']

    saved=json.loads((revision/'notes-revision.json').read_text(encoding='utf8'))
    manifest=json.loads((revision/'revision-manifest.json').read_text(encoding='utf8'))
    assert saved['notes_quality']=='needs_review'
    assert saved['pending_revision']['verified'] is False
    assert manifest['verified'] is False
    section=next(s for s in saved['sections'] if s.get('revision_id'))
    assert section['paragraph_source_ids']==[[52,53,54,55],[56,57],[58,59]]
    # The preceding accepted paragraph has only the second product and its sum;
    # source 48 must remain in the later coverage audit, never silently credited.
    earlier=[s for s in original['notes']['sections'] if s.get('origin')=='lecture'
             and [49,50,51] in s.get('paragraph_source_ids',[])]
    assert len(earlier)==1
    assert 48 not in {i for ids in earlier[0]['paragraph_source_ids'] for i in ids}


def test_saved_section6_does_not_become_verified_by_reference_rebinding():
    root=Path(__file__).resolve().parents[1]
    directory=root/'data/quality/v163-pass11-rerun/e2e-data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    report_path=root/'.backups/v163-budget-recovery-20261106/migration-applied.json'
    if not directory.exists() or not report_path.exists():pytest.skip('Private local audit is not distributed')
    entry=next(e for e in json.loads(report_path.read_text(encoding='utf8'))['entries'] if e['section']==6)
    report=audit(directory,directory/'notes-checkpoints'/entry['target'])
    assert [r['deterministic_guard'] for r in report['original_paragraphs']]==['rejected','passed','passed','passed']
    assert "['1', '2']" in report['original_paragraphs'][0]['reason']
    assert report['status']=='needs_review' and report['proposal_guard']=='passed'
    assert proposal().paragraphs[0].source_ids==[52,53,54,55]
    # Extra values remain vetoed even in the proposed draft.
    value=proposal();value.paragraphs[0].text+=' Числовой результат равен 999.'
    with pytest.raises(ValueError):n.validate_section(value,{int(i):text for i,text in report['source_quotes'].items()},'ru')

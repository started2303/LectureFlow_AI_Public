"""Regressions for pass 3 audit defects 7 (false coverage), 8 (unconfirmed
existing paragraphs) and 10 (notes.docx archive). Real lecture sentences."""
import hashlib
import json
from zipfile import ZipFile

import pytest

from app.models.content import EducationalContent, VerifiedLecture
from app.services import notes_coverage, study
from app.services.notes_coverage import Covered, PassageCoverage, material_guard, retain_covered_material, unconfirmed_paragraphs
from test_notes_automation import notes_for, passing, transcript

S21 = ('То же самое касается умножения: произведение двух матриц можно сначала перемножить, а потом транспонировать, '
       'или сначала транспонировать каждую матрицу, а потом перемножить.')


# ---- Defect 7 -------------------------------------------------------------
@pytest.mark.parametrize('source,witness', [
    ('В этой матрице у нас будет n строк и m столбцов.', 'Матрицу можно умножить на число.'),
    ('А такие матрицы умножать нельзя.', 'Такие матрицы перемножают по правилу строка на столбец.'),
    ('И складываются матрицы только одинаковых размеров.', 'Матрицы складываются поэлементно.'),
    ('Если исходную матрицу обозначить как A, то транспонированная матрица обозначается как A с индексом t.',
     'Транспонированная матрица обозначается специальным образом.'),
])
def test_generic_sentence_cannot_cover_symbols_or_conditions(source, witness):
    with pytest.raises(ValueError):
        material_guard(source, witness)


@pytest.mark.parametrize('source,witness', [
    ('В этой матрице у нас будет n строк и m столбцов.', 'Матрица имеет n строк и m столбцов, её размер n на m.'),
    ('А такие матрицы умножать нельзя.', 'После перестановки такие матрицы перемножить не получится.'),
    ('И складываются матрицы только одинаковых размеров.', 'Складывать можно лишь матрицы одинакового размера.'),
    ('Также можно выносить число λ за скобки.', 'Число лямбда можно выносить за скобки.'),
    ('Если транспонировать два раза одну и ту же матрицу, то получим исходную матрицу.',
     'Двукратное транспонирование возвращает исходную матрицу.'),
])
def test_faithful_coverage_still_passes(source, witness):
    material_guard(source, witness)


def test_false_covered_link_becomes_unresolved_not_dropped():
    item = Covered(kind='definition', kinds=['definition'], source_ids=[14], source_quote='В этой матрице у нас будет n строк и m столбцов.',
                   source_unit_id='14:0', notes_quote='Матрицу можно умножить на число.', note_id=0, note_span_id=0)
    value = PassageCoverage(audit_reasoning='fixture', covered=[item], noneducational_source_ids=[], missing=[], unresolved=[],
                            invalid=[], verdict='substantive')
    value = retain_covered_material(value)
    assert value.covered == [] and value.verdict == 'incomplete'
    assert value.unresolved[0].source_ids == [14] and 'symbols' in value.unresolved[0].explanation


# ---- Defect 8 -------------------------------------------------------------
def _notes_with(text):
    t = transcript(['A finite alphabet has distinct symbols.',
                    'Также мы можем сначала сложить две матрицы, потом транспонировать. То же самое касается относительно умножения.'])
    notes, c, e = notes_for(t, ['A finite alphabet has distinct symbols.', text])
    return t, notes, c, e


def test_existing_proven_error_is_flagged_and_kept():
    _, notes, _, _ = _notes_with(S21)
    flagged = unconfirmed_paragraphs(notes)
    assert [(f['section'], f['paragraph']) for f in flagged] == [(1, 0)] and 'Proven mathematical error' in flagged[0]['reason']
    assert unconfirmed_paragraphs(notes, {notes_coverage._normal('A finite alphabet has  distinct symbols.'): 'critic reason'})[0]['paragraph'] == 0


def test_passing_coverage_cannot_issue_notes_with_an_unconfirmed_paragraph(monkeypatch, tmp_path):
    t, notes, c, e = _notes_with(S21)
    monkeypatch.setattr(notes_coverage, 'audit', lambda *a, **k: passing())
    result = notes_coverage.complete(notes, c, t, e, tmp_path, rounds=1, model_identity='fixture')
    assert result['notes_quality'] == 'needs_review'
    assert result['sections'][1]['text'] == [S21]  # content kept for review, never deleted
    assert result['unconfirmed_paragraphs'][0]['source_ids'] == [1]
    assert result['coverage']['review_reasons'][-1]['kind'] == 'unconfirmed_paragraph'


# ---- Defect 10 ------------------------------------------------------------
def _docx_value(title):
    return dict(title=title, language='ru', scope='Тест', sections=[dict(title='Раздел', origin='lecture', text=['Матрица — таблица.'],
            paragraph_source_ids=[[0]], source_excerpts=['Матрица — таблица.'], source_timestamps=[0.0], citations=[], formula='',
            matrix=[], result_matrix=[])])


def test_previous_docx_is_archived_with_integrity_before_overwrite(tmp_path, monkeypatch):
    import time
    import zipfile
    from types import SimpleNamespace

    clock = SimpleNamespace(time=lambda: 1760000000, localtime=time.localtime)
    monkeypatch.setattr(zipfile, 'time', clock)
    path = tmp_path / 'notes.docx'
    study.write_docx(_docx_value('Первый'), path)
    first = path.read_bytes()
    clock.time = lambda: 1760000004
    study.write_docx(_docx_value('Первый'), path)  # identical content: no archive copy
    assert path.read_bytes() == first
    assert not (tmp_path / 'notes-archive').exists()
    study.write_docx(_docx_value('Второй'), path)
    archived = list((tmp_path / 'notes-archive').glob('notes-*.docx'))
    manifest = [json.loads(line) for line in (tmp_path / 'notes-archive' / 'manifest.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(archived) == 1 and archived[0].read_bytes() == first
    assert manifest[0]['sha256'] == hashlib.sha256(first).hexdigest() == hashlib.sha256(archived[0].read_bytes()).hexdigest()
    assert manifest[0]['sha256'][:12] in archived[0].name
    with ZipFile(path) as package:
        assert 'Второй' in package.read('word/document.xml').decode()


def test_failed_archive_keeps_the_previous_notes(tmp_path, monkeypatch):
    path = tmp_path / 'notes.docx'
    study.write_docx(_docx_value('Первый'), path)
    before = path.read_bytes()
    monkeypatch.setattr(study, 'archive_previous', lambda *a: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError):
        study.write_docx(_docx_value('Второй'), path)
    assert path.read_bytes() == before and not list(tmp_path.glob('*.tmp.docx'))

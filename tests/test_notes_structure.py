"""Deterministic export must keep the scientific record and every unique claim."""
import copy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.models.schemas import Transcript
from app.services import notes_structure, study
from scripts.structure_saved_notes import create, metrics


ROOT = Path(__file__).resolve().parents[1]
REVISION = ROOT/'data/quality/v163-section6-revision'


def section(title, text, ids, origin='lecture', status=None):
    value = dict(title=title,origin=origin,text=[text],paragraph_source_ids=[ids],
                 source_timestamps=[float(i*5) for i in ids],source_excerpts=[f'Segment {i}' for i in ids],
                 citations=[],formula='',matrix=[],result_matrix=[])
    if status:value['review_status'] = status
    return value


def fixture():
    return dict(origin='deep_academic_notes',title='Example',language='en',scope='Source-bound notes',
                notes_quality='needs_review',draft=True,sections=[
                    section('Matrix size','Row index is first. Column index is second. A₁₂ is in row 1, column 2.',[1,2]),
                    section('Matrix indices','Row index is first. Column index is second. A₂₁ is in row 2, column 1.',[1,2,3]),
                    section('Needs review','Review quotation: «A₁₂ is in row 1.»',[4],origin='source_note'),
                    section('Needs review','Review quotation: «A₁₂ is in row 1. A₂₁ is in row 2.»',[4,5],origin='source_note')])


def test_exact_repeats_merge_but_unique_indices_and_times_remain():
    original = fixture(); snapshot = copy.deepcopy(original)
    view, audit = notes_structure.structure(original)
    assert original == snapshot
    assert len(view['sections']) == 2
    assert len(audit['omitted_sentences']) == 2
    lecture = view['sections'][0]
    assert 'A₁₂ is in row 1, column 2.' in lecture['text'][0]
    assert 'A₂₁ is in row 2, column 1.' in lecture['text'][1]
    assert lecture['paragraph_source_ids'][0] == [1,2,3]
    assert lecture['paragraph_source_timestamps'][0] == [5.0,10.0,15.0]
    warning = view['sections'][1]
    assert len(warning['text']) == 1 and 'A₂₁ is in row 2.' in warning['text'][0]
    assert warning['paragraph_source_ids'] == [[4,5]]
    assert warning['paragraph_source_timestamps'] == [[20.0,25.0]]


def test_pending_prose_is_never_deduplicated_into_accepted_prose():
    value = fixture()
    value['sections'] = [section('A','A₁₂ is in row 1, column 2.',[1,2]),
                         section('B','A₁₂ is in row 1, column 2.',[1,2],status='needs_review')]
    view, audit = notes_structure.structure(value)
    assert len(view['sections']) == 2
    assert view['sections'][1]['review_status'] == 'needs_review'
    assert audit['omitted_sentences'] == []


def test_noncontained_warnings_and_different_reasons_stay_visible():
    value = fixture()
    value['sections'] = [section('Needs review','Review quotation: «A₁₂»',[1],origin='source_note'),
                         section('Needs review','Review quotation: «A₂₁»',[2],origin='source_note'),
                         section('Needs review','Different reason: «A₁₂»',[1],origin='source_note')]
    view, audit = notes_structure.structure(value)
    assert len(view['sections']) == 1
    assert view['sections'][0]['text'] == [s['text'][0] for s in value['sections']]
    assert audit['grouped_warnings'] == []


def test_structured_docx_copy_is_marked_and_has_paragraph_sources(tmp_path):
    value = fixture()
    path = tmp_path/'notes.docx'
    audit = notes_structure.export_docx(value,path)
    assert len(audit['omitted_sentences']) == 2
    assert study.draft_label_present(path,'DRAFT · NOT VERIFIED · needs_review')
    with ZipFile(path) as package:
        text = package.read('word/document.xml').decode('utf8')
    assert 'Source IDs: 1, 2, 3' in text
    assert value['sections'][0]['text'][0].startswith('Row index is first')


def test_saved_revision_keeps_all_claims_references_and_section_six():
    if not (REVISION/'notes-revision.json').is_file():
        pytest.skip('Saved section 6 revision is not included in this checkout')
    original = json.loads((REVISION/'notes-revision.json').read_text(encoding='utf8'))
    result = json.loads((REVISION/'run/result.json').read_text(encoding='utf8'))
    transcript = Transcript.model_validate(result['transcript'])
    view, audit = notes_structure.structure(original)
    before = {notes_structure.identical(part) for s in original['sections'] if s['origin']=='lecture'
              for text in s['text'] for part in notes_structure.sentences(text)}
    after = {notes_structure.identical(part) for s in view['sections'] if s['origin']=='lecture'
             for text in s['text'] for part in notes_structure.sentences(text)}
    assert before == after  # No unique assertion or index is lost or added.
    assert metrics(original)['source_ids'] == metrics(view)['source_ids']
    assert len(audit['omitted_sentences']) == 15
    for s in view['sections']:
        if s['origin'] == 'supplement':continue
        for ids, times in zip(s['paragraph_source_ids'],s['paragraph_source_timestamps']):
            assert times == [transcript.segments[i].start for i in ids]
    sixth = next(s for s in view['sections'] if s.get('review_status') == 'needs_review')
    assert sixth['title'] == 'Умножение матриц'
    assert sixth['paragraph_source_ids'] == [[52,53,54,55],[56,57],[58,59]]
    assert len(sixth['text']) == 3
    assert [(s['formula'],s['matrix'],s['result_matrix']) for s in view['sections'] if s['origin']=='supplement'] == [
        (s['formula'],s['matrix'],s['result_matrix']) for s in original['sections'] if s['origin']=='supplement']
    assert all(not s['formula'] for s in view['sections'] if s['origin']=='lecture')
    assert view['notes_quality'] == 'needs_review' and view['draft']


def test_offline_export_is_separate_and_draft_labelled(tmp_path):
    if not (REVISION/'notes-revision.json').is_file():
        pytest.skip('Saved section 6 revision is not included in this checkout')
    saved = REVISION/'notes-revision.json'
    before = saved.read_bytes()
    output = tmp_path/'structured'
    report = create(REVISION/'run',saved,output)
    assert saved.read_bytes() == before
    assert report['before']['source_ids'] == report['after']['source_ids']
    assert report['before']['lecture_characters'] > report['after']['lecture_characters']
    assert report['status'] == 'needs_review' and not report['verified']
    with ZipFile(output/'structured-notes.docx') as package:
        text = package.read('word/document.xml').decode('utf8')
    assert 'DRAFT · NOT VERIFIED · needs_review' in text
    assert 'Source IDs: 52, 53, 54, 55' in text
    assert 'needs_review' in text
    with pytest.raises(FileExistsError):
        create(REVISION/'run',saved,output)

import json

import pytest

from app.models.claims import ClaimAssignments
from app.services import jobs
from app.presentation_status import presentation_ready


@pytest.mark.parametrize('group_sizes,heading_count',[
    ([6,2,6,1,4,3,2],5),
    ([6,9,4,3,2],4),
    ([6,9,4,3,2],4),
])
def test_saved_numeric_group_shape_exposes_missing_heading(group_sizes,heading_count):
    # The saved Qwen attempts used two independent maps. Each omitted at
    # least one heading even though every supplied claim had an assignment.
    groups=[group for group,size in enumerate(group_sizes) for _ in range(size)]
    assert len(groups)==24
    value=ClaimAssignments(lecture_title='Matrix lecture',
        assignments={str(i):group for i,group in enumerate(groups)},
        headings={str(i):'Matrix topic' for i in range(heading_count)})
    with pytest.raises(ValueError,match='Each assigned group requires its own heading'):
        value.to_plan()


def test_resume_reuses_only_identical_checked_notes(monkeypatch,tmp_path):
    notes={'origin':'deep_academic_notes','notes_quality':'needs_review',
           'coverage':{'status':'needs_review','technical_failures':[]},'sections':[{'text':['source fact']}]}
    (tmp_path/'academic-notes.json').write_text(json.dumps(notes),encoding='utf-8')
    (tmp_path/'notes-coverage-report.json').write_text(json.dumps(notes['coverage']),encoding='utf-8')
    checked=[]
    monkeypatch.setattr('app.services.academic_notes.validate_saved',lambda *args:checked.append(args))
    assert jobs.load_saved_notes(tmp_path,notes,'content','transcript','education')==notes
    assert len(checked)==1
    with pytest.raises(ValueError,match='differ'):
        jobs.load_saved_notes(tmp_path,{**notes,'sections':[]},'content','transcript','education')
    bad={**notes['coverage'],'technical_failures':[{'reason':'model unavailable'}]}
    (tmp_path/'notes-coverage-report.json').write_text(json.dumps(bad),encoding='utf-8')
    with pytest.raises(ValueError,match='differ'):
        jobs.load_saved_notes(tmp_path,notes,'content','transcript','education')
    assert len(checked)==1


def test_saved_notes_under_review_never_unlock_verified_export():
    assert not presentation_ready({'deck':{'language':'en','slides':[]},'slides_stale':False,
        'notes':{'notes_quality':'needs_review'},
        'quality':{'status':'passed','content_engine':'atomic-v1',
                   'language_report':{'status':'passed','requested':'en'}}})

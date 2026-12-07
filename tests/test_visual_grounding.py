"""A saved image is never a scientific claim without exact binding and consent."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from app.models.content import VerifiedLecture
from app.models.schemas import Transcript
from app.services.visual_grounding import assess_visual_claim,assess_audience_exclusion,digest
from scripts.content_review import CHECKLIST,PREVIOUS_DECISIONS,OUTPUT,SOURCE_JOB,file_hash


@pytest.fixture
def sample(tmp_path):
    video=tmp_path/'video.mp4';video.write_bytes(b'local source video fixture')
    frame=tmp_path/'frame.jpg';frame.write_bytes(b'visual frame fixture')
    transcript=Transcript.model_validate(dict(language='ru',device='fixture',model='fixture',
        segments=[dict(start=10.0,end=15.0,text='Четвертое и пятое свойства это ассоциативность относительно умножения')]))
    content=VerifiedLecture(language='ru',concepts=[],excluded_segments=[])
    formula='A(BC)=(AB)C'
    witness=dict(decision_id='C27',claim_text=formula,source_id=0,source_timestamp=10.0,
        frame_timestamp=12.0,video_sha256=file_hash(video),frame_sha256=file_hash(frame),
        visual_quote='5) '+formula,visual_span=formula,origin='lecturer_visual',status='needs_review')
    checklist=dict(checklist=[dict(decision_id='C27',source_references=[dict(source_id=0)])])
    decisions=dict(status='recorded_for_review',application_allowed=False,
        source_checklist_sha256='a'*64,reviewer='Human reviewer',
        decisions=[dict(decision_id='C27',choice='needs_review',evidence_confirmed=False)])
    def check(w=witness,d=decisions,c=None,content_value=content):
        return assess_visual_claim(w,transcript,content_value,video,frame,d,checklist,c,
            checklist_sha256='a'*64)
    return witness,decisions,check,video,frame,transcript,content


def test_pending_visual_formula_remains_needs_review(sample):
    _,_,check,*_=sample
    result=check()
    assert result['status']=='needs_review'
    assert 'human confirmation' in result['reason']


def test_exact_human_confirmation_only_reaches_scientific_gate(sample):
    witness,decisions,check,*_=sample
    accepted=deepcopy(decisions)
    accepted['decisions'][0].update(choice='accept',evidence_confirmed=True)
    confirmation=dict(decision_id='C27',witness_sha256=digest(witness),reviewer='Human reviewer',
        evidence_confirmed=True,choice='accept')
    result=check(d=accepted,c=confirmation)
    assert result['status']=='grounded_pending_scientific'
    assert result['source_id']==0 and result['source_timestamp']==10.0
    assert result['video_sha256']==witness['video_sha256']
    assert result['frame_sha256']==witness['frame_sha256']
    assert 'existing_numeric_guard' in result['checks']
    assert 'scientific critic' in result['limitation']


@pytest.mark.parametrize('change,reason',[
    (lambda w:w.update(source_timestamp=11.0),'exact source segment'),
    (lambda w:w.update(frame_timestamp=15.0),'exact source segment'),
    (lambda w:w.update(frame_sha256='0'*64),'SHA-256'),
    (lambda w:w.update(video_sha256='0'*64),'SHA-256'),
    (lambda w:w.update(visual_span='A(BC)=(AC)B'),'human-transcribed'),
    (lambda w:w.update(claim_text='A(BC)=(AC)B'),'Claim formula differs'),
    (lambda w:w.update(source_id=1),'Unknown visual source ID'),
])
def test_wrong_source_time_hash_or_formula_cannot_bind(sample,change,reason):
    witness,_,check,*_=sample
    changed=deepcopy(witness);change(changed)
    with pytest.raises(ValueError,match=reason):check(w=changed)


def test_unconfirmed_numeric_or_wrong_visual_fact_stays_review(sample):
    witness,_,check,*_=sample
    wrong=deepcopy(witness)
    wrong.update(claim_text='Первому и второму сомножителю соответствует три числа.')
    result=check(w=wrong)
    assert result['status']=='needs_review'
    assert 'unsupported numbers' in result['reason']


def test_teacher_transpose_error_is_vetoed_even_with_human_confirmation(sample):
    witness,decisions,check,*_=sample
    wrong=deepcopy(witness)
    wrong.update(claim_text="(AB)'=A'B'",visual_quote="11) (AB)'=A'B'",visual_span="(AB)'=A'B'")
    accepted=deepcopy(decisions)
    accepted['decisions'][0].update(choice='accept',evidence_confirmed=True)
    confirmation=dict(decision_id='C27',witness_sha256=digest(wrong),reviewer='Human reviewer',
        evidence_confirmed=True,choice='accept')
    result=check(w=wrong,d=accepted,c=confirmation)
    assert result['status']=='needs_review'
    assert 'source inaccuracy' in result['reason']
    correction=deepcopy(wrong)
    correction['claim_text']='(AB)^T=B^TA^T'
    with pytest.raises(ValueError,match='Claim formula differs'):
        check(w=correction,d=accepted,c=confirmation)


def test_human_confirmation_of_different_bytes_is_rejected(sample):
    witness,decisions,check,*_=sample
    accepted=deepcopy(decisions)
    accepted['decisions'][0].update(choice='accept',evidence_confirmed=True)
    confirmation=dict(decision_id='C27',witness_sha256='f'*64,reviewer='Human reviewer',
        evidence_confirmed=True,choice='accept')
    with pytest.raises(ValueError,match='exact witness'):
        check(d=accepted,c=confirmation)


def test_saved_c27_frame_stays_pending_without_changing_user_decision():
    result=json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    checklist=json.loads(CHECKLIST.read_text(encoding='utf-8'))
    decisions=json.loads(PREVIOUS_DECISIONS.read_text(encoding='utf-8'))
    frame=OUTPUT/'temporal-frames/source-85.jpg'
    video=SOURCE_JOB/'input.mp4'
    witness=dict(decision_id='C27',claim_text='A(BC)=(AB)C',source_id=85,
        source_timestamp=418.38,frame_timestamp=420.71,
        video_sha256=file_hash(video),frame_sha256=file_hash(frame),
        visual_quote='5) A(BC)=(AB)C',visual_span='A(BC)=(AB)C',
        origin='lecturer_visual',status='needs_review')
    pending=assess_visual_claim(witness,result['transcript'],result['notes_source_content'],
        video,frame,decisions,checklist,checklist_sha256=file_hash(CHECKLIST))
    assert pending['status']=='needs_review'
    assert decisions['decisions'][2]['choice']=='needs_review'


def test_incorrect_visual_matrix_arithmetic_cannot_pass_with_confirmation(sample):
    witness,decisions,check,*_=sample
    wrong=deepcopy(witness)
    wrong['claim_text']='[[3,1]]+[[-4,3]]=[[1,4]]'
    wrong['visual_quote']=wrong['claim_text']
    wrong['visual_span']=wrong['claim_text']
    accepted=deepcopy(decisions)
    accepted['decisions'][0].update(choice='accept',evidence_confirmed=True)
    confirmation=dict(decision_id='C27',witness_sha256=digest(wrong),reviewer='Human reviewer',
        evidence_confirmed=True,choice='accept')
    result=check(w=wrong,d=accepted,c=confirmation)
    assert result['status']=='needs_review'
    assert 'Mathematically incorrect' in result['reason']


def test_confirmed_visual_numbers_reach_scientific_gate_without_weakening_numeric_guard(sample):
    witness,decisions,check,*_=sample
    formula='[[3,1]]+[[-4,3]]=[[-1,4]]'
    visual=deepcopy(witness)
    visual.update(claim_text=formula,visual_quote=formula,visual_span=formula)
    accepted=deepcopy(decisions)
    accepted['decisions'][0].update(choice='accept',evidence_confirmed=True)
    confirmation=dict(decision_id='C27',witness_sha256=digest(visual),reviewer='Human reviewer',
        evidence_confirmed=True,choice='accept')
    grounded=check(w=visual,d=accepted,c=confirmation)
    assert grounded['status']=='grounded_pending_scientific'
    assert grounded['visual_span']==formula
    assert 'existing_numeric_guard' in grounded['checks']


def test_saved_candidates_are_exactly_bound_or_explicitly_blocked():
    data=json.loads((OUTPUT/'visual-bindings.pending-v2.json').read_text(encoding='utf-8'))
    assert data['application_allowed'] is False
    assert {item['candidate_id'] for item in data['candidates']}=={
        'C42-subtraction','C42-addition-unbound','C27-scalar','C27-associative',
        'C28-five-properties','C57-scalar-transpose','C58-lecturer-error'}
    assert all(item['assessment']['status']=='needs_review' for item in data['candidates'])
    addition=next(item for item in data['candidates'] if item['candidate_id']=='C42-addition-unbound')
    assert addition['witness']['source_id']==38
    assert addition['witness']['frame_timestamp']==188.0
    assert 'not listed' in addition['assessment']['reason']
    assert data['independent_correction']['source_quote'] is False
    assert data['audience_phrase']['source_42_units'][0]['status']=='missing'


def test_audience_exclusion_keeps_transcript_and_numeric_coverage_open():
    result=json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    decisions=json.loads(PREVIOUS_DECISIONS.read_text(encoding='utf-8'))
    before=result['transcript']['segments'][42]['text']
    pending=assess_audience_exclusion(result['notes_source_content'],result['transcript'],decisions)
    assert pending['status']=='needs_review'
    accepted=deepcopy(decisions)
    next(row for row in accepted['decisions'] if row['decision_id']=='C24').update(
        choice='accept',evidence_confirmed=True)
    proposed=assess_audience_exclusion(result['notes_source_content'],result['transcript'],accepted)
    assert proposed['status']=='slide_exclusion_pending_coverage'
    assert proposed['source_42_units'][0]['status']=='missing'
    assert result['transcript']['segments'][42]['text']==before

"""Fail-closed binding of a human-transcribed video frame to one source claim.

This produces source evidence for the existing guards. It never accepts a
scientific claim, changes a transcript, or writes a VerifiedLecture.
"""
import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from app.models.content import VerifiedLecture
from app.models.schemas import StrictModel, Transcript
from app.services.academic_guard import validate_assertion
from app.services.content import evidence_guard
from app.services.grounding import source_vocabulary_guard
from app.services.slide_critic import formal_matrix_error


SHA256 = r'^[0-9a-f]{64}$'


class VisualWitness(StrictModel):
    """Proposed frame transcription. Its status is never human confirmation."""
    decision_id: str = Field(min_length=2, max_length=20)
    claim_text: str = Field(min_length=3, max_length=900)
    source_id: int = Field(ge=0)
    source_timestamp: float = Field(ge=0)
    frame_timestamp: float = Field(ge=0)
    video_sha256: str = Field(pattern=SHA256)
    frame_sha256: str = Field(pattern=SHA256)
    visual_quote: str = Field(min_length=3, max_length=1500)
    visual_span: str = Field(min_length=3, max_length=900)
    origin: Literal['lecturer_visual'] = 'lecturer_visual'
    status: Literal['needs_review'] = 'needs_review'


class VisualConfirmation(StrictModel):
    """Separate explicit human attestation to the exact candidate bytes."""
    decision_id: str
    witness_sha256: str = Field(pattern=SHA256)
    reviewer: str = Field(min_length=1, max_length=120)
    evidence_confirmed: Literal[True]
    choice: Literal['accept']


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _formula(text):
    return re.sub(r'\s+','',text).replace('−','-').replace('×','*').replace('·','*')


def _known_false_transpose(text):
    normalized=_formula(text)
    return normalized in {"(AB)'=A'B'",'(AB)^T=A^TB^T','(AB)ᵀ=AᵀBᵀ'}


def _numeric_matrix_error(text):
    """Veto incorrect explicit elementwise matrix arithmetic; other forms defer to critic."""
    match=re.fullmatch(r'\s*(\[\[.*?\]\])\s*([+-])\s*(\[\[.*?\]\])\s*=\s*(\[\[.*?\]\])\s*',text)
    if not match:
        return None
    try:
        left,right,actual=(ast.literal_eval(match.group(i)) for i in (1,3,4))
        matrices=(left,right,actual)
        if any(not isinstance(matrix,list) or not matrix or
               any(not isinstance(row,list) or not row for row in matrix) for matrix in matrices):
            return 'Malformed numeric matrix'
        shape=(len(left),len(left[0]))
        if any(len(matrix)!=shape[0] or any(len(row)!=shape[1] for row in matrix)
               for matrix in matrices):
            return 'Matrix shapes do not match'
        if any(type(value) not in (int,float) for matrix in matrices for row in matrix for value in row):
            return 'Matrix contains a nonnumeric value'
        expected=[[left[i][j]+(right[i][j] if match.group(2)=='+' else -right[i][j])
                   for j in range(shape[1])] for i in range(shape[0])]
    except (SyntaxError,ValueError,TypeError,RecursionError):
        return 'Malformed numeric matrix'
    return None if actual==expected else 'Matrix arithmetic result is incorrect'


def assess_visual_claim(witness, transcript, content, video_path, frame_path,
                        decision_record, approval_checklist, confirmation=None, *, checklist_sha256):
    """Return a grounded-but-unverified binding or an explicit review reason.

    Numeric, formula, vocabulary and scientific-error vetoes run on the
    candidate's own quoted visual span plus its exact cited speech. A frame's
    other equations are never pooled as evidence for this claim.
    """
    candidate=VisualWitness.model_validate(witness)
    transcript=Transcript.model_validate(transcript)
    content=VerifiedLecture.model_validate(content)
    if candidate.source_id>=len(transcript.segments):
        raise ValueError('Unknown visual source ID')
    segment=transcript.segments[candidate.source_id]
    if (segment.needs_review or candidate.source_timestamp!=segment.start or
            not segment.start<=candidate.frame_timestamp<segment.end):
        raise ValueError('Visual frame is outside a reliable exact source segment')
    if any(candidate.source_id in row.source_ids for row in content.review_dispositions+content.draft_gaps):
        return dict(status='needs_review',reason='Source learning unit is still needs_review or draft_unverified',
            decision_id=candidate.decision_id,source_id=candidate.source_id)
    if _file_digest(video_path)!=candidate.video_sha256 or _file_digest(frame_path)!=candidate.frame_sha256:
        raise ValueError('Visual witness video or frame SHA-256 does not match')
    if _formula(candidate.visual_span) not in _formula(candidate.visual_quote):
        raise ValueError('Claim visual span is not in the human-transcribed frame text')
    if '=' in candidate.claim_text and _formula(candidate.claim_text) not in _formula(candidate.visual_span):
        raise ValueError('Claim formula differs from the exact cited visual span')
    if not isinstance(decision_record,dict) or decision_record.get('source_checklist_sha256')!=checklist_sha256:
        raise ValueError('Visual decision is not bound to the current approval checklist')
    checklist_rows=[row for row in approval_checklist.get('checklist',[])
        if row.get('decision_id')==candidate.decision_id]
    if (len(checklist_rows)!=1 or candidate.source_id not in
            {ref['source_id'] for ref in checklist_rows[0]['source_references']}):
        raise ValueError('Visual source ID is not listed for this exact approval decision')
    if decision_record.get('status')!='recorded_for_review' or decision_record.get('application_allowed') is not False:
        raise ValueError('Visual decision record has invalid application status')
    rows=[row for row in decision_record.get('decisions',[])
        if isinstance(row,dict) and row.get('decision_id')==candidate.decision_id]
    if len(rows)!=1:
        raise ValueError('Visual decision ID is missing or duplicated')
    proof=segment.text+' '+candidate.visual_span
    try:
        validate_assertion(candidate.claim_text,proof)
        evidence_guard(candidate.claim_text,proof)
        source_vocabulary_guard(candidate.claim_text,proof)
    except ValueError as exc:
        return dict(status='needs_review',reason='Existing evidence guard rejected visual candidate: '+str(exc),
            decision_id=candidate.decision_id,source_id=candidate.source_id)
    error=formal_matrix_error(candidate.claim_text) or _numeric_matrix_error(candidate.claim_text)
    if error or _known_false_transpose(candidate.claim_text):
        return dict(status='needs_review',reason='Mathematically incorrect lecturer formula; keep as source inaccuracy',
            decision_id=candidate.decision_id,source_id=candidate.source_id)
    row=rows[0]
    if row.get('choice')!='accept' or row.get('evidence_confirmed') is not True or not confirmation:
        return dict(status='needs_review',reason='Exact visual statement and source binding await explicit human confirmation',
            decision_id=candidate.decision_id,source_id=candidate.source_id)
    checked=VisualConfirmation.model_validate(confirmation)
    if (checked.decision_id!=candidate.decision_id or checked.reviewer!=decision_record.get('reviewer') or
            checked.witness_sha256!=digest(candidate.model_dump())):
        raise ValueError('Human visual confirmation does not bind this exact witness')
    return dict(status='grounded_pending_scientific',decision_id=candidate.decision_id,
        claim_text=candidate.claim_text,source_id=candidate.source_id,
        source_timestamp=candidate.source_timestamp,source_quote=segment.text,
        frame_timestamp=candidate.frame_timestamp,video_sha256=candidate.video_sha256,
        frame_sha256=candidate.frame_sha256,visual_span=candidate.visual_span,
        witness_sha256=checked.witness_sha256,confirmation_sha256=digest(checked.model_dump()),
        checks=['exact_source_id','segment_interval','video_sha256','frame_sha256',
            'human_visual_text','existing_numeric_guard','existing_formula_guard',
            'existing_vocabulary_guard','formal_error_veto'],
        limitation='Source-grounded only; independent scientific critic, coverage, editorial, structural and design checks remain required.')


def assess_audience_exclusion(content, transcript, decision_record, *, claim_ids=(24, 25)):
    """Check a proposed slide-only exclusion without changing transcript or coverage.

    Source 42 also has a numerical example. Removing its audience claims must
    never turn that example into a covered learning unit.
    """
    from app.services.lecture_coverage import analyze

    content=VerifiedLecture.model_validate(content)
    transcript=Transcript.model_validate(transcript)
    claims=[claim for claim in content.claims if claim.id in claim_ids]
    if len(claims)!=len(claim_ids) or any(claim.source_ids!=[42] for claim in claims):
        raise ValueError('Audience exclusion claim provenance changed')
    phrase='принцип вам понятен'
    if any(phrase not in claim.text.lower() for claim in claims) or phrase not in transcript.segments[42].text.lower():
        raise ValueError('Audience phrase is not the exact source 42 material')
    rows=[row for row in decision_record.get('decisions',[]) if row.get('decision_id')=='C24']
    if len(rows)!=1:
        raise ValueError('C24 decision is missing or duplicated')
    remaining=content.model_copy(update={'claims':[claim for claim in content.claims if claim.id not in claim_ids]})
    coverage=analyze(remaining,transcript)
    source_42=[unit for unit in coverage['units'] if 42 in unit['source_ids']]
    if any(unit['status']=='covered' for unit in source_42):
        raise ValueError('Source 42 example must not become covered through audience exclusion')
    accepted=rows[0].get('choice')=='accept' and rows[0].get('evidence_confirmed') is True
    return dict(status='slide_exclusion_pending_coverage' if accepted else 'needs_review',
        decision_id='C24',claim_ids=list(claim_ids),source_id=42,
        source_42_units=source_42,transcript_preserved=True,
        reason='The numerical example remains a coverage gap until independently grounded.')

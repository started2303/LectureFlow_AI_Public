"""Scientific revision is an offline proposal, never an export approval."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from scripts.prepare_scientific_revision import build_revision,prepare_revision,CORRECTION,TARGETS

ROOT=Path(__file__).resolve().parents[1]
JOB='4241de8b-cdfc-40a2-9eef-39be9c49bae8'
SAVED=ROOT/'data/quality/v163-draft-pptx-resume-20261107-v5/data/jobs'/JOB


@pytest.fixture
def saved_result():
    if not (SAVED/'result.json').is_file():pytest.skip('Local lecture fixture is unavailable')
    return json.loads((SAVED/'result.json').read_text(encoding='utf-8'))


def test_revision_preserves_source_and_does_not_promote_candidates(saved_result,monkeypatch):
    from app.services import llm,slide_critic
    for module,name in ((llm,'request_json'),(llm,'review_claims'),(slide_critic,'review_scientific')):
        monkeypatch.setattr(module,name,lambda *a,**k:pytest.fail('Inference is forbidden in offline preparation'))
    snapshot=deepcopy(saved_result)
    revision=build_revision(saved_result)
    assert saved_result==snapshot
    assert revision['original_registry']==snapshot['notes_source_content']['claims']
    assert revision['canonical_claim_count']==54
    assert len(revision['original_registry'])==59
    assert revision['status']=='needs_review'
    assert not revision['application_allowed'] and not revision['scientific_status_changed']
    assert not revision['verified_export_allowed']
    for candidate in revision['candidates']:
        assert candidate['status']=='needs_review' and not candidate['accepted']
        original=revision['disputed_originals'][str(candidate['original_claim_id'])]
        assert candidate['source_ids']==original['source_ids']
        assert candidate['source_quotes']==original['source_quotes']
        assert candidate['source_timestamps']==original['source_timestamps']
        assert len(candidate['source_ids'])<=4
    assert set(map(int,revision['disputed_originals']))==set(TARGETS)


def test_mathematical_correction_is_not_attributed_to_the_lecturer(saved_result):
    revision=build_revision(saved_result)
    corrected=next(item for item in revision['candidates'] if item['original_claim_id']==58)
    assert corrected['origin']=='separate_mathematical_correction'
    assert corrected['formula']=='(AB)^T = B^T A^T'
    assert corrected['text']==CORRECTION
    assert revision['deterministic_checks']['wrong_order']['rule']=='transpose_product_order'
    assert revision['deterministic_checks']['reversed_order'][0]['rule']=='transpose_product'
    assert corrected['source_quotes']==['То же самое касается относительно умножения.']
    assert all(item['item_id']!=4 for item in revision['review_requests']['source_review'])
    assert all(item['item_id']!=4 for item in revision['review_requests']['scientific_review'])
    original_board=next(item for item in revision['visual_transcription_candidates']
        if item['candidate_id']=='58-original-board')
    assert original_board['text']=="11) (AB)' = A' B'"
    assert original_board['status']=='needs_review'
    note=revision['correction_preview'][0]
    assert note['origin']=='source_note' and note['paragraph_source_ids']==[[101]]
    assert 'Корректно:' in note['text'][0] and 'Исходная формулировка:' in note['text'][0]
    assert CORRECTION in note['text'][0] and corrected['source_quotes'][0] in note['text'][0]


def test_transpose_product_general_law_and_commuting_exception():
    transpose=lambda a:[list(row) for row in zip(*a)]
    multiply=lambda a,b:[[sum(x*y for x,y in zip(row,col)) for col in zip(*b)] for row in a]
    a=[[1,2],[0,1]];b=[[1,0],[3,1]]
    assert transpose(multiply(a,b))==multiply(transpose(b),transpose(a))
    assert transpose(multiply(a,b))!=multiply(transpose(a),transpose(b))
    # A commuting special case cannot certify the lecturer's unrestricted rule.
    a=[[2,0],[0,3]];b=[[5,0],[0,7]]
    assert transpose(multiply(a,b))==multiply(transpose(a),transpose(b))


def test_imprecise_properties_and_scalar_transpose_stay_pending(saved_result):
    revision=build_revision(saved_result)
    assert 'underspecified' in revision['findings']['27']
    assert 'contextually defensible' in revision['findings']['28']
    assert 'not conjugate transposition' in revision['findings']['57']
    scalar=next(item for item in revision['candidates'] if item['candidate_id']=='57-explicit')
    assert scalar['frame_identity']=='490s:9'
    assert scalar['formula']=='(lambda A)^T = lambda A^T'
    assert scalar['source_ids']==[98] and 96 in scalar['context_source_ids']
    assert revision['source_review_blocked_until_visual_transcriptions_confirmed']
    # Ordinary transpose does not conjugate a complex scalar.
    a=[[1,2j],[3,4]];factor=1+2j
    scale=lambda value:[[factor*x for x in row] for row in value]
    transpose=lambda value:[list(row) for row in zip(*value)]
    assert transpose(scale(a))==scale(transpose(a))


def test_audience_narration_does_not_erase_mathematical_coverage(saved_result):
    revision=build_revision(saved_result)
    cases=revision['coverage_experiments']
    missing=cases['remove_24_without_disposition']
    marked=cases['remove_24_with_proposed_visual_disposition']
    assert missing['removed_from_simulated_claims']==[24,25]
    assert 42 in missing['missing_source_ids']
    assert all(unit['status']=='missing' for unit in missing['relevant_units'])
    assert all(unit['status']=='requires_visual_context' for unit in marked['relevant_units'])
    assert marked['coverage_status']=='needs_review'
    error=cases['remove_58_with_proposed_source_inaccuracy']
    assert all(unit['status']=='source_inaccuracy' for unit in error['relevant_units'])
    assert all(unit['status']=='needs_review' for unit in error['pending_context_units'])
    assert {c['id'] for c in revision['original_registry']} >= {24,25,58}


def test_revision_refuses_changed_source_or_target_identity(saved_result):
    changed=deepcopy(saved_result)
    target=next(c for c in changed['notes_source_content']['claims'] if c['id']==58)
    target['text']='Другое утверждение с тем же идентификатором.'
    with pytest.raises(ValueError,match='does not match'):
        build_revision(changed)
    changed=deepcopy(saved_result)
    changed['notes_source_content']['claims'][0]['source_quotes'][0]='Изменённая цитата источника.'
    with pytest.raises(ValueError,match='does not match the transcript'):
        build_revision(changed)


def test_output_paths_refuse_existing_and_source_ancestors(tmp_path):
    source=tmp_path/'source'
    for output in (source,source/'revision',tmp_path):
        with pytest.raises(ValueError,match='separate'):
            prepare_revision(source,JOB,output,quality_root=tmp_path)
    output=tmp_path/'existing';output.mkdir()
    with pytest.raises(FileExistsError):
        prepare_revision(source,JOB,output,quality_root=tmp_path)


@pytest.fixture
def package_source(tmp_path,saved_result):
    source=tmp_path/'source';directory=source/'jobs'/JOB
    (directory/'visual-evidence').mkdir(parents=True)
    (directory/'result.json').write_text(json.dumps(saved_result,ensure_ascii=False),encoding='utf-8')
    # These bytes are provenance fixtures, not a real video or inference result.
    for name in ('input.mp4','original-transcript.json','academic-notes.json','notes-coverage-report.json',
        'notes-completion-state.json','content-cache.json','academic-cache.json'):
        (directory/name).write_bytes(b'offline provenance fixture')
    for name in ('report.json','frame-0020.jpg','frame-0024.jpg'):
        shutil.copyfile(SAVED/'visual-evidence'/name,directory/'visual-evidence'/name)
    return source,directory


def test_package_snapshots_visual_evidence_without_overwriting_inputs(tmp_path,package_source):
    source,directory=package_source
    before={str(p.relative_to(directory)):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in directory.rglob('*') if p.is_file()}
    output=tmp_path/'new-revision'
    revision=prepare_revision(source,JOB,output,quality_root=tmp_path)
    assert before=={str(p.relative_to(directory)):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in directory.rglob('*') if p.is_file()}
    manifest=json.loads((output/'manifest.json').read_text(encoding='utf-8'))
    assert manifest['inference_calls']==0 and manifest['source_inputs_unchanged']
    assert manifest['revision_sha256']==hashlib.sha256((output/'revision.json').read_bytes()).hexdigest()
    for candidate in revision['candidates']+revision['visual_transcription_candidates']:
        reference=candidate['visual_reference']
        assert reference['status']=='needs_review'
        assert hashlib.sha256((output/reference['path']).read_bytes()).hexdigest()==reference['sha256']
    assert revision['review_request_estimate']['critic_batch_sizes']==[5]
    with pytest.raises(FileExistsError):
        prepare_revision(source,JOB,output,quality_root=tmp_path)


def test_visual_hash_mismatch_stops_before_output_creation(tmp_path,package_source):
    source,directory=package_source
    (directory/'visual-evidence/frame-0024.jpg').write_bytes(b'changed image')
    output=tmp_path/'new-revision'
    with pytest.raises(ValueError,match='visual evidence hash mismatch'):
        prepare_revision(source,JOB,output,quality_root=tmp_path)
    assert not output.exists()

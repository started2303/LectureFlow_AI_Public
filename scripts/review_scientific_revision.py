"""Preflight an isolated scientific revision; inference requires --execute."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings
from app.services import llm, slide_critic
from scripts.check_resume_cache import offline_tags
from scripts.prepare_scientific_revision import digest

DEFAULT_REVISION = ROOT / 'data/quality/v163-scientific-revision-20261108-v2'
DEFAULT_CONFIRMATION = ROOT / 'data/quality/v163-scientific-review-visual-confirmation-20261109.json'
DEFAULT_OUTPUT = ROOT / 'data/quality/v163-scientific-review-20261109-v1'
VISUAL_TEXT = {
    '27-scalar': '4) lambda (AB) = (lambda A) B = A (lambda B)',
    '27-associative': '5) A (BC) = (AB) C',
    '28-scoped': '1) A+B=B+A; 2) (A+B)+C=A+(B+C); 3) lambda(A+B)=lambda A+lambda B; 4) lambda(AB)=(lambda A)B=A(lambda B); 5) A(BC)=(AB)C',
    '57-explicit': '9) (lambda A) prime = lambda (A prime)',
    '58-original-board': "11) (AB)' = A' B'",
    '99-100-sum-board': "10) (A+B)' = A' + B'",
}


def batches(items, *, limit, count):
    groups = []
    batch = []
    size = 0
    for item in items:
        length = len(json.dumps(item, ensure_ascii=False))
        if batch and (len(batch) >= count or size + length > limit):
            groups.append(batch)
            batch = []
            size = 0
        batch.append(item)
        size += length
    if batch:
        groups.append(batch)
    return groups


def _inside(path, parent):
    return path.resolve().is_relative_to(parent.resolve())


def preflight(revision_dir, confirmation, output, *, quality_root=None):
    """Read and validate only. No network access, model request, or output writes."""
    quality = Path(quality_root or ROOT / 'data/quality').resolve()
    revision_dir = Path(revision_dir).resolve()
    confirmation = Path(confirmation).resolve()
    output = Path(output).resolve()
    if not all(_inside(path, quality) for path in (revision_dir, confirmation, output)):
        raise ValueError('Revision, confirmation, and output must remain under data/quality')
    if (output.exists() or output.is_relative_to(revision_dir) or revision_dir.is_relative_to(output)
            or output == confirmation or output.is_relative_to(confirmation)):
        raise ValueError('Output must be a new separate directory')
    manifest = json.loads((revision_dir / 'manifest.json').read_text(encoding='utf-8'))
    if manifest['revision_sha256'] != digest(revision_dir / 'revision.json'):
        raise ValueError('Revision hash mismatch')
    if manifest['script_sha256'] != digest(ROOT / 'scripts/prepare_scientific_revision.py'):
        raise ValueError('Revision producer changed; inspect before review')
    revision = json.loads((revision_dir / 'revision.json').read_text(encoding='utf-8'))
    source = Path(manifest['source_directory']).resolve()
    if not _inside(source, quality):
        raise ValueError('Original source directory escaped data/quality')
    for name, expected in manifest['input_sha256'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts or digest(source / name) != expected:
            raise ValueError(f'Original input changed: {name}')
    frames = {item['path']: item for item in manifest['inspected_frames']}
    if frames != {item['path']: item for item in revision['visual_evidence']}:
        raise ValueError('Visual manifest differs from revision')
    for name, item in frames.items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError('Unsafe visual path')
        if digest(revision_dir / name) != item['sha256'] or digest(item['source_path']) != item['sha256']:
            raise ValueError(f'Visual evidence hash mismatch: {name}')
    if not confirmation.is_file():
        raise ValueError('Visual reading needs a separate signed-off confirmation file')
    visual = json.loads(confirmation.read_text(encoding='utf-8'))
    if (visual.get('revision_sha256') != manifest['revision_sha256']
            or not visual.get('reviewer') or visual.get('status') != 'visual_read_confirmed'
            or visual.get('frame_sha256') != {name: item['sha256'] for name, item in frames.items()}
            or visual.get('transcriptions') != VISUAL_TEXT):
        raise ValueError('Visual reading is missing or does not match this exact revision')
    if (revision['status'] != 'needs_review' or revision['application_allowed']
            or revision['scientific_status_changed'] or revision['verified_export_allowed']
            or any(item['status'] != 'needs_review' or item['accepted'] for item in revision['candidates'])):
        raise ValueError('Revision status was promoted or altered')
    original = json.loads((source / 'result.json').read_text(encoding='utf-8'))
    claims = original['notes_source_content']['claims']
    segments = original['transcript']['segments']
    if revision['original_registry'] != claims or len(segments) != 104:
        raise ValueError('Original claim registry changed')
    for claim in claims:
        for sid, quote, at in zip(claim['source_ids'], claim['source_quotes'], claim['source_timestamps'], strict=True):
            if segments[sid]['text'] != quote or segments[sid]['start'] != at:
                raise ValueError('Original claim citation changed')
    for candidate in revision['candidates']:
        original_claim = revision['disputed_originals'][str(candidate['original_claim_id'])]
        ids = candidate['source_ids']
        if (ids != original_claim['source_ids']
                or candidate['source_quotes'] != [segments[i]['text'] for i in ids]
                or candidate['source_timestamps'] != [segments[i]['start'] for i in ids]
                or candidate['context_quotes'] != [segments[i]['text'] for i in candidate['context_source_ids']]):
            raise ValueError('Candidate provenance changed')
        ref = candidate['visual_reference']
        if ref['sha256'] != frames[ref['path']]['sha256']:
            raise ValueError('Candidate frame binding changed')
    texts = {item['candidate_id']: item['text'] for item in revision['visual_transcription_candidates']}
    if texts != VISUAL_TEXT:
        raise ValueError('Visual transcription payload changed')
    for item in revision['visual_transcription_candidates']:
        ref = item['visual_reference']
        if ref['sha256'] != frames[ref['path']]['sha256']:
            raise ValueError('Visual transcription frame binding changed')
    candidates = revision['candidates']
    requests = revision['review_requests']
    source_items = requests['source_review']
    science_items = requests['scientific_review']
    if ([item['item_id'] for item in source_items] != [0, 1, 2, 3]
            or [item['item_id'] for item in science_items] != [0, 1, 2, 3, 5]
            or not requests['source_purpose']):
        raise ValueError('Unexpected review payload IDs or purpose')
    for index, item in enumerate(source_items):
        candidate = candidates[index]
        if (item['claim'] != candidate['text'] or
                item['evidence'] != candidate['source_quotes'] + candidate['context_quotes'] +
                ['VISUAL TRANSCRIPTION (must be independently confirmed before review): ' + VISUAL_TEXT[candidate['candidate_id']]]):
            raise ValueError('Source review payload does not match provenance')
    for index, item in enumerate(science_items[:4]):
        candidate = candidates[index]
        if (item['text'] != candidate['text'] or item['source_context'] != candidate['source_quotes'] + candidate['context_quotes']):
            raise ValueError('Scientific review payload does not match provenance')
    if science_items[4]['text'] != revision['disputed_originals']['24']['text']:
        raise ValueError('Academic classification input changed')
    correction = candidates[4]
    if (correction['origin'] != 'separate_mathematical_correction' or
            correction['formula'] != '(AB)^T = B^T A^T' or
            revision['deterministic_checks']['wrong_order']['rule'] != 'transpose_product_order' or
            revision['deterministic_checks']['reversed_order'][0]['rule'] != 'transpose_product'):
        raise ValueError('Mathematical correction was conflated with source speech')
    source_batches = batches(source_items, limit=4500, count=8)
    critic_batches = batches(science_items, limit=10**9, count=6)
    estimate = revision['review_request_estimate']
    if ([len(group) for group in source_batches] != estimate['source_batch_sizes'] or
            [len(group) for group in critic_batches] != estimate['critic_batch_sizes']):
        raise ValueError('Review batching changed since revision preparation')
    names = {settings.verification_model, settings.scientific_critic_model or settings.verification_model}
    model_root = Path(os.environ.get('OLLAMA_MODELS') or Path.home() / '.ollama/models')
    installed = {item['name']: item for item in offline_tags(model_root)}
    models = {}
    for name in names:
        item = installed.get(name)
        if not item or item['rule'] != 'manifest_layer' or item['blob_verified'] is not True:
            raise ValueError(f'Local model digest is unavailable or not verified: {name}')
        models[name] = item['digest']
    plan = dict(status='ready_for_explicit_execute',revision=str(revision_dir),output=str(output),
        confirmation=str(confirmation),status_after_review='needs_review',application_allowed=False,
        source_batches=[len(group) for group in source_batches],critic_batches=[len(group) for group in critic_batches],
        first_attempt_calls=len(source_batches)+len(critic_batches),
        maximum_validation_attempts=3*len(source_batches)+2*len(critic_batches),
        models=models,source_model=settings.verification_model,
        critic_model=settings.scientific_critic_model or settings.verification_model,
        max_llm_requests=settings.max_llm_requests,source_inputs_sha256=manifest['input_sha256'],
        revision_sha256=manifest['revision_sha256'],visual_confirmation_sha256=digest(confirmation),
        changed_content_notes_checkpoint_reuse_allowed=False,
        audit_directory=str(output / 'llm-audit'),
        result_files=['preflight.json','provenance.json','source-review.json','scientific-review.json',
            'reconciliation.json','outcome.json','llm-audit/'])
    return plan, revision


def reconcile_scientific_findings(revision, findings):
    """Detect a known critic contradiction without changing any verdict/status."""
    requests = revision['review_requests']['scientific_review']
    expected = [item['item_id'] for item in requests]
    actual = [item['item_id'] for item in findings]
    if len(actual) != len(set(actual)) or set(actual) != set(expected):
        raise ValueError('Scientific verdict IDs do not match the saved payload')
    candidates = revision['candidates']
    by_id = {item['item_id']: item for item in findings}
    rows = []
    for request in requests:
        item_id = request['item_id']
        original = revision['disputed_originals']['24'] if item_id == 5 else None
        candidate = candidates[item_id] if item_id != 5 else None
        verdict = by_id[item_id]
        row = dict(item_id=item_id, original_claim_id=24 if original else candidate['original_claim_id'],
            candidate_id=None if original else candidate['candidate_id'], text=request['text'],
            source_ids=original['source_ids'] if original else candidate['source_ids'],
            source_timestamps=original['source_timestamps'] if original else candidate['source_timestamps'],
            original_verdict=verdict['verdict'], original_reason=verdict['reason'],
            status='needs_review', application_allowed=False, conflict=None)
        # This is a closed, exact statement + equation check. It detects a
        # contradictory *reason*; it never turns a model rejection into clear.
        if (item_id == 1 and candidate['candidate_id'] == '27-associative'
                and candidate['formula'] == 'A (BC) = (AB) C'
                and request['text'] == 'Умножение матриц ассоциативно: группировку трёх множителей можно менять, сохраняя их порядок.'
                and verdict['verdict'] == 'incorrect'
                and ('not associative' in verdict['reason'].casefold()
                     or 'не ассоциатив' in verdict['reason'].casefold())):
            row['conflict'] = dict(kind='critic_contradicts_matrix_associativity',
                mathematical_law='(AB)C = A(BC) for compatible dimensions',
                source_board='5) A(BC) = (AB)C',
                distinct_from='AB != BA in general; (AB)^T = B^T A^T',
                disposition='manual scientific adjudication; do not auto-approve')
        if item_id == 5:
            row['coverage_caution'] = ('Classification concerns only the audience-address phrase. '
                'The same source 42 contains an unresolved numerical continuation and remains in coverage.')
        rows.append(row)
    return dict(status='needs_review', application_allowed=False, verified_export_allowed=False,
        expected_item_ids=expected, findings=rows,
        conflicts=[row['item_id'] for row in rows if row['conflict']])


def execute(plan, revision):
    """Run only the two existing review gates, saving each outcome immediately."""
    import httpx

    output = Path(plan['output'])
    # Recheck the model identity immediately before any inference.
    with httpx.Client(timeout=5, trust_env=False) as client:
        response = client.get(settings.ollama_url + '/api/tags')
        response.raise_for_status()
    current = response.json()['models']
    for name, expected in plan['models'].items():
        if not any(name in {item.get('name'), item.get('model')} and item.get('digest') == expected for item in current):
            raise ValueError(f'Runtime model digest changed: {name}')
    output.mkdir(parents=True, exist_ok=False)
    (output / 'preflight.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    provenance = dict(revision_sha256=plan['revision_sha256'],
        visual_confirmation_sha256=plan['visual_confirmation_sha256'],
        original_claims=revision['disputed_originals'],
        candidate_provenance=[{key: item[key] for key in ('candidate_id','original_claim_id',
            'source_ids','source_quotes','source_timestamps','context_source_ids','context_quotes',
            'origin','status','visual_reference')} for item in revision['candidates']],
        source_review_item_ids=[item['item_id'] for item in revision['review_requests']['source_review']],
        scientific_review_item_ids=[item['item_id'] for item in revision['review_requests']['scientific_review']],
        correction_attribution='Independent mathematical explanation, not lecturer speech')
    (output / 'provenance.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2), encoding='utf-8')
    token = llm.AUDIT_DIRECTORY.set(output)
    outcome = dict(status='needs_review',application_allowed=False,verified_export_allowed=False,
                   source_review='pending',scientific_review='pending',diagnostic='')
    try:
        with llm.model_session():
            try:
                payload = revision['review_requests']
                source = llm.review_claims(payload['source_review'], payload['source_purpose'],
                    scientific=False, model=settings.verification_model)
                (output / 'source-review.json').write_text(source.model_dump_json(indent=2), encoding='utf-8')
                outcome['source_review'] = 'issues' if source.issues else 'no_issues'
                outcome['source_issues'] = [item.model_dump() for item in source.issues]
                (output / 'outcome.json').write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding='utf-8')
                science = slide_critic.review_scientific(payload['scientific_review'],
                    settings.scientific_critic_model or settings.verification_model)
                (output / 'scientific-review.json').write_text(json.dumps(science, ensure_ascii=False, indent=2), encoding='utf-8')
                outcome['scientific_review'] = 'issues' if any(item['verdict'] != 'clear' for item in science) else 'no_issues'
                outcome['scientific_findings'] = science
                reconciliation = reconcile_scientific_findings(revision, science)
                (output / 'reconciliation.json').write_text(json.dumps(reconciliation, ensure_ascii=False, indent=2), encoding='utf-8')
                outcome['critic_conflicts'] = reconciliation['conflicts']
            except Exception as exc:
                outcome['diagnostic'] = f'{type(exc).__name__}: {exc}'
                raise
            finally:
                session = llm.MODEL_SESSION.get()
                outcome['session'] = {key: session.get(key) for key in ('requests','review_cache_hits','generated_cache_hits')}
                (output / 'outcome.json').write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception as exc:
        outcome['diagnostic'] = f'{type(exc).__name__}: {exc}'
        (output / 'outcome.json').write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding='utf-8')
        raise
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision', type=Path, default=DEFAULT_REVISION)
    parser.add_argument('--visual-confirmation', type=Path, default=DEFAULT_CONFIRMATION)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--execute', action='store_true', help='Explicitly permit local review inference')
    args = parser.parse_args()
    plan, revision = preflight(args.revision, args.visual_confirmation, args.output)
    if not args.execute:
        print(json.dumps(dict(plan, mode='dry-run', inference_calls=0), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(execute(plan, revision), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

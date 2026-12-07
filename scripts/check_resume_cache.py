"""Offline check of a saved job's resume caches. No server, no model, no network.

Recomputes, with the CURRENT code and settings:
  * the concepts cache key (``pipeline_cache.key``) and compares it with
    ``content-cache.json``; then runs the deterministic ``pipeline_cache.read``;
  * the academic-writing cache key (``academic_cache.key``) against
    ``academic-cache.json`` (diagnostic extra);
  * the expected notes checkpoint file names (policy of ``academic_notes.build``)
    and compares them with ``notes-checkpoints/``.

Ollama model digests are taken from the local manifest store instead of
``/api/tags``. Observed rule (Ollama on this machine): the reported digest is the
digest of the manifest layer with mediaType
``application/vnd.docker.distribution.manifest.v2+json``. This rule is not the
same as an ``/api/tags`` answer; a matching key implies it held at run time.

Network is blocked: sockets refuse to connect, ``httpx.Client`` is replaced by
an offline stub answering only ``/api/tags`` from manifests, and any model call
raises. Nothing in the job folder is written.
"""
import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MANIFEST_MEDIA = 'application/vnd.docker.distribution.manifest.v2+json'


class NetworkBlocked(RuntimeError):
    pass


def _refuse(*_args, **_kwargs):
    raise NetworkBlocked('network access is blocked in check_resume_cache')


def offline_tags(models_dir):
    """Build an /api/tags-like list from manifest files; record how each digest was derived."""
    root = Path(models_dir) / 'manifests'
    rows = []
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        parts = path.relative_to(root).parts
        host, *repo, tag = parts
        name = ('/'.join(repo[1:]) if host == 'registry.ollama.ai' and repo[:1] == ['library'] else '/'.join([host, *repo])) + ':' + tag
        manifest = json.loads(path.read_bytes())
        layer = next((l for l in manifest.get('layers', []) if l.get('mediaType') == MANIFEST_MEDIA), None)
        if layer:
            digest = layer['digest'].split(':', 1)[1]
            blob = Path(models_dir) / 'blobs' / ('sha256-' + digest)
            rule = 'manifest_layer'
            blob_ok = blob.is_file() and hashlib.sha256(blob.read_bytes()).hexdigest() == digest
        else:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            rule = 'file_sha256_unverified'
            blob_ok = None
        rows.append(dict(name=name, model=name, digest=digest, rule=rule, blob_verified=blob_ok,
                         manifest=str(path.relative_to(Path(models_dir))),
                         manifest_mtime=int(path.stat().st_mtime)))
    return rows


def install_offline(tags):
    import httpx

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {'models': [dict(name=t['name'], model=t['model'], digest=t['digest']) for t in tags]}

    class OfflineClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, *args, **kwargs):
            if not str(url).endswith('/api/tags'):
                _refuse()
            return Response()

        def post(self, *args, **kwargs):
            _refuse()

    httpx.Client = OfflineClient
    socket.socket.connect = _refuse
    socket.create_connection = _refuse
    from app.services import llm
    llm.request_json = _refuse
    llm._review_claims = _refuse


def git(*args):
    try:
        return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        return f'unavailable: {exc}'


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('job_dir', type=Path)
    parser.add_argument('--models-dir', type=Path,
                        default=Path(os.environ.get('OLLAMA_MODELS', Path.home() / '.ollama' / 'models')))
    parser.add_argument('--run-commit', help='commit the job ran on, for a git diff of app/')
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    directory = args.job_dir.resolve()

    tags = offline_tags(args.models_dir)
    install_offline(tags)

    from app.config import settings
    from app.models.schemas import Transcript
    from app.services import pipeline_cache, academic_cache, academic_notes
    from app.services.academic_notes import NotesSection, source_sections, passage_context, validate_section, digest

    result = json.loads((directory / 'result.json').read_text(encoding='utf-8'))
    # Same choice as jobs._process on regenerate (cleaning complete or edited).
    use_clean = bool(result.get('cleaning_complete') or result.get('edited'))
    transcript = Transcript.model_validate(result['transcript'] if use_clean else result.get('raw_transcript', result['transcript']))

    report = dict(job_dir=str(directory), network='blocked (socket, httpx stub, model calls raise)',
                  git=dict(head=git('rev-parse', 'HEAD'),
                           app_diff_vs_run_commit=(git('diff', '--stat', args.run_commit, '--', 'app')
                                                   if args.run_commit else 'not requested'),
                           run_commit=args.run_commit),
                  settings=dict(ollama_model=settings.ollama_model, verification_model=settings.verification_model,
                                scientific_critic_model=settings.scientific_critic_model,
                                academic_writer_model=settings.academic_writer_model,
                                notes_writer_model=settings.notes_writer_model(transcript.language),
                                analysis_window_chars=settings.analysis_window_chars, ollama_think=settings.ollama_think),
                  model_digests_offline=tags,
                  transcript=dict(source='result.json transcript' if use_clean else 'result.json raw_transcript',
                                  segments=len(transcript.segments), language=transcript.language,
                                  sha256=digest(transcript.model_dump())),
                  artifact_review_present=(directory / 'artifact-review.json').is_file())

    # Concepts cache.
    stored = json.loads((directory / 'content-cache.json').read_text(encoding='utf-8'))
    key = pipeline_cache.key(transcript)
    names = [settings.ollama_model, settings.verification_model, settings.scientific_critic_model or settings.verification_model]
    content = pipeline_cache.read(directory, key, transcript) if key else None
    content_stored_key = content if key == stored['key'] else pipeline_cache.read(directory, stored['key'], transcript)
    report['concepts_cache'] = dict(
        recomputed_key=key, stored_key=stored['key'], key_match=key == stored['key'],
        read_with_recomputed_key='hit' if content is not None else 'miss',
        read_with_stored_key=('hit' if content_stored_key is not None else 'miss'),
        key_parts=dict(version=4, transcript='result.json transcript (model_dump)',
                       models={n: next((t['digest'] for t in tags if t['name'] == n), None) for n in names},
                       code_files=15, analysis_window_chars=settings.analysis_window_chars,
                       think=settings.ollama_think, context=8192))
    if content is None:
        content = content_stored_key

    # Academic-writing cache (diagnostic extra).
    if (directory / 'academic-cache.json').is_file() and key:
        academic_stored = json.loads((directory / 'academic-cache.json').read_text(encoding='utf-8'))
        academic_key = academic_cache.key(key)
        report['academic_cache'] = dict(recomputed_key=academic_key, stored_key=academic_stored['key'],
                                        key_match=academic_key == academic_stored['key'],
                                        read='hit' if academic_cache.read(directory, academic_key, transcript) is not None else 'miss')

    # Notes checkpoints: policy and addresses as in academic_notes.build.
    notes = dict(replicates='app/services/academic_notes.py build(): models/code/policy and per-passage address '
                            '(digest(policy, batch, context) + ".json", draft = ".draft.json")')
    if content is None:
        notes['status'] = 'not computed: no validated concepts content'
    else:
        names_notes = {settings.notes_writer_model(transcript.language), settings.verification_model,
                       settings.scientific_critic_model or settings.verification_model}
        models = {n: next((t['digest'] for t in tags if t['name'] == n), None) for n in names_notes}
        dependencies = ['academic_notes.py', 'llm.py', 'numeric_evidence.py', 'slide_critic.py', 'academic_guard.py',
                        'languages.py', 'study.py', 'source_disposition.py']
        base = Path(academic_notes.__file__).parent
        code = {n: hashlib.sha256((base / n).read_bytes()).hexdigest() for n in dependencies}
        policy = dict(models=models, code=code, think=settings.ollama_think, source=digest(transcript.model_dump()),
                      content=digest(content.model_dump()), language=transcript.language)
        batches = source_sections(content, transcript)
        present = {p.name for p in (directory / 'notes-checkpoints').glob('*.json')} if (directory / 'notes-checkpoints').is_dir() else set()
        passages = []
        for index, batch in enumerate(batches):
            context = passage_context(batches, index)
            address = digest(dict(policy=policy, batch=batch, context=context))
            final, draft = address + '.json', address + '.draft.json'
            entry = dict(passage=index + 1, source_ids=[batch[0]['source_id'], batch[-1]['source_id']],
                         final_present=final in present, draft_present=draft in present)
            if entry['draft_present'] or entry['final_present']:
                saved = json.loads((directory / 'notes-checkpoints' / (final if entry['final_present'] else draft)).read_text(encoding='utf-8'))
                try:
                    if saved['sha256'] != digest(saved['payload']):
                        raise ValueError('payload checksum mismatch')
                    validate_section(NotesSection.model_validate(saved['payload']),
                                     {r['source_id']: r['text'] for r in context}, transcript.language)
                    entry['revalidated'] = True
                except (ValueError, KeyError, TypeError) as exc:
                    entry['revalidated'] = False
                    entry['error'] = str(exc)[:300]
            passages.append(entry)
        expected = {digest(dict(policy=policy, batch=b, context=passage_context(batches, i))) for i, b in enumerate(batches)}
        notes.update(models=models, planned_passages=len(batches), passages=passages,
                     reusable=sum(1 for p in passages if p.get('revalidated')),
                     unmatched_files=sorted(n for n in present if n.split('.')[0] not in expected))
    report['notes_checkpoints'] = notes

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    c = report['concepts_cache']
    print(f"concepts key match: {c['key_match']}  read: {c['read_with_recomputed_key']}")
    if 'academic_cache' in report:
        print(f"academic key match: {report['academic_cache']['key_match']}  read: {report['academic_cache']['read']}")
    if 'passages' in notes:
        print(f"notes drafts reusable: {notes['reusable']}/{notes['planned_passages']}  unmatched files: {len(notes['unmatched_files'])}")
    print('report:', args.report)


if __name__ == '__main__':
    main()

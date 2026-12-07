"""Compare Concepts audit writers using exact saved Commons model responses."""
import argparse
from collections import Counter, deque
from contextlib import ExitStack, contextmanager
import hashlib
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import httpx

from app import storage
from app.models.schemas import Transcript
from app.services import atomic_content, job_control, llm
from app.services.concept_audit import record_concept_audit


@contextmanager
def baseline_audit(directory):
    events = []

    def record(event):
        events.append(event)
        storage.write_json(directory / 'concept-audit.json', events)

    yield record


def replay(transcript, records, audit_writer):
    remaining = deque(records)
    stages = {}
    with TemporaryDirectory(prefix='lectureflow-concepts-') as temporary, ExitStack() as stack:
        directory = Path(temporary)

        def post(client, url, body, timeout):
            if not remaining:
                raise AssertionError('Unexpected extra model request')
            saved = remaining.popleft()
            generation = {key: body.get(key) for key in ('format', 'options', 'think')}
            for key, value in (('model', body['model']), ('messages', body['messages']), ('generation', generation)):
                if saved[key] != value:
                    raise AssertionError(f'Exact replay mismatch in request {len(records)-len(remaining)}: {key}')
            return httpx.Response(200, json=saved['response'])

        def reject_network(*args, **kwargs):
            raise AssertionError('Network access is disabled during replay')

        stack.enter_context(patch.object(job_control, 'post', post))
        stack.enter_context(patch.object(httpx.Client, 'send', reject_network))
        stack.enter_context(patch.object(httpx.AsyncClient, 'send', reject_network))
        counters = dict(model=None, requests=0, generated_cache_hits=0, review_cache_hits=0)
        stack.callback(llm.AUDIT_DIRECTORY.reset, llm.AUDIT_DIRECTORY.set(directory))
        stack.callback(llm.MODEL_SESSION.reset, llm.MODEL_SESSION.set(counters))
        stack.callback(llm.REUSE_GENERATED.reset, llm.REUSE_GENERATED.set(False))
        started = perf_counter()
        with audit_writer(directory) as write:
            def audit(event):
                index = len(records) - len(remaining)
                stages.setdefault(index, Counter())[event['stage']] += 1
                write(event)

            content = atomic_content.extract_content(transcript, audit=audit, draft_on_gate_block=True)
        seconds = perf_counter() - started
        assert not remaining and counters['requests'] == len(records)
        artifacts = {str(path.relative_to(directory)).replace('\\', '/'): path.read_bytes()
                     for path in directory.rglob('*.json') if path.parent.name != 'llm-audit'}
        return seconds, content.model_dump(), artifacts, stages


def measure(job_dir, repeats):
    # The Commons trace has 40 Concepts requests followed by notes requests.
    records = sorted((json.loads(path.read_bytes()) for path in (job_dir / 'llm-audit').glob('*.json')),
                     key=lambda record: record['response']['created_at'])[:40]
    assert len(records) == 40
    transcript = Transcript.model_validate_json((job_dir / 'clean-transcript.json').read_bytes())
    expected = json.loads((job_dir / 'verified-content.json').read_bytes())
    samples = {'baseline': [], 'optimized': []}
    writers = {'baseline': baseline_audit, 'optimized': record_concept_audit}

    # Warm imports and run both variants in alternating order.
    baseline = replay(transcript, records, baseline_audit)
    _, value, original, stages = baseline
    assert value == expected
    for name in ('concept-audit.json', 'source-coverage.json', 'scientific-critic.json'):
        assert json.loads(original[name]) == json.loads((job_dir / name).read_bytes()), name
    for iteration in range(repeats):
        for name in (list(writers) if iteration % 2 == 0 else list(reversed(writers))):
            seconds, actual, artifacts, actual_stages = replay(transcript, records, writers[name])
            assert actual == expected and artifacts == original and actual_stages == stages
            samples[name].append(seconds)

    timings = {}
    for line in (job_dir / 'inference-attempts.jsonl').read_bytes().splitlines():
        row = json.loads(line)
        timings.setdefault(row['request'], {})[row['status']] = row['at']
    calls = []
    for index, record in enumerate(records, 1):
        saved = record['response']
        ts = timings[index]
        item = dict(request=index, schema=record['schema'], seconds=ts['http_response']-ts['started'],
                    input_tokens=saved.get('prompt_eval_count'), output_tokens=saved.get('eval_count'),
                    cached_input_tokens=saved.get('prompt_eval_cached_count'))
        if record['schema'] == 'ClaimRepairs':
            proposals = json.loads(record['messages'][-1]['content'].split('\n', 1)[1])
            sources = [(source['source_id'], source['text']) for proposal in proposals for source in proposal['context']]
            outcomes = stages[index]
            item.update(context_records=len(sources), repeated_context_records=len(sources)-len(set(sources)),
                        accepted=outcomes['lexical_repair_candidate'], rejected=outcomes['lexical_repair_rejection'],
                        repeated=outcomes['lexical_repair_identical_repeat'], invalid_response=bool(outcomes['lexical_repair_failure']))
        calls.append(item)
    coverage = json.loads(original['source-coverage.json'])
    return dict(samples_seconds=samples, median_seconds={key:median(times) for key,times in samples.items()},
                transport='offline: exact request and saved response matching', live_model_requests=0,
                calls=calls, events=len(json.loads(original['concept-audit.json'])),
                claims=len(expected['claims']), learning_units=len(expected['learning_units']),
                coverage={key:coverage[key] for key in ('status','total_units','covered_units','missing_units','needs_review_units')},
                result_and_audits_equal=True,
                audit_sha256=hashlib.sha256(original['concept-audit.json']).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('commons_job', type=Path)
    parser.add_argument('--repeats', type=int, default=7)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or args.report.resolve().is_relative_to(args.commons_job.resolve()):
        parser.error('Use at least one repetition and a new report outside the saved job')
    result = measure(args.commons_job, args.repeats)
    with args.report.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
    print(json.dumps({key:value for key,value in result.items() if key != 'calls'}, indent=2))


if __name__ == '__main__':
    main()

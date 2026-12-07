"""Persist ordered Concepts diagnostics without rewriting the history per event."""
from contextlib import contextmanager
import json
import logging
from uuid import uuid4

from app import storage


log = logging.getLogger(__name__)


@contextmanager
def record_concept_audit(directory):
    """Publish the usual JSON array on exit, retaining a journal if interrupted."""
    journal = directory / f'concept-audit-in-progress-{uuid4().hex}.jsonl'
    stream = journal.open('x', encoding='utf-8', buffering=1)
    try:
        with stream:
            def append(event):
                stream.write(json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n')

            yield append
    finally:
        try:
            with journal.open(encoding='utf-8') as saved:
                events = [json.loads(line) for line in saved]
            if events:
                storage.write_json(directory / 'concept-audit.json', events)
            journal.unlink()
        except (OSError, ValueError):
            # The flushed journal remains available, including on a failed run.
            log.exception('Unable to publish Concepts audit snapshot; journal retained: %s', journal.name)

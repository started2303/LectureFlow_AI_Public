import json
import subprocess
import sys

import pytest

from app.services import concept_audit


def test_concept_audit_publishes_ordered_events_on_analysis_error(tmp_path):
    final = tmp_path / 'concept-audit.json'
    final.write_text('[{"stage":"previous"}]', encoding='utf-8')
    events = [{'stage': 'accepted', 'quote': 'Сутегі\nHydrogen'}, {'stage': 'rejected', 'source_ids': [4, 5]}]
    with pytest.raises(RuntimeError, match='cancelled'):
        with concept_audit.record_concept_audit(tmp_path) as append:
            for event in events:
                append(event)
            journal, = tmp_path.glob('*.jsonl')
            assert [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines()] == events
            assert json.loads(final.read_bytes()) == [{'stage': 'previous'}]
            raise RuntimeError('cancelled')
    assert json.loads(final.read_bytes()) == events
    assert not list(tmp_path.glob('*.jsonl'))


def test_concept_audit_keeps_recoverable_journal_if_publication_fails(tmp_path, monkeypatch):
    def publication_fails(*args):
        raise OSError('read-only destination')

    monkeypatch.setattr(concept_audit.storage, 'write_json', publication_fails)
    with concept_audit.record_concept_audit(tmp_path) as append:
        append({'stage': 'rejected', 'reason': 'evidence mismatch'})
    journal, = tmp_path.glob('*.jsonl')
    assert json.loads(journal.read_bytes()) == {'stage': 'rejected', 'reason': 'evidence mismatch'}
    assert not (tmp_path / 'concept-audit.json').exists()


def test_concept_audit_recovers_flushed_events_after_process_exit(tmp_path):
    code = """
import os
from pathlib import Path
import sys
from app.services.concept_audit import record_concept_audit
with record_concept_audit(Path(sys.argv[1])) as append:
    append({'stage': 'accepted', 'source_ids': [4]})
    os._exit(23)
"""
    result = subprocess.run([sys.executable, '-B', '-c', code, str(tmp_path)], timeout=10)
    assert result.returncode == 23
    journal, = tmp_path.glob('concept-audit-in-progress-*.jsonl')
    assert json.loads(journal.read_bytes()) == {'stage': 'accepted', 'source_ids': [4]}
    assert not (tmp_path / 'concept-audit.json').exists()

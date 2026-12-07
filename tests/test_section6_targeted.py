import json

import pytest

from scripts import review_section6 as runner


def test_both_gates_share_bounded_work_and_preserve_rejection(tmp_path, monkeypatch):
    section, source = runner.preflight()
    calls = []

    def request(schema, prompt, validator, **options):
        calls.append((schema.__name__, options['max_attempts']))
        if schema is runner.notes.NotesGrounding:
            value = schema(decisions={str(i): dict(
                verdict='unsupported' if i == 1 else 'supported',
                reason='Incomplete evidence' if i == 1 else '', source_ids=p.source_ids)
                for i, p in enumerate(section.paragraphs)})
        else:
            batch = json.loads(prompt.rsplit('\n', 1)[-1])
            assert [p['item_id'] for p in batch] == [0, 2]
            value = schema(decisions=[dict(item_id=p['item_id'], verdict='clear', reason='') for p in batch])
        validator(value)
        return value

    monkeypatch.setattr(runner.llm, 'request_json', request)
    output = tmp_path / 'review'
    runner.review(section, source, output)
    assert calls == [('NotesGrounding', 2), ('CriticDecisions', 2)]
    result = json.loads((output / 'result.json').read_bytes())
    assert result['binding']['issues'][0]['item_id'] == 1
    assert result['status'] == 'needs_review' and not result['application_allowed']
    with pytest.raises(FileExistsError):
        runner.review(section, source, output)


def test_changed_proposal_stops_before_binding(monkeypatch, tmp_path):
    changed = tmp_path / 'proposal.json'
    changed.write_bytes(runner.REVISION.read_bytes() + b' ')
    monkeypatch.setattr(runner, 'REVISION', changed)
    with pytest.raises(ValueError, match='proposal changed'):
        runner.preflight()


def test_authorized_target_stops_after_any_binding_issue(tmp_path, monkeypatch):
    section, source = runner.preflight()
    calls = []

    def request(schema, prompt, validator, **options):
        calls.append(schema.__name__)
        assert options['max_attempts'] == 2
        assert schema is runner.notes.NotesGrounding
        value = schema(decisions={str(i): dict(
            verdict='unsupported' if i == 0 else 'supported',
            reason='Source does not support this exact wording' if i == 0 else '',
            source_ids=p.source_ids) for i, p in enumerate(section.paragraphs)})
        validator(value)
        return value

    monkeypatch.setattr(runner.llm, 'request_json', request)
    output = tmp_path / 'targeted'
    runner.review(section, source, output, stop_on_binding_issue=True)
    result = json.loads((output / 'result.json').read_bytes())
    assert calls == ['NotesGrounding']
    assert result['stopped_after_binding'] is True
    assert result['scientific'] == []
    assert result['status'] == 'needs_review' and result['application_allowed'] is False


def test_performance_review_dry_run_pins_proposal_and_transcript(tmp_path, monkeypatch):
    import sys
    from scripts import review_performance_revision as performance_review

    source = runner.QUALITY / 'v163-performance-evidence-20261121/review.json'
    output = tmp_path / 'review-output'
    monkeypatch.setattr(sys, 'argv', ['review_performance_revision', str(source),
                                     '--target', 'section6', '--output', str(output)])
    performance_review.main()
    assert not output.exists()

    altered = tmp_path / 'altered.json'
    altered.write_bytes(source.read_bytes() + b' ')
    monkeypatch.setattr(sys, 'argv', ['review_performance_revision', str(altered),
                                     '--target', 'section6', '--output', str(output)])
    with pytest.raises(SystemExit):
        performance_review.main()
    assert not output.exists()

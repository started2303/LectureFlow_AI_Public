"""Offline budget evidence never grants completion from a hard call cap."""
from pathlib import Path

import pytest

from app.config import Settings
from scripts.estimate_notes_budget import estimate


def test_saved_full_lecture_budget_has_no_go_from_checkpoint_count():
    directory=Path(__file__).resolve().parents[1]/'data/quality/v163-pass11-rerun/e2e-data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    if not (directory/'result.json').is_file():pytest.skip('Saved local lecture unavailable')
    report=estimate(directory)
    assert report['cap']==120 and report['reserve']==15
    assert report['available_for_new_calls']==105
    assert report['passage_count']==10
    assert report['coverage_comparison_envelope']==150
    assert report['intact_coverage_checkpoint_files']==report['saved_coverage_checkpoint_files']==78
    assert report['go'] is False
    assert report['future_cache_hits'].startswith('Unknown')


def test_process_local_limit_can_reserve_fifteen_without_key_changes(monkeypatch):
    monkeypatch.setenv('MAX_LLM_REQUESTS','105')
    assert Settings(_env_file=None).max_llm_requests==105

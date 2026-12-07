"""Defect 9: only proven duplicates are merged (real pass 3 claims 13/14)."""
import pytest

from app.models.claims import AtomicClaim
from app.services import atomic_content


def claim(i, text, ids):
    return AtomicClaim(id=i, text=text, topic='Векторы', kind='definition', source_ids=ids,
                       source_timestamps=[float(j) for j in ids], source_quotes=[f'segment {j}' for j in ids])


@pytest.fixture(autouse=True)
def no_files(monkeypatch):
    monkeypatch.setattr(atomic_content, 'save', lambda *a, **k: None)


def test_contained_claim_with_subset_sources_is_a_duplicate():
    short = claim(13, 'И даже матрица может быть одной строкой или одним столбцом.', [44])
    full = claim(14, 'И даже матрица может быть одной строкой или одним столбцом. Такие матрицы будем называть векторами.', [44, 45])
    claims = [short, full]
    atomic_content.deduplicate(claims)
    assert short.duplicate_of == 14 and full.duplicate_of is None


@pytest.mark.parametrize('other_text,other_ids', [
    # Same concept, a different explanation: kept.
    ('Матрица из одной строки называется вектором-строкой.', [44, 45]),
    # Contained text, but the short claim cites a segment the long one lacks.
    ('И даже матрица может быть одной строкой или одним столбцом. Такие матрицы будем называть векторами.', [45]),
])
def test_different_explanations_or_other_sources_are_kept(other_text, other_ids):
    short = claim(13, 'И даже матрица может быть одной строкой или одним столбцом.', [44])
    claims = [short, claim(14, other_text, other_ids)]
    atomic_content.deduplicate(claims)
    assert short.duplicate_of is None

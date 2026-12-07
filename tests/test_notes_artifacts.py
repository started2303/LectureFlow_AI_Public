"""Watermarks and serialization debris are not lecture content (real pass 3 heading)."""
import pytest

from app.services.academic_notes import artifact_guard

SOURCE = 'Если исходную матрицу обозначить как A, то транспонированная матрица обозначается как A с индексом t.'


@pytest.mark.parametrize('text', [
    'Скачано с https://www.yourvision.io/ru/video-transcription',
    'Подробнее на yourvision.io',
    'Пишите на mail@example.ru',
    'Строки\text{,} столбцы',
    'Транспонированная матрица \\text{A}',
    'Матрица\x00A',
])
def test_watermarks_and_debris_are_rejected(text):
    with pytest.raises(ValueError):
        artifact_guard(text, SOURCE)


@pytest.mark.parametrize('text', [
    'Транспонированная матрица обозначается как A с индексом t.',
    'Размер матрицы 2×3: две строки и три столбца.',
    'Обозначение транспонированной матрицы',
])
def test_lecture_prose_passes(text):
    artifact_guard(text, SOURCE)


def test_url_spoken_in_the_lecture_itself_is_allowed():
    artifact_guard('Материалы курса находятся на сайте example.org.', 'Материалы курса есть на сайте example.org.')

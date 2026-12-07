from copy import deepcopy
import pytest
from scripts.smoke_video import check_language_coverage


def result():
    return dict(deck=dict(language='en',slides=[
        dict(layout='title',origin='lecture',bullets=[],title='Matrices'),
        dict(layout='definition',origin='lecture',bullets=['An accepted statement.'],title='Entries'),
        dict(layout='conclusion',origin='lecture',recap=True,bullets=['An accepted statement.'],title='Takeaways'),
        dict(layout='references',origin='lecture',bullets=['Video lecture: Matrices'],title='Sources')]),
        quality=dict(language_report=dict(slides=[dict(slide_index=0),dict(slide_index=1)])))


def test_compiled_pages_reuse_only_language_checked_prose():
    check_language_coverage(result())


def test_unchecked_body_and_fabricated_recap_are_rejected():
    value=result();value['quality']['language_report']['slides'].pop()
    with pytest.raises(AssertionError):check_language_coverage(value)
    value=result();value['deck']['slides'][2]['bullets']=['Invented text.']
    with pytest.raises(AssertionError):check_language_coverage(value)

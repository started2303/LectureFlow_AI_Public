"""Acoustic uncertainty is review evidence, never an automatic name repair."""
import json
from pathlib import Path

from app.models.schemas import Segment
from app.services.recovery import select_consensus, suspicious


def test_single_low_confidence_content_word_is_selected_for_review():
    segment = Segment(start=0, end=2, text='satuk bogra', avg_logprob=-.03,
                      words=[{'word': ' satuk', 'probability': .60},
                             {'word': ' bogra', 'probability': .96}])
    assert 'uncertain_content_word' in suspicious(segment)
    assert segment.text == 'satuk bogra' and not segment.needs_review


def test_near_matching_historical_names_do_not_form_acoustic_consensus():
    def candidate(text):
        return {'text': text, 'words': [{'word': text, 'probability': .95}],
                'word_probability': .95}
    assert select_consensus([candidate('Satuk Bogra khan'),
                             candidate('Sotuk Bogra khan')])[0] is None
    assert select_consensus([candidate('Satuk Bogra khan'),
                             candidate('Satuk Bogra khan')])[0] is not None


def test_saved_kazakh_transcript_flags_terms_without_rewriting_source():
    path = (Path(__file__).resolve().parents[1] / 'data/quality/'
            'karakhan-draft-reviewed-20261124/data/jobs/'
            'e89357e1-56aa-4e5a-8371-aa3e84d81f60/original-transcript.json')
    if not path.is_file():
        return  # The saved job is local evidence, not a distributable test fixture.
    before = path.read_bytes()
    segments = json.loads(before)['segments']
    assert {5, 10, 22} <= {i for i, row in enumerate(segments)
                            if 'uncertain_content_word' in suspicious(Segment.model_validate(row))}
    assert path.read_bytes() == before

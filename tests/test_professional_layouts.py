import json

from pptx import Presentation

from app.models.schemas import Deck, Slide
from app.services.professional_layouts import role
from app.services.slide_layouts import create_academic_pptx, inspect_geometry
from app.services.source_attribution import credit_pptx


def test_visual_roles_require_explicit_evidence():
    def slide(text, layout='explanation'):
        return Slide(title='Source', bullets=[text], source_timestamps=[10], layout=layout)

    assert role(slide('Қарахан мемлекеті тоғыз жүз қырық екінші жылы құрылды.')) == 'timeline'
    assert role(slide('Review the map before 1200.')) == 'focus'
    assert role(slide('Deuterium has a proton and one neutron.')) == 'components'
    assert role(slide('Tritium has three neutrons.')) == 'focus'
    assert role(slide('```python\nvalue = 1\nprint(value)\n```')) == 'code'
    assert role(slide('Read the supplied value.', layout='process')) == 'process'


def test_render_preserves_claims_and_independent_credit_links(tmp_path):
    deck = Deck(lecture_title='Hydrogen', keywords=['hydrogen'], language='en', slides=[
        Slide(title='Hydrogen', layout='title', source_timestamps=[0], summary='Hydrogen'),
        Slide(title='Deuterium', bullets=['Deuterium has a proton and one neutron.'],
              claim_ids=[11], source_timestamps=[18.25]),
        Slide(title='Reading', layout='references', origin='supplement',
              educational_ids=['book'], citations=['https://example.org/book'], bullets=['A source to read.']),
    ])
    original = deck.model_dump()
    source = 'https://example.org/video'
    license_url = 'https://creativecommons.org/licenses/by/3.0/'
    (tmp_path/'source-attribution.json').write_text(json.dumps(dict(creator='Lecturer', source=source,
        license='CC BY 3.0', license_url=license_url)), encoding='utf-8')
    path = tmp_path/'presentation.pptx'
    create_academic_pptx(deck,path,source_url='http://127.0.0.1/workspace?job=1')
    credit_pptx(path,tmp_path)
    result = Presentation(path)
    assert deck.model_dump() == original and inspect_geometry(result)['slides'] == 3
    cover, body, supplement = result.slides
    assert not any(s.name == 'text:summary' for s in cover.shapes)
    assert 'Hydrogen' in cover.notes_slide.notes_text_frame.text
    shapes = {s.name:s for s in body.shapes}
    assert shapes['text:component-claim-0'].text == deck.slides[1].bullets[0]
    assert [shapes[f'text:component-{i}'].text for i in range(2)] == ['proton','neutron']
    notes = body.notes_slide.notes_text_frame.text
    assert '18.25' in notes and 'Claim IDs: 11' in notes
    assert shapes['text:video-credit'].text == 'Lecturer / CC BY 3.0'
    assert shapes['text:sources'].text_frame.paragraphs[0].runs[0].hyperlink.address == source
    credit = shapes['text:video-credit'].text_frame.paragraphs[0].runs[0]
    assert credit.hyperlink.address == license_url
    link = next(s for s in supplement.shapes if s.name == 'text:supplement-source')
    assert link.text_frame.paragraphs[0].runs[0].hyperlink.address == 'https://example.org/book'

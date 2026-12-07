import pytest
from pptx import Presentation
from app.models.schemas import Deck, Slide, JobOptions
from app.services.slide_layouts import create_academic_pptx
from app.services.presentation_themes import CURRENT_THEME, THEMES


def sample(theme):
    return Deck(lecture_title='Matrix operations', language='en', keywords=['matrix'], theme=theme, slides=[
        Slide(title='Matrix operations', summary='LectureFlow AI', layout='title', source_timestamps=[0]),
        Slide(title='Scalar multiplication', summary='From the lecture', layout='process',
              bullets=['Multiply each entry by the scalar.'], source_timestamps=[10])])


def test_themes_change_real_editable_powerpoint_objects(tmp_path):
    signatures=set()
    for key,theme in THEMES.items():
        output=tmp_path/f'{key}.pptx'
        create_academic_pptx(sample(key), output, source_url='https://example.org/watch?v=lecture')
        assert CURRENT_THEME.get()=='academic'
        prs=Presentation(output)
        cover,body=prs.slides
        title=next(s for s in cover.shapes if s.name=='text:title')
        signatures.add((str(body.background.fill.fore_color.rgb), title.top, title.text_frame.paragraphs[0].font.size))
        assert title.text=='Matrix operations'
        assert str(body.background.fill.fore_color.rgb)==(theme['dark'] if theme['force_dark'] else theme['paper'])
        link=next(s for s in cover.shapes if s.name=='text:sources').text_frame.paragraphs[0].runs[0]
        assert link.hyperlink.address.endswith('&t=0.0')
        dark_cover=theme.get('cover_dark',key!='premium') or theme['force_dark']
        assert str(link.font.color.rgb)==('C9D4E5' if dark_cover and not theme['force_dark'] else theme['muted'])
        if dark_cover:
            from pptx.oxml.ns import qn
            mapping=cover._element.find(qn('p:clrMapOvr')).find(qn('a:overrideClrMapping'))
            assert mapping.get('hlink')==mapping.get('folHlink')=='lt1'
        from zipfile import ZipFile
        from lxml import etree
        with ZipFile(output) as package:
            native=etree.fromstring(package.read('ppt/theme/theme1.xml'))
            assert native.find('.//{http://schemas.openxmlformats.org/drawingml/2006/main}hlink')[0].get('val')==theme['accent']
        if key=='premium':
            bullet=next(s for s in body.shapes if s.has_text_frame and s.text=='Multiply each entry by the scalar.')
            assert bullet.text=='Multiply each entry by the scalar.'
            assert str(bullet.text_frame.paragraphs[0].font.color.rgb)==theme['ink']
        else:
            step=next(s for s in body.shapes if s.name=='text:step-0')
            expected=theme['accent'] if key in {'academic','scientific'} else theme['dark'] if key=='dark' else 'FFFFFF'
            assert str(step.text_frame.paragraphs[0].font.color.rgb)==expected
    assert len(signatures)==len(THEMES)==8


def test_theme_context_restored_after_export_failure(tmp_path,monkeypatch):
    from app.services import slide_layouts
    def fail(*args,**kwargs):raise RuntimeError('export failed')
    monkeypatch.setattr(slide_layouts,'_create_academic_pptx',fail)
    with pytest.raises(RuntimeError):create_academic_pptx(sample('dark'),tmp_path/'failed.pptx')
    assert CURRENT_THEME.get()=='academic'


def test_only_supported_themes_are_accepted():
    for key in THEMES:assert JobOptions(template=key).template==key
    with pytest.raises(ValueError):JobOptions(template='unknown')

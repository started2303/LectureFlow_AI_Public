from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pptx import Presentation

from app import storage
from app.models.schemas import Deck, Slide
from app.services import jobs
from app.services.export_integrity import check_render, digest, publish
from app.services.render_pages import LayoutOverflow, page_slides
from app.services.slides import create_pptx


def dense_deck():
    # Artificial wide glyphs reproduce the overflow at the minimum font size.
    bullets=[(prefix+' '+('WWWW WWWW WWWW WWWW '*10))[:149].rstrip()+'.'
             for prefix in ('Alpha','Bravo','Charlie','Delta')]
    return Deck(lecture_title='Layout fixture',language='en',keywords=['fixture'],slides=[
        Slide(title='Layout fixture',layout='title',source_timestamps=[0]),
        Slide(title='Independent statements',layout='explanation',summary='Four source-grounded statements.',
              bullets=bullets,source_timestamps=[8.,17.,26.,44.],claim_ids=[1,2,3,4])])


def test_production_render_publishes_split_with_current_hashes(monkeypatch):
    from app.config import ROOT
    # LibreOffice's Windows CLI is sensitive to long input/output paths.
    runtime=ROOT/'.runtime'
    runtime.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='v18-',dir=runtime) as directory:
        check_split_render(monkeypatch,Path(directory))


def test_pdf_keeps_wrapped_editorial_rows_apart(monkeypatch):
    import fitz
    from app.config import ROOT, settings
    from app.services import draft_presentation, slide_rendering

    if not slide_rendering.executable():
        pytest.skip('Local LibreOffice renderer is unavailable')
    monkeypatch.setattr(settings,'render_previews',True)
    bullets=['Elements in the third period have electrons occupying three electron shells.',
             'Potassium and calcium have their valence electrons in the fourth electron shell.',
             'The number of electron shells corresponds to the period number of an element.']
    deck=Deck(lecture_title='Electron shells',language='en',theme='academic',keywords=['shells'],slides=[
        Slide(title='Electron shells',layout='title',source_timestamps=[190]),
        Slide(title='Electron shells in third period',layout='explanation',bullets=bullets,
              source_timestamps=[190,200,210],claim_ids=[1,2,3])])
    with TemporaryDirectory(prefix='rows-',dir=ROOT/'.runtime') as directory:
        draft_presentation.render(directory,deck,'','Test fixture')
        with fitz.open(Path(directory)/'draft'/draft_presentation.PDF) as pdf:
            lines=[(span['text'].strip(),span['bbox']) for block in pdf[1].get_text('dict')['blocks']
                   for line in block.get('lines',[]) for span in line['spans']]
    first_end=next(box[3] for text,box in lines if text.endswith('shells.'))
    second_start=next(box[1] for text,box in lines if text.startswith('Potassium'))
    assert first_end < second_start


def check_split_render(monkeypatch,tmp_path):
    from app.config import settings
    from app.services.slide_rendering import executable
    if not executable():
        pytest.skip('Local LibreOffice renderer is unavailable')
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    monkeypatch.setattr(settings,'render_previews',True)
    monkeypatch.setattr(settings,'allow_video_frames',False)
    # This integration test checks a freshly rendered set, independent of cache.
    monkeypatch.setattr('app.services.render_cache.key',lambda *args:None)
    storage.initialize()
    job_id='ee395e45-2af6-4eba-9373-56ed64f03847'
    directory=storage.folder(job_id);directory.mkdir()
    storage.save(dict(id=job_id,status='running',stage='pptx'))
    deck=dense_deck();unchanged=deck.model_dump()
    report=jobs.render(job_id,deck)
    check_render(directory,report)
    assert len(report['pages'])==3 and len(Presentation(directory/'presentation.pptx').slides)==3
    assert [p['slide_index'] for p in report['page_map']]==[0,1,1]
    fragments=page_slides(deck,report['page_map'])[1:]
    assert [bullet for part in fragments for bullet in part.bullets]==deck.slides[1].bullets
    assert [claim for part in fragments for claim in part.claim_ids]==[1,2,3,4]
    assert all(part.source_timestamps==deck.slides[1].source_timestamps for part in fragments)
    assert deck.model_dump()==unchanged
    png=directory/'preview'/'slide-2.png'
    assert digest(png)==report['pages'][2]['png_sha256']
    png.write_bytes(b'stale preview')
    with pytest.raises(ValueError,match='PNG checksum'):
        check_render(directory,report)


def test_overflow_does_not_split_an_ordered_process(tmp_path):
    deck=dense_deck()
    deck.slides[1].layout='process'
    with pytest.raises(LayoutOverflow,match='Slide 2 cannot be split at a safe claim boundary'):
        create_pptx(deck,tmp_path/'presentation.pptx')
    assert not (tmp_path/'presentation.pptx').exists()


def test_failed_publication_restores_previous_artifacts(tmp_path,monkeypatch):
    directory=tmp_path/'job';staging=tmp_path/'staging'
    for target in (directory,staging):
        (target/'preview').mkdir(parents=True)
    files=[('presentation.pptx','presentation.pptx'),('preview/presentation.pdf','preview/presentation.pdf')]
    for source,name in files:
        (staging/source).write_bytes(b'new')
        (directory/name).write_bytes(b'old')
    (directory/'preview'/'slide-3.png').write_bytes(b'previous tail')
    (directory/'result.json').write_text('{}',encoding='utf-8')
    replace=storage.atomic_replace

    def fail_on_second(source,target):
        if Path(source)==staging/'preview/presentation.pdf':
            raise OSError('target is locked')
        return replace(source,target)

    monkeypatch.setattr(storage,'atomic_replace',fail_on_second)
    with pytest.raises(OSError,match='target is locked'):
        publish(staging,directory,files)
    assert all((directory/name).read_bytes()==b'old' for _,name in files)
    previous,=list((directory/'export-versions').iterdir())
    assert (previous/'result.json').read_text()=='{}'
    assert (previous/'preview/slide-3.png').read_bytes()==b'previous tail'

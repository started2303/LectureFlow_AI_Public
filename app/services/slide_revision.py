"""Replace one editable slide; retain all other slide XML and relationships."""
from pathlib import Path
from zipfile import ZipFile
from pptx import Presentation
from app.services.presentation_themes import CURRENT_THEME
from app.services.slide_layouts import render_layout, inspect_geometry


def replace_slide(source,output,deck,index,source_url=None):
    prs=Presentation(source)
    if len(prs.slides)!=len(deck.slides):raise ValueError('Saved PPTX does not match the current deck')
    if not 0<index<len(prs.slides):raise ValueError('Select a content slide')
    old=prs.slides._sldIdLst[index]
    old_id=old.rId
    old_partname=prs.slides[index].part.partname
    token=CURRENT_THEME.set(deck.theme)
    try:render_layout(prs,deck.slides[index],index,len(deck.slides),None,source_url,deck.language)
    finally:CURRENT_THEME.reset(token)
    new=prs.slides._sldIdLst[-1]
    new_part=prs.slides[-1].part
    prs.slides._sldIdLst.remove(new)
    prs.slides._sldIdLst.remove(old)
    prs.slides._sldIdLst.insert(index,new)
    prs.part.drop_rel(old_id)
    # Reuse the removed part name. python-pptx chooses len(slides)+1 for
    # append, which would otherwise collide on the second targeted revision.
    new_part.partname=old_partname
    inspect_geometry(prs)
    prs.save(output)
    with ZipFile(output) as archive:
        if archive.testzip():raise ValueError('Revised PPTX archive is corrupt')
    # Serializing a package is necessary; rebuilding unchanged pages is not.
    original=Presentation(source);revised=Presentation(output)
    for number in range(len(deck.slides)):
        if number!=index and original.slides[number]._element.xml!=revised.slides[number]._element.xml:
            raise ValueError(f'Unexpected change to slide {number+1}; revision was not committed')
    return dict(scope='selected_slide_only',slide_index=index,
        unchanged_slide_xml=len(deck.slides)-1)


def render_revision(job_id,deck,index):
    import shutil
    import time
    from uuid import uuid4
    from app import storage
    from app.config import settings
    from app.services.jobs import export_lock, read_result, render
    from app.services.render_pages import LayoutOverflow
    from app.services.slide_rendering import render_and_check
    from app.services.export_integrity import file_issue
    directory=storage.folder(job_id)
    previous=(read_result(job_id) or {}).get('render_report') or {}
    if (previous.get('renderer_version')!=18 or len(previous.get('page_map') or deck.slides)!=len(deck.slides)
            or file_issue(directory/'presentation.pptx',previous.get('pptx_sha256'),'PPTX')):
        return {**render(job_id,deck),'scope':'full_render'}
    staging=directory/('.revision-'+uuid4().hex);staging.mkdir()
    started=time.monotonic()
    indices=[index] if isinstance(index,int) else sorted(set(index))
    try:
        with export_lock:
            source=directory/'presentation.pptx'
            for number,page in enumerate(indices):
                target=staging/('presentation.pptx' if number==len(indices)-1 else f'step-{number}.pptx')
                report=replace_slide(source,target,deck,page,f'http://127.0.0.1:{settings.port}/workspace?job={job_id}')
                source=target
            report.update(scope='selected_slide_only' if len(indices)==1 else 'changed_slides_and_dependencies',
                changed_indices=indices,unchanged_slide_xml=len(deck.slides)-len(indices))
            from app.services.export_integrity import check_render, digest, publish
            from app.services.source_attribution import credit_pptx
            credit_pptx(staging/'presentation.pptx',directory,indices)
            if settings.render_previews:
                rendered=render_and_check(staging/'presentation.pptx',deck,staging/'preview')
                check_render(staging,rendered)
            from app.services.job_control import checkpoint
            checkpoint('export_commit')
            files=[('presentation.pptx','presentation.pptx')]
            if settings.render_previews:
                files.extend((f'preview/{p.name}',f'preview/{p.name}') for p in (staging/'preview').iterdir() if p.is_file())
                report.update(rendered)
            else:report.update(status='not_run',pptx_sha256=digest(staging/'presentation.pptx'),renderer_version=18)
            report['previous_export']=publish(staging,directory,files)
        return dict(**report,seconds=round(time.monotonic()-started,3))
    except LayoutOverflow:
        return {**render(job_id,deck),'scope':'full_render'}
    finally:
        if staging.resolve().parent!=directory.resolve():raise ValueError('Unsafe revision path')
        shutil.rmtree(staging,ignore_errors=True)

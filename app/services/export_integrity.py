"""Readiness of files belonging to a saved presentation revision."""
import hashlib
import shutil
from uuid import uuid4


PRESENTATION_FILES = {'pptx': 'presentation.pptx', 'pdf': 'preview/presentation.pdf'}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def file_issue(path, expected, label):
    if not path.is_file():
        return f'{label} is missing.'
    if not expected:
        return f'{label} has no saved checksum.'
    try:
        if digest(path) != expected:
            return f'{label} checksum differs from the saved export.'
    except OSError:
        return f'{label} could not be read.'
    return None


def presentation_issues(directory, report):
    pptx = file_issue(directory / PRESENTATION_FILES['pptx'], report.get('pptx_sha256'), 'PPTX')
    pdf = file_issue(directory / PRESENTATION_FILES['pdf'], report.get('pdf_sha256'), 'PDF')
    if not pdf and report.get('status') != 'passed':
        pdf = 'PDF has no successful render for this presentation.'
    if not pdf and pptx:
        pdf = f'PDF cannot be linked to the current presentation. {pptx}'
    return {'pptx': pptx, 'pdf': pdf}


def check_render(directory, report):
    for issue in presentation_issues(directory, report).values():
        if issue:
            raise ValueError(issue)
    if report.get('renderer_version') == 18:
        check_previews(directory/'preview',report)


def check_previews(directory,report):
    for index,page in enumerate(report.get('pages', [])):
        issue=file_issue(directory/f'slide-{index}.png',page.get('png_sha256'),'PNG')
        if issue:
            raise ValueError(issue)


def publish(staging, directory, files):
    """Replace validated artifacts one file at a time and retain the prior set."""
    from app import storage

    previous = {name for _, name in files if (directory / name).is_file()}
    # A shorter rerender does not touch the tail of the old preview set. Keep
    # those pages in the rollback snapshot too, so it is self-contained.
    preview = 'draft' if files[0][1].startswith('draft/') else 'preview'
    previous.update(f'{preview}/{path.name}' for path in (directory/preview).glob('slide-*.png') if path.is_file())
    previous.update(f'{preview}/{name}' for name in ('presentation.pdf','presentation-draft.pdf','render-report.json')
                    if (directory/preview/name).is_file())
    archive = directory / 'export-versions' / uuid4().hex if previous else None
    if archive:
        for name in [*sorted(previous), 'result.json']:
            source = directory / name
            if source.is_file():
                target = archive / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    published = []
    try:
        for source, name in files:
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            storage.atomic_replace(staging / source, target)
            published.append(name)
    except OSError:
        for name in reversed(published):
            target = directory / name
            if name in previous:
                fallback = staging / ('rollback-' + uuid4().hex)
                shutil.copyfile(archive / name, fallback)
                storage.atomic_replace(fallback, target)
            else:
                target.unlink(missing_ok=True)
        raise
    return str(archive.relative_to(directory)).replace('\\','/') if archive else None


def preview_issue(path, report, index):
    pages = report.get('pages', [])
    if 0 <= index < len(pages) and 'png_sha256' in pages[index]:
        return file_issue(path, pages[index]['png_sha256'], 'PNG')
    return None if path.is_file() else 'PNG is missing.'

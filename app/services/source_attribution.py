"""Carry source credits into exports without changing generated academic content."""
import json
from pathlib import Path


def read(directory):
    path = Path(directory) / 'source-attribution.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def lines(value):
    return [f'{key}: {value[key]}' for key in ('title', 'creator', 'source', 'license', 'license_url') if value.get(key)] + [
        'Adaptation: automatic transcript, notes and presentation by LectureFlow AI.']


def credit_pptx(path, directory, indices=None):
    value = read(directory)
    if not value or not value.get('source'):
        return
    from pptx import Presentation
    from pptx.enum.text import PP_ALIGN
    presentation = Presentation(path)
    credit = ' / '.join(str(value[k])[:65 if k == 'creator' else 30] for k in ('creator', 'license') if value.get(k))
    for index, slide in enumerate(presentation.slides):
        if indices is not None and index not in indices:
            continue
        slide.notes_slide.notes_text_frame.text += '\n\nSource attribution\n' + '\n'.join(lines(value))
        for shape in slide.shapes:
            if shape.name == 'text:video-credit' and credit:
                paragraph = shape.text_frame.paragraphs[0]
                paragraph.alignment = PP_ALIGN.RIGHT
                run = paragraph.add_run()
                run.text = credit
                run.hyperlink.address = value.get('license_url') or value['source']
            elif shape.name == 'text:sources':
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        run.hyperlink.address = value['source']
    presentation.save(path)

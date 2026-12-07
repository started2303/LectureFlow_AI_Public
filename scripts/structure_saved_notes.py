"""Create a separate, auditable reading copy of saved academic notes; no inference."""
import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.content import EducationalContent, VerifiedLecture
from app.models.schemas import Transcript
from app.services import academic_notes, notes_structure


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metrics(value):
    lecture = [s for s in value['sections'] if s['origin'] == 'lecture']
    warnings = [s for s in value['sections'] if s['origin'] == 'source_note']
    statements = [notes_structure.identical(part) for s in lecture for text in s['text']
                  for part in notes_structure.sentences(text)]
    headings = Counter(s['title'] for s in lecture)
    return dict(sections=len(value['sections']),lecture_sections=len(lecture),warning_sections=len(warnings),
                warning_quotations=sum(len(s['text']) for s in warnings),
                lecture_characters=sum(len(t) for s in lecture for t in s['text']),
                lecture_words=sum(len(t.split()) for s in lecture for t in s['text']),
                lecture_statements=len(statements),unique_lecture_statements=len(set(statements)),
                repeated_heading_instances=sum(count-1 for count in headings.values()),
                source_ids=sorted({i for s in value['sections'] for group in s.get('paragraph_source_ids', []) for i in group}),
                titles=dict(sorted(headings.items())))


def render_markdown(value):
    lines = ['# DRAFT · NOT VERIFIED · Структурированный конспект', '',
             'Редакционное представление сохранённого конспекта. Непроверенные фрагменты остаются needs_review.', '']
    labels = {'lecture': 'Из лекции', 'source_note': 'Редакторское замечание к источнику',
              'supplement': 'Дополнительный материал'}
    for section in value['sections']:
        heading = section['title'] + (' · needs_review' if section.get('review_status') == 'needs_review' else '')
        lines.extend(['## ' + heading, '', labels[section['origin']], ''])
        for index, text in enumerate(section['text']):
            if section['origin'] == 'source_note' and index:
                text = notes_structure.warning_display(text, section['text'][0])
            lines.extend([text, ''])
            if section['origin'] != 'supplement':
                ids = section['paragraph_source_ids'][index]
                times = section['paragraph_source_timestamps'][index]
                lines.extend(['Source IDs: ' + ', '.join(map(str, ids)) +
                              ' · Время: ' + ', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in times), ''])
        if section.get('formula'):
            lines.extend(['Формула из сохранённого дополнения: ' + section['formula'], ''])
        for field, label in [('matrix', 'Матрица'), ('result_matrix', 'Результат')]:
            if section.get(field):
                lines.extend([label + ' из сохранённого дополнения:', '```',
                              *[' '.join(map(str, row)) for row in section[field]], '```', ''])
        if section.get('citations'):
            lines.extend(['Ссылки дополнения: ' + ', '.join(section['citations']), ''])
    return '\n'.join(lines) + '\n'


def create(job_dir, notes_path, output):
    job_dir = job_dir.resolve(); notes_path = notes_path.resolve(); output = output.resolve()
    if output.exists():
        raise FileExistsError('Choose a new output directory; previous results are immutable')
    if output == job_dir or job_dir in output.parents or output == notes_path.parent or notes_path.parent in output.parents:
        raise ValueError('Output must be separate from saved inputs')
    watched = [job_dir/'result.json', notes_path]
    before = {str(path): sha(path) for path in watched}
    result = read(job_dir/'result.json')
    transcript = Transcript.model_validate(result['transcript'])
    content = VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
    education = EducationalContent.model_validate(result.get('notes_education') or result['educational_content'])
    original = read(notes_path)
    academic_notes.validate_saved(original, content, transcript, education)
    if original.get('notes_quality') != 'needs_review' or not original.get('draft'):
        raise ValueError('This offline reading-copy command requires a marked needs_review draft')
    view, audit = notes_structure.structure(original)
    view['notes_quality'] = 'needs_review'; view['draft'] = True; view['verified'] = False
    # All displayed statements are verbatim parts of accepted/pending input
    # paragraphs. All omitted statements have an overlapping retained witness.
    originals = [(part, set(ids)) for s in original['sections'] if s['origin'] == 'lecture'
                 for text, ids in zip(s['text'], s['paragraph_source_ids']) for part in notes_structure.sentences(text)]
    displayed = [(part, set(ids)) for s in view['sections'] if s['origin'] == 'lecture'
                 for text, ids in zip(s['text'], s['paragraph_source_ids']) for part in notes_structure.sentences(text)]
    if any(not any(part == old and ids & old_ids for old, old_ids in originals) for part, ids in displayed):
        raise ValueError('Structured display introduced a new lecture statement')
    if any(not any(notes_structure.identical(part) == notes_structure.identical(show) and ids & shown_ids
                   for show, shown_ids in displayed) for part, ids in originals):
        raise ValueError('Structured display lost a unique lecture statement')
    old_warnings = [text for s in original['sections'] if s['origin'] == 'source_note' for text in s['text']]
    new_warnings = [text for s in view['sections'] if s['origin'] == 'source_note' for text in s['text']]
    if any(not any(w == shown or (notes_structure._warning_parts(w) and notes_structure._warning_parts(shown)
                           and notes_structure._warning_parts(w)[0] == notes_structure._warning_parts(shown)[0]
                           and notes_structure._warning_parts(w)[1] in notes_structure._warning_parts(shown)[1])
                   for shown in new_warnings) for w in old_warnings):
        raise ValueError('Structured display lost a source warning')
    if {str(path): sha(path) for path in watched} != before:
        raise RuntimeError('Saved inputs changed while structuring')
    output.mkdir(parents=True,exist_ok=False)
    (output/'structured-notes.json').write_text(json.dumps(view,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'structured-notes.md').write_text(render_markdown(view),encoding='utf-8')
    export_audit = notes_structure.export_docx(original,output/'structured-notes.docx')
    if export_audit != audit:
        raise RuntimeError('Offline export and production export disagree')
    comparison = dict(status='needs_review',verified=False,input_files=before,before=metrics(original),
                      after=metrics(view),omitted_sentences=audit['omitted_sentences'],
                      grouped_warnings=audit['grouped_warnings'],
                      checks=dict(all_displayed_statements_from_input=True,all_input_statements_represented=True,
                                  all_warnings_represented=True,source_ids_and_timestamps_retained=True))
    (output/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
    if {str(path): sha(path) for path in watched} != before:
        raise RuntimeError('Saved inputs changed during export')
    return comparison


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-dir',type=Path,required=True)
    parser.add_argument('--notes',type=Path,required=True)
    parser.add_argument('--output-directory',type=Path,required=True)
    args = parser.parse_args()
    report = create(args.job_dir,args.notes,args.output_directory)
    print(json.dumps(dict(before=report['before'],after=report['after'],
                          omitted_sentences=len(report['omitted_sentences']),
                          grouped_warnings=len(report['grouped_warnings'])),ensure_ascii=False))

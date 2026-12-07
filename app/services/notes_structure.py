"""Lossless, deterministic display view of source-checked academic notes.

The saved notes and their checkpoints remain the scientific record. This module
only groups their verbatim sentences for reading and keeps a provenance ledger.
"""
import copy
import hashlib
import json
import re


SENTENCE_END = re.compile(r'(?<=[.!?])\s+')
SPACE = re.compile(r'\s+')


def sentences(text):
    return [part.strip() for part in SENTENCE_END.split(text.strip()) if part.strip()]


def identical(text):
    return SPACE.sub(' ', text.strip()).casefold()


def format_quick_draft_notes(notes, content, transcript):
    """Resolve closed introductory paraphrases in the draft display only."""
    from app.services.draft_slide_planning import _intro_fact
    from app.services.grounding import heading_vocabulary_guard

    if content.language != 'ru':
        return notes
    sections = [section for section in notes['sections'] if section['origin'] == 'lecture']
    claims = {claim.id: claim for claim in content.claims}
    ids = [i for section in sections for i in section['claim_ids']]
    malformed = {i for section in sections if identical(section['title']) == 'в матрицы'
                 for i in section['claim_ids']}
    aliases = {}
    for i in ids:
        fact = _intro_fact(claims[i].text)
        if fact not in {'definition', 'elements', 'element_restatement'}:
            continue
        same_fact = [j for j in ids if _intro_fact(claims[j].text) in (
            {'elements', 'element_restatement'} if fact == 'element_restatement' else {fact}) and
                     set(claims[i].source_ids) & set(claims[j].source_ids)]
        representative = min(same_fact, key=lambda j: (
            _intro_fact(claims[j].text) != 'elements' if fact == 'element_restatement' else False,
            j in malformed, -len(claims[j].source_ids), j))
        if representative != i:
            aliases[i] = representative
    aliases = {i: j for i, j in aliases.items() if j not in aliases}

    view = copy.deepcopy(notes)
    view['sections'] = []
    for section in notes['sections']:
        if section['origin'] != 'lecture':
            view['sections'].append(copy.deepcopy(section))
            continue
        kept = [i for i in section['claim_ids'] if i not in aliases]
        if not kept:
            continue
        row = copy.deepcopy(section)
        row['claim_ids'] = kept
        row['text'] = [claims[i].text for i in kept]
        row['claim_kinds'] = [claims[i].kind for i in kept]
        row['paragraph_source_ids'] = [sorted(set(claims[i].source_ids).union(
            *(claims[j].source_ids for j, target in aliases.items() if target == i))) for i in kept]
        cited = sorted({i for group in row['paragraph_source_ids'] for i in group})
        locations = {i: (transcript.segments[i].start, transcript.segments[i].text) for i in cited}
        _refresh(row, locations)
        if identical(row['title']) == 'в матрицы' and all(_intro_fact(text) == 'definition' for text in row['text']):
            heading_vocabulary_guard('Матрица', ' '.join(row['source_excerpts']))
            row['title'] = 'Матрица'
        view['sections'].append(row)
    view['consolidated_claims'] = [
        dict(claim=claims[i].model_dump(), represented_by=j) for i, j in sorted(aliases.items())]
    view['draft_notes_format'] = 1
    view.pop('key', None)
    view['key'] = hashlib.sha256(json.dumps(view, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return view


def _locations(section):
    ids = sorted({source_id for group in section.get('paragraph_source_ids', []) for source_id in group})
    times = section.get('source_timestamps', [])
    excerpts = section.get('source_excerpts', [])
    if len(ids) != len(times) or len(ids) != len(excerpts):
        raise ValueError('Academic display requires exact source ID, time and quotation alignment')
    return {source_id: (at, excerpt) for source_id, at, excerpt in zip(ids, times, excerpts)}


def _refresh(section, locations):
    ids = sorted({source_id for group in section['paragraph_source_ids'] for source_id in group})
    section['source_timestamps'] = [locations[source_id][0] for source_id in ids]
    section['source_excerpts'] = [locations[source_id][1] for source_id in ids]
    section['paragraph_source_timestamps'] = [
        [locations[source_id][0] for source_id in group] for group in section['paragraph_source_ids']
    ]


def _warning_parts(text):
    head, marker, tail = text.partition('«')
    if not marker or not tail.endswith('»'):
        return None
    return head, tail[:-1]


def warning_display(text, first):
    """Show a shared warning reason once while retaining each literal quote."""
    current = _warning_parts(text)
    initial = _warning_parts(first)
    if current and initial and current[0] == initial[0] and text != first:
        return '«' + current[1] + '»'
    return text


def _group_warning(section, index, previous, audit, locations):
    """Keep the longest literal quotation when it contains a shorter warning."""
    if previous is None or previous['origin'] != 'source_note' or previous['title'] != section['title']:
        return False
    if len(section['text']) != 1:
        return False
    new_parts = _warning_parts(section['text'][0])
    if new_parts is None:
        return False
    for position, old_text in enumerate(previous['text']):
        old_parts = _warning_parts(old_text)
        if old_parts is None or old_parts[0] != new_parts[0]:
            continue
        old_quote, new_quote = old_parts[1], new_parts[1]
        if old_quote not in new_quote and new_quote not in old_quote:
            continue
        # The visible warning contains every word of the shorter quotation.
        if len(new_quote) > len(old_quote):
            previous['text'][position] = section['text'][0]
        union = sorted(set(previous['paragraph_source_ids'][position]) | set(section['paragraph_source_ids'][0]))
        previous['paragraph_source_ids'][position] = union
        locations.update(_locations(section))
        _refresh(previous, locations)
        audit['grouped_warnings'].append(dict(section=index,into=list(previous['input_sections']),
                                               text=section['text'][0],source_ids=section['paragraph_source_ids'][0],
                                               source_timestamps=section['source_timestamps']))
        previous['input_sections'].append(index)
        return True
    return False


def structure(value):
    """Return a display-only view and an audit of every suppressed repetition.

    Only verbatim identical sentences with overlapping source IDs are omitted.
    Different wording, mathematical indices, numbers and unique warnings stay.
    Adjacent lecture sections merge only when they share a cited source ID.
    """
    if value.get('origin') != 'deep_academic_notes':
        return copy.deepcopy(value), dict(omitted_sentences=[],grouped_warnings=[])
    view = copy.deepcopy(value)
    view['sections'] = []
    view['export_view_only'] = True
    view['source_origin'] = value['origin']
    view.pop('key', None)  # The display view is not an accepted notes checkpoint.
    audit = dict(omitted_sentences=[],grouped_warnings=[],input_sections=len(value['sections']))
    seen = {}
    locations = {}
    for index, source in enumerate(value['sections']):
        section = copy.deepcopy(source)
        if source['origin'] == 'supplement':
            section['input_sections'] = [index]
            view['sections'].append(section)
            continue
        locations.update(_locations(source))
        if source['origin'] == 'source_note':
            previous = view['sections'][-1] if view['sections'] else None
            if _group_warning(section, index, previous, audit, locations):
                continue
            if previous and previous['origin'] == 'source_note' and previous['title'] == section['title']:
                previous['text'].extend(section['text'])
                previous['paragraph_source_ids'].extend(section['paragraph_source_ids'])
                previous['input_sections'].append(index)
                _refresh(previous, locations)
            else:
                section['input_sections'] = [index]
                _refresh(section, locations)
                view['sections'].append(section)
            continue
        if source['origin'] != 'lecture':
            raise ValueError('Unknown academic notes section origin')
        if len(source['text']) != len(source['paragraph_source_ids']):
            raise ValueError('Academic display requires paragraph provenance')
        kept_text = []
        kept_ids = []
        for paragraph, source_ids in zip(source['text'], source['paragraph_source_ids']):
            ids = list(source_ids)
            retained = []
            for sentence in sentences(paragraph):
                # Pending prose is never swallowed by an accepted paragraph,
                # even if its wording and evidence happen to be identical.
                key = (source.get('review_status'), identical(sentence))
                duplicate = next((item for item in seen.get(key, []) if set(item['source_ids']) & set(ids)), None)
                if duplicate is not None:
                    duplicate['source_ids'][:] = sorted(set(duplicate['source_ids']) | set(ids))
                    audit['omitted_sentences'].append(dict(section=index,text=sentence,source_ids=ids,
                                                           source_timestamps=[locations[i][0] for i in ids],
                                                           retained_in=duplicate['input_section']))
                else:
                    retained.append(sentence)
                    # One mutable ID list is shared with the retained paragraph.
                    # Later identical wording can add its own source evidence.
                    seen.setdefault(key, []).append(dict(source_ids=ids,input_section=index))
            if retained:
                kept_text.append(' '.join(retained))
                kept_ids.append(ids)
        if not kept_text:
            continue
        section['text'] = kept_text
        section['paragraph_source_ids'] = kept_ids
        section['input_sections'] = [index]
        section['heading_source_index'] = index
        section['heading_score'] = sum(map(len, kept_text))
        previous = view['sections'][-1] if view['sections'] else None
        if (previous and previous['origin'] == 'lecture' and
                previous.get('review_status') == section.get('review_status') and
                set(i for group in previous['paragraph_source_ids'] for i in group) &
                set(i for group in kept_ids for i in group)):
            previous['text'].extend(kept_text)
            previous['paragraph_source_ids'].extend(kept_ids)
            previous['input_sections'].append(index)
            previous['original_titles'] = list(dict.fromkeys(previous.get('original_titles', [previous['title']]) + [source['title']]))
            # Use an existing heading from the section contributing the most
            # retained text. No new topical assertion is constructed here.
            if section['heading_score'] > previous['heading_score']:
                previous['title'] = source['title']
                previous['heading_source_index'] = index
                previous['heading_score'] = section['heading_score']
            _refresh(previous, locations)
        else:
            _refresh(section, locations)
            view['sections'].append(section)
    for section in view['sections']:
        if section['origin'] != 'supplement':
            _refresh(section, locations)
    audit['output_sections'] = len(view['sections'])
    return view, audit


def docx_display(value):
    """Add per-paragraph citation captions to a disposable export copy."""
    display = copy.deepcopy(value)
    for section in display['sections']:
        if section['origin'] == 'supplement':
            continue
        paragraphs = []
        for index, (text, ids, times) in enumerate(zip(
                section['text'], section['paragraph_source_ids'], section['paragraph_source_timestamps'])):
            if section['origin'] == 'source_note' and index:
                text = warning_display(text, section['text'][0])
            paragraphs.append(text)
            paragraphs.append('Source IDs: ' + ', '.join(map(str, ids)) + ' · Время: ' +
                              ', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in times))
        section['text'] = paragraphs
        if section.get('review_status') == 'needs_review':
            section['title'] += ' · needs_review'
    return display


def export_docx(value, path):
    """Export a structured DOCX after the ordinary scientific notes checks.

    ``study.py`` stays byte-for-byte unchanged because its hash is part of the
    expensive notes checkpoint key. Its existing archive protects a prior DOCX.
    """
    from app.services.study import write_docx
    view, audit = structure(value)
    label = 'DRAFT · NOT VERIFIED · needs_review' if value.get('draft') or value.get('notes_quality') != 'passed' else None
    write_docx(docx_display(view), path, draft_label=label)
    return audit

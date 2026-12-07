"""Explicit source limitations and context-only transitions, never replacement facts.

Three distinct dispositions, kept apart from model errors:
- conflated_properties: the lecture itself mixes distinct properties;
- transcript_ambiguity: the recorded speech lost words needed for the meaning;
- requires_visual_context: the meaning depends on values shown (board/slide)
  but not spoken. Nothing is inferred; such material is never "verified".
A model that fails to extract supported speech is NOT a limitation: it stays
a coverage gap. Future frame analysis may resolve requires_visual_context by
attaching visual evidence (evidence_needed names what is missing); until then
the limitation is reported as unresolved.
"""
import re
from app.models.content import SourceLimitation

ANNOUNCEMENT = re.compile(
    r'(?:(?:и\s+)?(?:а\s+)?(?:теперь|дальше|далее|последнее|и\s+последнее)\s+)?(?:давайте\s+)?'
    r'(?:рассмотрим|разбер[её]м|перейд[её]м\s+к)\s+[^\d.!?]{3,70}[.!]?', re.I)


def context_only(text):
    """Classroom transitions and topic announcements carry no assertion."""
    text = text.strip()
    if re.fullmatch(r'теперь\s+мы\s+умножим\s+две\s+матрицы[.!]?', text, re.I):
        return True
    # The bare transition "И так далее" (with or without a final dot) carries no
    # assertion (pass 10 segment 60). Only the whole normalized text matches:
    # any continuation ("И так далее умножаем ...") stays educational speech.
    if re.fullmatch(r'и так далее\.?', ' '.join(text.split()).casefold()):
        return True
    return bool(ANNOUNCEMENT.fullmatch(text)) and len(text.split()) <= 8


# Channel and farewell narration: never a learning unit or a coverage target.
NARRATION = re.compile(
    r'подпис\w*.{0,35}канал|канал.{0,25}(?:жазыл|тапсыр)|subscribe.{0,25}channel|сабақ\w*.{0,20}ұнат|'
    r'пишите\s+в\s+комментари|вопросы.{0,40}комментари|всем\s+пока|до\s+свидания|до\s+новых\s+встреч|на\s+сегодня\s+(?:это\s+)?вс[её]', re.I)


def noneducational(text):
    """Announcements, channel requests and farewells without any mathematics."""
    if context_only(text):
        return True
    return bool(NARRATION.search(text)) and not re.search(r'\d|матриц|строк|столб|элемент|числ', text, re.I)


# ---- sentence stream across ASR segments ---------------------------------
def _sentences(transcript):
    """Sentences of the whole speech with the segment IDs each one spans."""
    parts, owners, offset = [], [], 0
    for i, segment in enumerate(transcript.segments):
        if segment.needs_review or not segment.text.strip():
            continue
        text = segment.text.strip()
        parts.append(text); owners.append((offset, offset + len(text), i)); offset += len(text) + 1
    speech = ' '.join(parts); result = []
    for match in re.finditer(r'[^.!?]+[.!?]?', speech):
        sentence = match[0].strip()
        if not sentence:
            continue
        # A segment belongs to the sentence only if the sentence makes up at
        # least half of it: a stray sentence tail must not mark the
        # educational remainder of a segment as a limitation.
        result.append((sentence, _owned(owners, match.start(), match.end()), match.start(), match.end(), owners))
    return result


def _owned(owners, start, end):
    return [i for a, b, i in owners if min(b, end) - max(a, start) >= (b - a) / 2]


OPERATION = re.compile(r'\b(?:умнож\w*|дел\w*|склад\w*|вычит\w*|прибав\w*)\b', re.I)
POSITIONAL_ELEMENT = re.compile(r'\b(?:перв|втор|трет|четв[её]рт|пят)\w*\s+элемент\w*|\bэлемент\w*\s+(?:в\s+)?(?:перв|втор|трет)\w*', re.I)
RESULT_ONLY = re.compile(r'(?:и\s+)?(?:это|получим|получается|получится|будет)\s+(?:будет\s+)?(?:минус\s+)?[\w,.-]+[.!]?', re.I)
SHOWN = re.compile(r'\bвот\s+(?:так\w*|эт\w*)\s+(?:матриц\w*|результат\w*|таблиц\w*)|\bна\s+(?:доске|экране|слайде)\b', re.I)
DEICTIC_ENTRIES = re.compile(r'\b(?:этой|данной)\s+матриц\w*\b.*\b(?:все|каждый)\s+(?:числ\w*|элемент\w*)', re.I)
# A lecturer's causal claim that distributivity follows from non-commutativity.
DISTRIBUTIVITY_FROM_NONCOMMUTATIVITY = re.compile(
    r'^(?:и\s+)?(?:эти|оба|данные)\s+(?:два\s+|оба\s+)?свойств\w*\s+следу\w*\s+из\s+того,?\s+что\s+(?:у\s+нас\s+)?'
    r'не\s+(?:работает|выполняется|действует)\s+коммутативност\w*\s+относительно\s+умножени\w*', re.I)
DISTRIBUTIVITY_CORRECTION = ('Левая и правая дистрибутивность умножения матриц относительно сложения — самостоятельные свойства. '
    'Из некоммутативности умножения матриц следует лишь то, что их формулируют раздельно: при раскрытии скобок '
    'матрица остаётся с той же стороны, слева или справа. Сами эти свойства из некоммутативности не выводятся.')


def source_inaccuracies(transcript, window=6):
    """Confirmed mathematical inaccuracies of the lecturer, narrowly matched.

    Only the causal claim "these two properties follow from the failure of
    commutativity" right after the lecture introduced distributivity. Any
    other wording remains an ordinary coverage gap for review.
    """
    found = []
    for i, segment in enumerate(transcript.segments):
        if segment.needs_review or not DISTRIBUTIVITY_FROM_NONCOMMUTATIVITY.match(segment.text.strip()):
            continue
        before = ' '.join(s.text for s in transcript.segments[max(0, i - window):i] if not s.needs_review)
        if re.search(r'дистрибутив', before, re.I) and re.search(r'слева|справа', before, re.I):
            found.append(([i], 'The lecturer states that distributivity follows from non-commutativity of matrix multiplication; '
                          'this causal claim is mathematically incorrect.', 'corrected_statement'))
    return found


OWNERLESS_SIZE = re.compile(r'размер\w*\s+количеств\w*\s+строк\w*\s+количеств\w*\s+столбц\w*', re.I)


def _quantities(text):
    from app.services.numeric_evidence import mentions
    return [m for m in mentions(text) if m.role == 'quantity']


def _chunks(ids, size=3):
    ids = sorted(set(ids))
    return [ids[i:i + size] for i in range(0, len(ids), size)]


def visual_dependencies(transcript):
    """(source_ids, reason, evidence_needed) for meaning shown but not spoken."""
    found = []; sentences = _sentences(transcript)
    for index, (sentence, ids, start, end, owners) in enumerate(sentences):
        previous = sentences[index - 1] if index else None
        if (previous and len(sentence.split()) <= 5 and RESULT_ONLY.fullmatch(sentence) and _quantities(sentence)
                and OPERATION.search(previous[0]) and POSITIONAL_ELEMENT.search(previous[0])
                and len(_quantities(previous[0])) <= 1):
            # Ownership of the operation+result span as a whole ("...делим на 3. Это будет 1.").
            found.append((_owned(owners, previous[2], end), 'A spoken result of an operation on an entry addressed only by position; '
                          'the entry value was shown, not spoken.', 'board_values'))
        elif SHOWN.search(sentence):
            found.append((ids, 'The speech points to material that was shown but not described.', 'shown_material'))
        elif DEICTIC_ENTRIES.search(sentence):
            found.append((ids, 'A property of all entries of the shown matrix; the entries were not spoken.', 'board_values'))
    return found


def transcript_ambiguities(transcript):
    found = []
    for i, segment in enumerate(transcript.segments):
        if not segment.needs_review and OWNERLESS_SIZE.search(segment.text):
            found.append(([i], 'The recorded speech lists row and column counts without saying which matrix they belong to.',
                          'complete_speech'))
    return found


def limitations(transcript):
    result = []
    associative = r'(?:ассоциатив\w*|associativ\w*|терімді\w*|тіркесімді\w*)'
    distributive = r'(?:распределитель\w*|дистрибутив\w*|distributiv\w*|үлестір\w*|таралу\s+заңы)'
    pattern = associative + r'\s+(?:или|немесе|or)\s+' + distributive
    for i, segment in enumerate(transcript.segments):
        if not segment.needs_review and re.search(pattern, segment.text, re.I):
            ids = [i]
            if i + 1 < len(transcript.segments):
                following = transcript.segments[i + 1]
                if not following.needs_review and re.fullmatch(r'(?:третье\s+)?(?:это\s+)?дистрибутивность[.!]?', following.text.strip(), re.I):
                    ids.append(i + 1)
            result.append(SourceLimitation(kind='conflated_properties', source_ids=ids,
                source_quotes=[transcript.segments[j].text for j in ids], source_timestamps=[transcript.segments[j].start for j in ids],
                reason='The source conflates associativity and distributivity; adjacent bare restatement supplies no correcting definition.'))
    for kind, detections in (('transcript_ambiguity', transcript_ambiguities(transcript)),
                             ('requires_visual_context', visual_dependencies(transcript)),
                             ('source_inaccuracy', source_inaccuracies(transcript))):
        groups = [(sorted(set(ids)), reason, needed) for ids, reason, needed in detections if ids]
        # Drop a detection wholly contained in another of the same kind.
        groups = [g for g in groups if not any(set(g[0]) < set(o[0]) for o in groups)]
        for ids, reason, needed in groups:
            for chunk in _chunks(ids):
                item = SourceLimitation(kind=kind, source_ids=chunk, source_quotes=[transcript.segments[j].text for j in chunk],
                    source_timestamps=[transcript.segments[j].start for j in chunk], reason=reason, evidence_needed=needed,
                    correction=DISTRIBUTIVITY_CORRECTION if kind == 'source_inaccuracy' else '')
                if item not in result:
                    result.append(item)
    return sorted(result, key=lambda item: (item.source_ids[0], item.kind))


NOTE_LABELS = {
    'conflated_properties': {
        'ru': ('Неоднозначность формулировки источника',
               'В источнике смешаны ассоциативность и распределительный закон. Это разные свойства; по этой цитате нельзя надёжно восстановить точную формулу. Исходная формулировка: '),
        'kk': ('Дереккөздегі екіұшты тұжырым',
               'Дереккөзде терімділік пен үлестірімділік аралас берілген. Бұлар әртүрлі қасиеттер; осы дәйексөзден нақты формуланы сенімді қалпына келтіру мүмкін емес. Бастапқы тұжырым: '),
        'en': ('Ambiguous source wording',
               'The source conflates associativity and distributivity. These are distinct properties; this quotation does not establish the intended formula. Original wording: ')},
    'requires_visual_context': {
        'ru': ('Требуется визуальный контекст',
               'Значения этого примера были показаны на доске и не прозвучали в записи. Пример приведён дословно и не проверен; недостающие значения не восстанавливались. Исходная формулировка: '),
        'kk': ('Көрнекі контекст қажет',
               'Бұл мысалдың мәндері тақтада көрсетілген, жазбада айтылмаған. Мысал сөзбе-сөз келтірілді және тексерілмеді; жетіспейтін мәндер қалпына келтірілмеді. Бастапқы тұжырым: '),
        'en': ('Visual context required',
               'The values of this example were shown, not spoken. It is quoted verbatim and not verified; missing values were not reconstructed. Original wording: ')},
    'source_inaccuracy': {
        'ru': ('Неточность в формулировке лектора',
               'Формулировка лектора математически неточна и не принимается как верное утверждение. Корректно: '),
        'kk': ('Дәріскер тұжырымындағы дәлсіздік',
               'Дәріскердің тұжырымы математикалық тұрғыдан дәл емес және дұрыс тұжырым ретінде қабылданбайды. Дұрысы: '),
        'en': ('Inaccuracy in the lecturer\'s wording',
               'The lecturer\'s wording is mathematically inaccurate and is not accepted as a correct statement. Correct: ')},
    'transcript_ambiguity': {
        'ru': ('Неразборчивая запись',
               'В записи пропущены слова, необходимые для однозначного смысла; формулировка не восстанавливалась. Исходная формулировка: '),
        'kk': ('Анық емес жазба',
               'Жазбада мағынаны анықтауға қажетті сөздер түсіп қалған; тұжырым қалпына келтірілмеді. Бастапқы тұжырым: '),
        'en': ('Unclear recording',
               'The recording lacks words needed for an unambiguous meaning; the wording was not reconstructed. Original wording: ')},
}


REVIEW_LABELS = {
    'ru': ('Требует проверки', 'Этот фрагмент лекции не подтверждён: предложенная формулировка была отклонена автоматической проверкой. '
           'Материал приведён дословно и не проверен. Исходная формулировка: '),
    'kk': ('Тексеру қажет', 'Дәрістің бұл бөлігі расталмаған: ұсынылған тұжырымды автоматты тексеру қабылдамады. '
           'Материал сөзбе-сөз келтірілді және тексерілмеген. Бастапқы тұжырым: '),
    'en': ('Needs review', 'This part of the lecture is not confirmed: the proposed wording was rejected by an automatic check. '
           'The material is quoted verbatim and not verified. Original wording: ')}


DRAFT_GAP_LABELS = {
    'ru': ('Требует проверки', 'Этот фрагмент лекции не покрыт проверенными утверждениями (черновик). '
           'Материал приведён дословно и не проверен. Исходная формулировка: '),
    'kk': ('Тексеру қажет', 'Дәрістің бұл бөлігі тексерілген тұжырымдармен қамтылмаған (жоба). '
           'Материал сөзбе-сөз келтірілді және тексерілмеген. Бастапқы тұжырым: '),
    'en': ('Needs review', 'This part of the lecture is not covered by verified statements (draft). '
           'The material is quoted verbatim and not verified. Original wording: ')}


def note_sections(content, transcript):
    sections = []
    for item in getattr(content, 'source_limitations', []):
        labels = NOTE_LABELS[item.kind]
        title, prefix = labels.get(transcript.language, labels['en'])
        body = (prefix + item.correction + ' Исходная формулировка: ' if item.kind == 'source_inaccuracy' and transcript.language == 'ru'
                else prefix + item.correction + ' ' if item.kind == 'source_inaccuracy' else prefix)
        sections.append(dict(title=title, origin='source_note', text=[body + '«' + ' '.join(item.source_quotes) + '»'],
            paragraph_source_ids=[item.source_ids], source_timestamps=item.source_timestamps, source_excerpts=item.source_quotes,
            citations=[], formula='', matrix=[], result_matrix=[]))
    for item in getattr(content, 'review_dispositions', []) or []:
        title, prefix = REVIEW_LABELS.get(transcript.language, REVIEW_LABELS['en'])
        sections.append(dict(title=title, origin='source_note', text=[prefix + '«' + ' '.join(item.source_quotes) + '»'],
            paragraph_source_ids=[item.source_ids], source_timestamps=item.source_timestamps, source_excerpts=item.source_quotes,
            citations=[], formula='', matrix=[], result_matrix=[]))
    for item in getattr(content, 'draft_gaps', []) or []:
        title, prefix = DRAFT_GAP_LABELS.get(transcript.language, DRAFT_GAP_LABELS['en'])
        sections.append(dict(title=title, origin='source_note', text=[prefix + '«' + ' '.join(item.source_quotes) + '»'],
            paragraph_source_ids=[item.source_ids], source_timestamps=item.source_timestamps, source_excerpts=item.source_quotes,
            citations=[], formula='', matrix=[], result_matrix=[]))
    return sections

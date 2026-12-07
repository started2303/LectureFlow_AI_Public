"""Offline editorial proposal. Run as python -m scripts.prepare_deadline_notes."""
import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from app.services import academic_notes, notes_coverage
from scripts import review_section6 as s6

OUT = s6.QUALITY / 'v163-deadline-notes-20261119-v2'
DIAG = s6.QUALITY / 'v163-offline-quality-repair-20261118/coverage-diagnosis.json'
GROUPS = [
    ('Матрица и её обозначение', [1, 2, 4], 'Матрица — таблица элементов. В лекции рассматриваются числовые матрицы. Матрицы записывают в скобках и обозначают заглавными буквами.'),
    ('Размер и индексы', [7, 8, 9, 14, 15], 'В размере матрицы сначала указывают число строк, затем число столбцов. В обозначении элемента первый индекс указывает номер строки, второй — номер столбца. Матрица с n строками и m столбцами имеет размер n на m.'),
    ('Умножение на число', [17, 18, 19, 20, 21, 22], 'При умножении матрицы на число на него умножают каждый элемент. В примере при умножении на 2 для первых двух элементов первой строки получаются 6 и минус 12.'),
    ('Вынесение множителя', [25, 26, 27, 28, 29], 'В примере все элементы делятся на 3. Чтобы вынести множитель 3, каждый элемент делят на 3. В первой строке после деления получаются сначала 1, затем минус 2.'),
    ('Сложение', [30, 31, 32, 33, 34, 35, 36], 'Складывают матрицы одинакового размера по соответствующим элементам. В примере обе матрицы имеют три строки и два столбца. В первой строке: при сложении 3 и минус 4 получается минус 1, при сложении 1 и 3 получается 4.'),
    ('Вычитание', [39, 40, 41], 'Матрицы вычитают поэлементно. Для одной пары элементов в лекции полностью произнесено вычисление: из 3 вычитают минус 4 и получают 7.'),
    ('Матрица и вектор', [43, 44, 45], 'Матрица может состоять из одной строки или из одного столбца. Такие матрицы в лекции называются векторами.'),
    ('Первый элемент произведения', [47, 48, 49, 50, 51], 'Для первого элемента произведения выбирают первую строку первой матрицы и первый столбец второй. В примере перемножают соответствующие элементы и складывают два произведения.'),
    ('Условие умножения', [64, 65, 66, 67], 'Умножение возможно только при равенстве числа столбцов первой матрицы и числа строк второй. В примере размеры матриц — два на два и два на три.'),
    ('Транспонирование', [69, 70, 71, 72, 73, 74, 75], 'При транспонировании строки записывают как столбцы: первую строку — как первый столбец, вторую — как второй. Далее преподаватель записывает третью строку как столбец.'),
    ('Обозначение транспонирования', [76, 77, 78, 79], 'Для исходной матрицы A преподаватель называет обозначение транспонированной матрицы «A с индексом t» и указывает, что вместо t часто ставят штрих.'),
    ('Порядок множителей', [87, 88, 89, 90, 91, 92, 93], 'При раскрытии скобок матрицу, стоящую слева, оставляют слева, а стоящую справа — справа. Умножение матриц в общем случае некоммутативно. В приведённом примере после перестановки множителей произведение уже не определено.'),
    ('Двойное транспонирование', [97], 'Если дважды транспонировать одну и ту же матрицу, получится исходная матрица.'),
]


def read(path):
    return json.loads(path.read_bytes())


def file_sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record_human_decision(input_path, number, paragraphs, rows):
    """Store a reviewer's decision separately from the immutable model result."""
    proposal_path = OUT/'proposal.json'
    review_path = OUT/f'review-{number}/result.json'
    record = read(input_path)
    expected = {'reviewer', 'reviewed_at', 'choice', 'justification', 'source_ids',
                'proposal_sha256', 'review_result_sha256'}
    if not isinstance(record, dict) or set(record) != expected:
        raise ValueError('Invalid human decision fields')
    if record['proposal_sha256'] != file_sha256(proposal_path) or record['review_result_sha256'] != file_sha256(review_path):
        raise ValueError('Human decision refers to stale proposal or model review')
    if record['choice'] not in {'accept', 'reject'} or not isinstance(record['reviewer'], str) or not record['reviewer'].strip():
        raise ValueError('Explicit reviewer and accept/reject choice required')
    if not isinstance(record['justification'], str) or len(record['justification'].strip()) < 40:
        raise ValueError('Document the mathematical reason for the decision')
    try:
        timestamp = datetime.fromisoformat(record['reviewed_at'].replace('Z', '+00:00'))
        if timestamp.tzinfo is None:
            raise ValueError('Missing time zone')
    except (AttributeError, ValueError) as exc:
        raise ValueError('Review timestamp must include a time zone') from exc
    paragraph = paragraphs[number-1]
    if record['source_ids'] != paragraph['source_ids'] or len(record['source_ids']) != len(set(record['source_ids'])):
        raise ValueError('Human decision source references differ')
    saved = read(proposal_path)
    if saved['paragraphs'] != paragraphs or saved['sources'] != rows:
        raise ValueError('Prepared evidence changed')
    result = read(review_path)
    if result.get('error') or result['proposal_sha256'] != file_sha256(proposal_path) or result['binding']['issues']:
        raise ValueError('Source binding has not passed for this proposal')
    if (result.get('status') != 'needs_review' or result.get('application_allowed') is not False
            or len(result.get('scientific', [])) != 1 or result['scientific'][0].get('item_id') != 0
            or result['scientific'][0].get('verdict') not in {'incorrect', 'unclear'}):
        raise ValueError('Human decision requires one unresolved scientific critic finding')
    if (len(result['paragraphs']['paragraphs']) != 1 or result['paragraphs']['paragraphs'][0]['text'] != paragraph['text']
            or result['paragraphs']['paragraphs'][0]['source_ids'] != paragraph['source_ids']):
        raise ValueError('Reviewed paragraph differs')
    source = {i: rows[i]['quote'] for i in record['source_ids']}
    academic_notes.validate_section(academic_notes.NotesSection(title=paragraph['title'], paragraphs=[
        dict(text=paragraph['text'], source_ids=record['source_ids'])]), source, 'ru')
    output = OUT/f'review-{number}/human-decision.json'
    sealed = dict(record, status='human_review_recorded', model_verdict=result['scientific'],
                  notes_quality='needs_review', verified=False)
    with output.open('x', encoding='utf8') as stream:
        json.dump(dict(sealed, sha256=notes_coverage._digest(sealed)), stream, ensure_ascii=False, indent=2)
    return output


def build():
    transcript = read(s6.JOB / 'original-transcript.json')['segments']
    notes = read(s6.JOB / 'academic-notes.json')
    coverage = read(s6.JOB / 'notes-coverage-report.json')
    units = read(s6.JOB / 'lecture-coverage.json')['units']
    findings = read(DIAG)['unresolved']
    rows = [dict(id=i, start=s['start'], end=s['end'], quote=s['text'],
                 learning_units=[u for u in units if i in u['source_ids']],
                 unresolved=[g for g in findings if i in g['source_ids']])
            for i,s in enumerate(transcript)]
    assert sorted(i for p in coverage['passages'] for i in p['source_ids']) == list(range(104))
    assert len(rows) == 104 and len(findings) == 18
    paragraphs = []
    for title, ids, text in GROUPS:
        para = dict(text=text, source_ids=ids)
        section = academic_notes.NotesSection(title=title, paragraphs=[para])
        try:
            academic_notes.validate_section(section, {i: rows[i]['quote'] for i in ids}, 'ru')
            error = None
        except ValueError as exc:
            error = str(exc)
        paragraphs.append(dict(title=title, **para, status='needs_review', offline_error=error))
    return notes, coverage, units, rows, paragraphs


def changed_batches(notes, coverage, rows, edits):
    base = notes_coverage._paragraphs(notes)
    new = base + [dict(text=p['text'], source_ids=p['source_ids']) for p in edits]
    changed = []
    for passage in coverage['passages']:
        ids = passage['source_ids']
        batch = [dict(source_id=i, text=rows[i]['quote']) for i in ids]
        original = notes_coverage._nearby(base, set(ids), batch)
        if original != passage['notes']:
            raise ValueError('Baseline differs from saved coverage report')
        if original != notes_coverage._nearby(new, set(ids), batch):
            changed.append(ids)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review', type=int, choices=range(1, len(GROUPS)+1))
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--coverage-impact', type=int, choices=range(1, len(GROUPS)+1))
    parser.add_argument('--record-human-review', type=Path)
    args = parser.parse_args()
    notes, coverage, units, rows, paragraphs = build()
    if args.record_human_review:
        if not args.review or args.execute or args.coverage_impact:
            parser.error('Recording a human decision requires --review only')
        print(record_human_decision(args.record_human_review, args.review, paragraphs, rows))
        return
    if args.coverage_impact:
        if args.review or args.execute:
            parser.error('--coverage-impact is offline only')
        number = args.coverage_impact
        result = read(OUT/f'review-{number}/result.json')
        digest = hashlib.sha256((OUT/'proposal.json').read_bytes()).hexdigest()
        model_clear = [(f['item_id'], f['verdict']) for f in result['scientific']] == [(0, 'clear')]
        human_path = OUT/f'review-{number}/human-decision.json'
        human_accepted = False
        if human_path.is_file():
            human = read(human_path)
            sealed = {key: value for key, value in human.items() if key != 'sha256'}
            human_accepted = (human.get('sha256') == notes_coverage._digest(sealed)
                and human.get('status') == 'human_review_recorded' and human.get('choice') == 'accept'
                and isinstance(human.get('reviewer'), str) and bool(human['reviewer'].strip())
                and isinstance(human.get('justification'), str) and len(human['justification'].strip()) >= 40
                and human.get('proposal_sha256') == digest and human.get('review_result_sha256') == file_sha256(OUT/f'review-{number}/result.json')
                and human.get('source_ids') == paragraphs[number-1]['source_ids'] and human.get('verified') is False
                and human.get('notes_quality') == 'needs_review' and human.get('model_verdict') == result['scientific']
                and len(result['scientific']) == 1 and result['scientific'][0].get('item_id') == 0
                and result['scientific'][0].get('verdict') in {'incorrect', 'unclear'})
        if (result.get('error') or result['proposal_sha256'] != digest or result['binding']['issues']
                or not (model_clear or human_accepted)):
            raise ValueError('Source binding and scientific review or explicit matching human decision required')
        edits = result['paragraphs']['paragraphs']
        p = paragraphs[number-1]
        if len(edits) != 1 or edits[0]['text'] != p['text'] or not set(edits[0]['source_ids']) <= set(p['source_ids']):
            raise ValueError('Reviewed paragraph or evidence differs')
        if human_accepted:
            print('Human scientific decision:', human['reviewer'], human['reviewed_at'],
                  'model verdict:', result['scientific'][0]['verdict'], 'notes_quality: needs_review')
        print('Changed passage inputs for proposed addition:', changed_batches(notes, coverage, rows, edits))
        return
    if args.review:
        p = paragraphs[args.review-1]
        if p['offline_error']:
            raise ValueError(p['offline_error'])
        section = academic_notes.NotesSection(title=p['title'], paragraphs=[dict(text=p['text'], source_ids=p['source_ids'])])
        source = {i: rows[i]['quote'] for i in p['source_ids']}
        saved = read(OUT/'proposal.json')
        if saved['paragraphs'] != paragraphs or saved['sources'] != rows:
            raise ValueError('Prepared evidence changed')
        print('One paragraph. Binding <=2 attempts, critic <=2 attempts.')
        if args.execute:
            s6.review(section, source, OUT/f'review-{args.review}', proposal_sha256=hashlib.sha256((OUT/'proposal.json').read_bytes()).hexdigest())
        return
    if args.execute:
        parser.error('--execute requires --review')
    s6result = read(s6.OUTPUT/'result.json')
    assert s6result['proposal_sha256'] == s6.SHA
    changed = changed_batches(notes, coverage, rows, [p for p in paragraphs if not p['offline_error']])
    OUT.mkdir(exist_ok=False)
    proposal = dict(status='needs_review', application_allowed=False, base_notes_key=notes['key'],
                    paragraphs=paragraphs, sources=rows, section6_proposal=read(s6.REVISION),
                    section6_review=s6result, hypothetical_append_changed_batches=changed)
    (OUT/'proposal.json').write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding='utf8')
    lines=['# Матрицалар. Конспект жобасын тексеру', '',
           'Бастапқы 104 үзіндінің бәрі есепке алынды. Презентация бойынша 83 оқу бірлігінің 50-і қамтылған, 9-ы жетіспейді, 2-еуінің мағынасы екіұшты, 22-сі тексеруді қажет етеді. Конспект бойынша 18 салыстыру шешілмеген. Бұл екі есептің сандарын қосуға болмайды.',
           '', '## Конспект жобасы', 'Орысша тұжырымдар дәрістің бастапқы тілінде берілді. Әр абзац үшін дереккөз бен ғылыми мазмұн әлі тексерілуі керек.']
    for p in paragraphs:
        lines.extend(['', '### '+p['title'], p['text'], f"Дереккөздер: {p['source_ids']}"])
        if p['offline_error']: lines.append('Автоматты тексеру қабылдамады: '+p['offline_error'])
    lines.extend(['','## Басым мәселелер',
        '1. Ғылыми дәлдік. 6-бөлімнің үш абзацы да ашық күйде. Көбейтіндінің сандық элементтері ауызша берілмеген. 99–101 үзінділеріндегі тақта жазуын дұрыс математикалық түсіндірмеден бөлек сақтау керек.',
        '2. Толықтық. Жетіспейтін және екіұшты оқу бірліктерін төмендегі дәйексөздермен салыстырыңыз. Кестеде мысалдың жауабы айтылса да, бастапқы матрица элементтерін одан қалпына келтіруге болмайды.',
        '3. Белгілеу. 8–9 үзінділер индекс ретін анықтайды. 11-дегі жаңылыс айтылған сөзді жалпы ереже ретінде қолдануға болмайды. 76–79 үзінділерінде әріп пен штрих ауызша сипатталған.',
        '', '## Адамның шешімін қажет ететін алты тармақ',
        'Әр тармақ бойынша ұсынысты қабылдау, қабылдамау немесе қосымша тексеруге қалдыру мүмкін. Қазір алтауы да тексеруді күтеді.',
        '- C24 (42): аудиторияға арналған сөзді слайдтан алып тастауға бола ма? Сол үзіндідегі сандар бөлек есепте қалады.',
        '- C42 (41–42): азайту мысалының барлық элементін кадрмен салыстыру керек. Ауызша толық берілгені — 3 − (−4) = 7.',
        '- C27 (85): тақтадағы λ(AB) = (λA)B = A(λB) және A(BC) = (AB)C қасиеттерін жеке растау керек.',
        '- C28 (80–86): бес қасиеттің тізімін тақтамен салыстыру керек. Матрицаларды көбейтуге ауыстырымдылық қасиетін телуге болмайды.',
        '- C57 (98): λ туралы сөздің (λA)ᵀ формуласына қатысты екенін кадрдан растау керек.',
        '- C58 (99–101): оқытушының (AB)′ = A′B′ жазуын жеке келтіру керек. Жалпы заң (AB)ᵀ = BᵀAᵀ — ғылыми түсіндірме.',
        '', '## Дәрістің оқу бірліктері мен дәйексөздері'])
    for status,label in [('missing','Жетіспейді'),('source_ambiguity','Екіұшты'),('needs_review','Тексеру қажет'),('covered','Қамтылған')]:
        lines.extend(['','### '+label])
        for unit in units:
            if unit['status']==status:
                lines.append('- '+unit['title']+' — '+' '.join(f"№{i} ({rows[i]['start']} с): «{rows[i]['quote']}»" for i in unit['source_ids']))
    lines.extend(['','## Конспект бойынша шешілмеген 18 салыстыру'])
    for g in read(DIAG)['unresolved']:
        lines.append(f"- №{g['source_ids']} — «{g['source_quote']}». Конспектегі жақын үзінді: «{g['closest_note_quote']}».")
    (OUT/'REPORT.kk.md').write_text('\n'.join(lines)+'\n', encoding='utf8')
    print(Counter(u['status'] for u in units), 'offline errors', [(p['title'],p['offline_error']) for p in paragraphs if p['offline_error']])


if __name__ == '__main__':
    main()

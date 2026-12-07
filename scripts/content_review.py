"""Build an offline human review page and record explicit decisions separately.

Neither command changes the lecture, checkpoints, approval checklist or status.
"""
import argparse
import base64
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.prepare_content_approval import REVISION, SCIENTIFIC, SOURCE_JOB, approval_plan

CHECKLIST = ROOT / 'data/quality/v163-content-approval-20261110-v3/approval-checklist.json'
OUTPUT = ROOT / 'data/quality/v163-content-review-20261110-v4'
PREVIOUS_DECISIONS = ROOT / 'data/quality/v163-content-review-20261110-v2/review-decisions.json'
IDS = ('C24', 'C42', 'C27', 'C28', 'C57', 'C58')
FRAME_PATHS = {
    'C24': (42,),
    'C42': (41, 42),
    'C27': (85,),
    'C28': (86,),
    'C57': (98,),
    'C58': (99, 100, 101),
}
TEMPORAL_SOURCES = {41:201.65,42:208.34,85:420.71,86:424.83,
    98:485.95,99:490.93,100:495.91,101:499.77}
PROBLEMS = {
    'C24': 'Обращение к аудитории не является учебным утверждением. В том же сегменте есть незавершённый числовой пример: исключение фразы не закрывает coverage source 42.',
    'C42': 'Устная цитата даёт лишь часть вычисления. Полная матрица видна на кадре, но визуальная привязка ещё не принята source/scientific проверками.',
    'C27': 'Речь объединяет свойства 4 и 5. Qwen ошибочно отверг ассоциативность матричного произведения. Две предложенные формулировки пока отклоняются numeric evidence_guard: «первому/второму» и «трёх» отсутствуют в устной цитате 85.',
    'C28': 'Речь говорит о пяти свойствах без их перечисления; Qwen выбрал только эту общую фразу. Полный список есть на доске и требует явной визуальной привязки.',
    'C57': 'В речи не названо транспонирование. Формула №9 есть на доске; тип транспонирования и source binding необходимо подтвердить.',
    'C58': 'Доска содержит неверную как общий закон запись произведения. Сегменты 99–100 остаются needs_review и не являются подтверждённым доказательством.',
}
CONFIRMED = {
    'C24': 'Qwen классифицировал только фразу «принцип вам понятен» как non_academic; её дословное наличие в source 42 подтверждено.',
    'C42': 'Кадр 210 с показывает два операнда и результат вычитания матриц; шесть поэлементных разностей проверены арифметически. Это визуальное свидетельство, не принятое автоматически как claim.',
    'C27': 'На доске №4: λ(AB)=(λA)B=A(λB); №5: A(BC)=(AB)C. Второе тождество верно для согласованных размеров: обе стороны имеют элементы ΣₖΣₗ AᵢₖBₖₗCₗⱼ. Умножение матриц обычно не коммутативно.',
    'C28': 'Кадр 410 с показывает ровно свойства №1–5: коммутативность и ассоциативность сложения, распределительность скаляра, совместимость скаляра с произведением, ассоциативность произведения. Коммутативность произведения в список не входит.',
    'C57': 'На кадре 490 с видно №9: (λA)′=λA′ в разделе обычного транспонирования. Проверка кадра не повышает научный статус.',
    'C58': 'На кадре 490/502 с видно исходное №11: (AB)′=A′B′. Общий математический закон имеет обратный порядок: (AB)ᵀ=BᵀAᵀ при согласованных размерах.',
}
CORRECTIONS = {
    'C24': 'Предложение: убрать только обращение к аудитории из учебных слайдов; сохранить оба исходных occurrences и отдельную проблему покрытия чисел source 42.',
    'C42': 'Предложение: отдельное визуально привязанное описание вычитания после подтверждения человеком и штатных source/scientific проверок; транскрипт не переписывать.',
    'C27': 'Предложение: разделить свойства №4 и №5, сохранить порядок множителей и ложный verdict Qwen в аудите. До применения нужен проверенный способ связать доску с source 85 и повторно пройти numeric evidence_guard без его обхода.',
    'C28': 'Предложение: ограничить сравнение пятью показанными на доске свойствами после явного решения о визуальной привязке; не переносить аналогию на AB=BA.',
    'C57': 'Предложение: уточнить свойство обычного транспонирования после подтверждения связи кадра №9 с source 98 и обязательных проверок.',
    'C58': 'Предложение: сохранить ошибочную запись преподавателя в source_inaccuracy; отдельно дать правильный закон как независимое математическое пояснение, не как слова преподавателя.',
}


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def review_inputs():
    checklist = json.loads(CHECKLIST.read_text(encoding='utf-8'))
    revision = json.loads(REVISION.read_text(encoding='utf-8'))
    result = json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    cache = json.loads((REVISION.parent/'original-cache-check.json').read_text(encoding='utf-8'))
    expected = approval_plan(revision, result, cache)
    for key in ('checklist', 'runtime_gate_probes', 'budget_preflight', 'snapshot', 'cache_compatibility'):
        if checklist[key] != expected[key]:
            raise ValueError('Saved approval checklist differs from validated inputs: '+key)
    if [row['decision_id'] for row in checklist['checklist']] != list(IDS):
        raise ValueError('Decision order or inventory changed')
    for path, digest in revision['provenance']['input_sha256'].items():
        if file_hash(ROOT/path) != digest:
            raise ValueError('Changed source input: '+path)
    provenance = checklist['provenance']
    if (provenance['content_revision_sha256'] != file_hash(REVISION) or
            provenance['source_result_sha256'] != file_hash(SOURCE_JOB/'result.json') or
            provenance['cache_report_sha256'] != file_hash(REVISION.parent/'original-cache-check.json') or
            provenance['scientific_revision_sha256'] != file_hash(SCIENTIFIC)):
        raise ValueError('Saved checklist provenance no longer matches source files')
    frame_hashes = dict(revision['provenance']['frame_sha256'])
    frame_hashes.update({str(SCIENTIFIC.parent/item['path']): item['sha256']
        for item in revision['provenance']['scientific_frame_sha256']})
    for raw, expected_hash in frame_hashes.items():
        if file_hash(Path(raw) if Path(raw).is_absolute() else ROOT/raw) != expected_hash:
            raise ValueError('Changed visual evidence: '+raw)
    if checklist['accepted_changed_decisions'] or checklist['snapshot']['created']:
        raise ValueError('Review page requires pending, unapplied decisions')
    return checklist, revision


def _image(decision_id):
    images=[]
    for source_id in FRAME_PATHS[decision_id]:
        path = OUTPUT/'temporal-frames'/f'source-{source_id}.jpg'
        encoded = base64.b64encode(path.read_bytes()).decode('ascii')
        images.append(f'<img src="data:image/jpeg;base64,{encoded}" alt="Сохранённый кадр для {decision_id}, source {source_id}">'
            f'<figcaption>Кадр {TEMPORAL_SOURCES[source_id]:.2f} с внутри source {source_id}; визуально прочитан, статус источника не повышен.</figcaption>')
    if decision_id == 'C42':
        path=REVISION.parent/'frames/at-210.jpg'
        encoded=base64.b64encode(path.read_bytes()).decode('ascii')
        images.append(f'<img src="data:image/jpeg;base64,{encoded}" alt="Полный пример вычитания в source 42">'
            '<figcaption>Кадр 210 с внутри source 42: полный записанный результат, арифметика проверена отдельно.</figcaption>')
    return ''.join(images)


def _matmul(a,b):
    if not a or not b or len(a[0]) != len(b) or any(len(row)!=len(a[0]) for row in a) or any(len(row)!=len(b[0]) for row in b):
        raise ValueError('Incompatible matrix dimensions')
    return [[sum(a[i][k]*b[k][j] for k in range(len(b))) for j in range(len(b[0]))]
        for i in range(len(a))]


def _transpose(a):
    return [list(row) for row in zip(*a)]


def _scale(a, scalar):
    return [[scalar*value for value in row] for row in a]


def _add(a,b):
    if len(a)!=len(b) or any(len(left)!=len(right) for left,right in zip(a,b)):
        raise ValueError('Incompatible matrix addition dimensions')
    return [[x+y for x,y in zip(left,right)] for left,right in zip(a,b)]


def evidence_audit(checklist, revision):
    """Check exact time containment and arithmetic; image reading remains review."""
    from app.models.content import VerifiedLecture
    from app.models.schemas import Transcript
    from app.services.lecture_coverage import analyze as coverage_analyze
    from app.services.source_disposition import noneducational
    result=json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    transcript=result['transcript']['segments']
    content=VerifiedLecture.model_validate(result['notes_source_content'])
    without_audience=content.model_copy(deep=True)
    without_audience.claims=[claim for claim in without_audience.claims if claim.id not in {24,25}]
    coverage=coverage_analyze(without_audience,Transcript.model_validate(result['transcript']))
    source_42_units=[row for row in coverage['units'] if 42 in row['source_ids']]
    if not source_42_units or any(row['status']!='missing' for row in source_42_units):
        raise ValueError('Excluding the audience phrase unexpectedly hides source 42 coverage')
    source_manifest=json.loads((SCIENTIFIC.parent/'manifest.json').read_text(encoding='utf-8'))
    video_hash=file_hash(SOURCE_JOB/'input.mp4')
    if video_hash!=source_manifest['input_sha256']['input.mp4']:
        raise ValueError('Saved video no longer matches scientific revision provenance')
    temporal_manifest=json.loads((OUTPUT/'temporal-frame-manifest.json').read_text(encoding='utf-8'))
    if temporal_manifest['video_sha256']!=video_hash or temporal_manifest['source_timestamps']!={
            str(i):at for i,at in TEMPORAL_SOURCES.items()}:
        raise ValueError('Temporal frame manifest differs from saved video or selection policy')
    saved=json.loads(PREVIOUS_DECISIONS.read_text(encoding='utf-8'))
    if (saved['status']!='recorded_for_review' or saved['application_allowed'] or
            saved['content_snapshot_created'] or saved['source_checklist_sha256']!=file_hash(CHECKLIST) or
            [row['decision_id'] for row in saved['decisions']]!=list(IDS) or
            any(row['choice']!='needs_review' or row['evidence_confirmed'] for row in saved['decisions'])):
        raise ValueError('Saved human decisions changed or imply approval')
    frames=[]
    for source_id,at in TEMPORAL_SOURCES.items():
        segment=transcript[source_id]
        if not segment['start']<=at<segment['end']:
            raise ValueError(f'Temporal frame {source_id} is outside the source segment')
        path=OUTPUT/'temporal-frames'/f'source-{source_id}.jpg'
        if file_hash(path)!=temporal_manifest['frame_sha256'][str(source_id)]:
            raise ValueError(f'Temporal frame {source_id} changed since extraction')
        frames.append(dict(source_id=source_id,at=at,source_start=segment['start'],
            source_end=segment['end'],source_quote=segment['text'],frame_sha256=file_hash(path),
            match='frame_timestamp_inside_segment',
            visual_formula_status='agent_observed_not_human_approved'))
    example=revision['source_42']['visual_example']
    a,b,expected=(example[key] for key in ('A','B','A_minus_B'))
    subtraction=[[x-y for x,y in zip(left,right)] for left,right in zip(a,b)]
    if len(a)!=3 or any(len(row)!=2 for row in a+b+expected) or subtraction!=expected:
        raise ValueError('Visual subtraction example fails deterministic arithmetic')
    addition=_add(a,b)
    if addition!=[[-1,4],[8,2],[-1,4]]:
        raise ValueError('Visible board addition example fails deterministic arithmetic')
    ma=[[1,2,0],[0,1,3]];mb=[[1,0],[2,1],[0,1]];mc=[[2,1],[0,1]];scalar=-2
    add_a=[[1,2],[3,4]];add_b=[[2,0],[1,3]];add_c=[[0,1],[4,2]]
    addition_commutative=_add(add_a,add_b)==_add(add_b,add_a)
    addition_associative=_add(_add(add_a,add_b),add_c)==_add(add_a,_add(add_b,add_c))
    scalar_distributive=_scale(_add(add_a,add_b),scalar)==_add(_scale(add_a,scalar),_scale(add_b,scalar))
    ab=_matmul(ma,mb)
    scalar_compatible=(_scale(ab,scalar)==_matmul(_scale(ma,scalar),mb)==_matmul(ma,_scale(mb,scalar)))
    associative=_matmul(ma,_matmul(mb,mc))==_matmul(ab,mc)
    if not scalar_compatible or not associative:
        raise ValueError('Matrix properties #4/#5 failed independent sample check')
    ta=[[1,2],[0,1]];tb=[[1,0],[3,1]]
    reversed_order=_transpose(_matmul(ta,tb))==_matmul(_transpose(tb),_transpose(ta))
    same_order_false=_transpose(_matmul(ta,tb))!=_matmul(_transpose(ta),_transpose(tb))
    scalar_transpose=_transpose(_scale(ta,scalar))==_scale(_transpose(ta),scalar)
    if not all((addition_commutative,addition_associative,scalar_distributive,
                reversed_order,same_order_false,scalar_transpose)):
        raise ValueError('Transpose property check failed')
    old_visual=json.loads((SOURCE_JOB/'visual-evidence/report.json').read_text(encoding='utf-8'))
    legacy=[]
    for frame in old_visual['frames']:
        if frame['at'] in (410,490):
            legacy.append(dict(at=frame['at'],candidate_source_ids=frame['source_ids'],
                off_interval_source_ids=[i for i in frame['source_ids']
                    if not transcript[i]['start']<=frame['at']<transcript[i]['end']]))
    return dict(status='needs_review',application_allowed=False,content_snapshot_created=False,
        saved_decisions_sha256=file_hash(PREVIOUS_DECISIONS),
        decisions=[dict(decision_id=row['decision_id'],choice=row['choice'],
            evidence_confirmed=row['evidence_confirmed'],note=row['note']) for row in saved['decisions']],
        video_sha256=video_hash,temporal_frames=frames,legacy_visual_candidates=legacy,
        mathematical_checks=dict(source_42_subtraction=dict(operands=[a,b],computed=subtraction,passed=True),
            board_addition=dict(computed=addition,displayed=[[-1,4],[8,2],[-1,4]],passed=True),
            property_1_addition_commutative=addition_commutative,
            property_2_addition_associative=addition_associative,
            property_3_scalar_distributive=scalar_distributive,
            property_4_scalar_compatibility=scalar_compatible,
            property_5_matrix_associativity=associative,
            property_5_formal_index_proof=revision['formal_adjudication']['index_proof'],
            property_9_scalar_transpose=scalar_transpose,
            transpose_reversed_order=reversed_order,
            lecturer_same_order_counterexample=dict(A=ta,B=tb,
                correct=_transpose(_matmul(ta,tb)),wrong=_matmul(_transpose(ta),_transpose(tb)),
                original_board=revision['transpose_product']['original_board'],
                separate_correction=revision['transpose_product']['correction'])),
        source_statuses=dict(source_42='requires_visual_context',source_99='needs_review',
            source_100='needs_review',source_101='source_inaccuracy_needs_review'),
        audience_claim=dict(source_id=42,phrase='принцип вам понятен',
            phrase_present='принцип вам понятен' in transcript[42]['text'],
            whole_segment_noneducational=noneducational(transcript[42]['text']),
            coverage_without_audience_claims=[row['status'] for row in source_42_units],
            safe_slide_exclusion_requires_coverage_of_numeric_example=True),
        limitation='Frame timestamps and arithmetic are checked; visual formula reading and educational source binding are not automatically approved.')


def render(checklist, revision, audit):
    cards = []
    for row in checklist['checklist']:
        decision_id = row['decision_id']
        saved_decision=next(item for item in audit['decisions'] if item['decision_id']==decision_id)
        claims = ''.join('<li><b>claim {}</b> — {}{}</li>'.format(
            item['id'], escape(item['text']),
            ' (duplicate_of {})'.format(item['duplicate_of']) if item['duplicate_of'] is not None else '')
            for item in row['original_claims']) or '<li>Нового исходного claim нет: рассматривается пробел source 42.</li>'
        quotes = ''.join('<li><b>source {} · {:.2f} с</b><blockquote>{}</blockquote>{}</li>'.format(
            ref['source_id'], ref['start'], escape(ref['quote']),
            ' <strong>needs_review</strong>' if ref['needs_review'] else '')
            for ref in row['source_references'])
        extra = ''
        if decision_id == 'C27':
            probes = {item['candidate_id']: item for item in checklist['runtime_gate_probes']}
            extra = '<p class="gate">Numeric evidence_guard: 27-scalar — {}; 27-associative — {}. Оба кандидата проходят source_vocabulary_guard. Устная цитата не содержит порядковых/количества; изображение пока не участвует в этом guard.</p><p><b>Варианты source binding:</b> (1) только речь source 85 подтверждает общую фразу, но не отдельные формулы и числовые роли; (2) явно принять чтение доски №4/№5 как отдельное визуальное свидетельство и обеспечить его штатную проверку без обхода numeric/formula guards; (3) оставить подробные формулировки needs_review, пока такой путь не готов. Замена текста лишь ради прохождения guard не является принятием доказательства.</p>'.format(
                escape(probes['27-scalar']['evidence_guard']),
                escape(probes['27-associative']['evidence_guard']))
        if decision_id == 'C58':
            transpose = revision['transpose_product']
            extra = '<p class="gate"><b>Доска преподавателя, исходная ошибка:</b> {}<br><b>Отдельное математическое исправление:</b> {}<br>Происхождение исправления: {}; статус: {}. Это не цитата преподавателя.</p>'.format(
                escape(transpose['original_board']), escape(transpose['correction']),
                escape(transpose['correction_origin']), escape(transpose['correction_status']))
        cards.append(f'''<section class="decision" id="{decision_id}">
<h2>{decision_id} · source {', '.join(str(r['source_id']) for r in row['source_references'])}</h2>
<div class="columns"><div><h3>Слова преподавателя</h3><ul>{claims}</ul><details><summary>Полные цитаты и времена источников</summary><ul>{quotes}</ul></details></div>
<figure>{_image(decision_id)}<figcaption>Кадры извлечены из сохранённого видео внутри интервала соответствующей реплики. Изображения встроены в HTML.</figcaption></figure></div>
<div class="facts"><h3>Подтверждённые сведения</h3><p>{escape(CONFIRMED[decision_id])}</p></div>
<div class="issue"><h3>Обнаруженная проблема</h3><p>{escape(PROBLEMS[decision_id])}</p></div>
<div class="correction"><h3>Научное / редакторское предложение</h3><p>{escape(CORRECTIONS[decision_id])}</p><p><b>Риск и необходимая проверка:</b> {escape(row['risk_or_required_check'])}</p>{extra}</div>
<p><b>Уже сохранённое решение пользователя:</b> {escape(saved_decision['choice'])}, evidence_confirmed=false. {escape(saved_decision['note'])}</p>
<fieldset><legend>Новое явное решение по {decision_id}</legend>
<label><input type="radio" name="choice-{decision_id}" value="accept"> Accept — согласен с предложенным направлением; применение всё равно запрещено до gates</label>
<label><input type="radio" name="choice-{decision_id}" value="reject"> Reject — не согласен</label>
<label><input type="radio" name="choice-{decision_id}" value="needs_review"> Needs Review — требуется дальнейшее изучение</label>
<label><input type="checkbox" id="checked-{decision_id}"> Я лично сверил(а) цитаты, время и кадр</label>
<label>Обоснование / замечание <textarea id="note-{decision_id}" rows="2" maxlength="2000"></textarea></label>
</fieldset></section>''')
    checklist_hash = file_hash(CHECKLIST)
    budget = checklist['budget_preflight']
    payload = json.dumps({'schema_version':1,'checklist_sha256':checklist_hash,'decision_ids':IDS}, ensure_ascii=False)
    payload = payload.replace('<', '\\u003c')
    return '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LectureFlow AI · Content Review V16.3</title><style>
:root{color-scheme:light;font:16px/1.55 system-ui,sans-serif}body{max-width:1120px;margin:auto;padding:2rem;color:#18232d;background:#fafaf8}h1{font-size:2rem;line-height:1.2}h2{border-top:2px solid #263d50;padding-top:1.4rem}h3{font-size:1rem;margin-bottom:.3rem}p{margin-top:.3rem}header,.summary{border-bottom:1px solid #bcc7ce;padding-bottom:1rem}.warning{background:#f5e9dc;padding:1rem;border-left:4px solid #925522}.columns{display:grid;grid-template-columns:1fr 1fr;gap:1.5rem}figure{margin:0}img{max-width:100%;height:auto;border:1px solid #b4bec5}figcaption{font-size:.86rem;color:#4b5963}blockquote{margin:.4rem 0 .8rem 1rem}.facts,.issue,.correction{padding:.65rem 1rem;margin:.7rem 0}.facts{background:#e7f0ea}.issue{background:#f5e9dc}.correction{background:#eaf0f5}.gate{font-size:.92rem;overflow-wrap:anywhere}fieldset{display:grid;gap:.6rem;border:1px solid #aab7bf;padding:1rem}fieldset label{display:block}textarea{display:block;width:100%;box-sizing:border-box}button{font:inherit;padding:.6rem 1rem;background:#263d50;color:white;border:0;cursor:pointer}button:focus,input:focus,textarea:focus{outline:2px solid #925522}#message{min-height:1.5rem;color:#8a2e1f}summary{cursor:pointer}code{overflow-wrap:anywhere}@media(max-width:700px){body{padding:1rem}.columns{grid-template-columns:1fr}}
</style></head><body><header><h1>LectureFlow AI · проверка содержания</h1><p>V16.3 · шесть решений · исходные claims и визуальные свидетельства. Файл работает локально без сети.</p><p class="warning"><b>0/6 утверждено.</b> Выбор Accept в форме только фиксирует решение для дальнейшей проверки. Он не создаёт content snapshot, не меняет needs_review и не разрешает VERIFIED/PPTX.</p></header>
<main><section class="summary"><h2>Состояние перед генерацией</h2><p>Кеш исходного content: concepts и academic — hit; исходные notes drafts — 10/10. Для изменённого content старые notes и coverage не валидны. Прямо затронуты passages 4, 9, 10, глобальный digest меняет ключи всех 10 генераций.</p><p>Budget preflight: <b>''' + escape(budget['status']) + '''</b>. Минимум ''' + str(budget['minimum_notes_generation_calls']) + ''' новых вызовов Qwen на notes generation; исторический сценарий 10 + 18 + 94 = ''' + str(budget['historical_scenario_total_before_slides']) + ''' до слайдов при лимите ''' + str(budget['max_llm_requests']) + '''. Это сценарий риска, не прогноз. Exact-key cache hits и стоимость слайдов неизвестны; повторная валидация обязательна.</p><p>Sources 99–100 сохраняют needs_review; source 101 содержит ошибочную общую формулу. Старый план слайдов не валидирует новую версию.</p></section>
<section><h2>Что сняла офлайн-проверка</h2><p>Кадры 201,65; 208,34; 420,71; 424,83; 485,95; 490,93; 495,91; 499,77 с извлечены из исходного сохранённого видео <b>внутри</b> интервалов соответствующих source IDs. Это точнее старого списка кандидатов ±10 с, который включал source 85 в кадр 410 с и source 98/101 в кадр 490 с вне их собственных интервалов. Визуальное содержание кадров прочитано при подготовке отчёта, но не одобрено пользователем; машинный OCR формулы достоверно не распознал.</p><p>Программно проверены шесть разностей и сложение матриц с доски, свойства №1–5 и №9 на конкретных матрицах, а также контрпример к исходной записи №11 и правильный обратный порядок. Конечные примеры дополняют формальное доказательство, но не подменяют source/scientific gates. Полные хеши и интервалы: <code>temporal-evidence.json</code>.</p></section>
<section><h2>Безопасное сокращение повторной работы</h2><p>Допускается повторное использование только точных cache-key совпадений notes coverage и generated responses с действующей повторной валидацией. Семь непосредственно неизменённых notes passages можно рассмотреть для отдельной проверяемой миграции лишь после доказательства идентичности каждого входа и повторного прохождения всех checks; такой миграции сейчас нет. До inference нужен новый budget preflight по фактически принятому snapshot с резервом под слайды. Лимит 120 и quality gates остаются неизменными.</p></section>
''' + '\n'.join(cards) + '''</main><footer><h2>Сохранить решения</h2><label>Имя проверяющего <input id="reviewer" maxlength="120" autocomplete="name"></label><p>Выберите один вариант для каждого пункта. Для Accept отметьте личную проверку источника; для Accept и Reject напишите обоснование.</p><button type="button" id="download">Скачать JSON решений</button><p id="message" role="alert"></p><p>После скачивания запустите локальный валидатор из папки проекта: <code>.\\.venv\\Scripts\\python.exe scripts\\content_review.py validate &lt;путь-к-загруженному-JSON&gt;</code>. Он сохраняет запись отдельно в новой папке и не применяет правки. Имя проверяющего вводится вручную и не удостоверяет личность.</p></footer>
<script>const META = ''' + payload + ''';
document.getElementById('download').addEventListener('click',()=>{
  const message=document.getElementById('message');message.textContent='';
  const reviewer=document.getElementById('reviewer').value.trim();if(!reviewer){message.textContent='Укажите имя проверяющего.';return;}
  const decisions=[];
  for(const id of META.decision_ids){
    const selected=document.querySelector('input[name="choice-'+id+'"]:checked');
    if(!selected){message.textContent='Выберите решение для '+id;return;}
    const note=document.getElementById('note-'+id).value.trim();
    const evidence_confirmed=document.getElementById('checked-'+id).checked;
    if(selected.value==='accept'&&!evidence_confirmed){message.textContent='Подтвердите личную проверку источника для '+id;return;}
    if(selected.value!=='needs_review'&&!note){message.textContent='Укажите обоснование для '+id;return;}
    decisions.push({decision_id:id,choice:selected.value,evidence_confirmed,note});
  }
  const record={schema_version:META.schema_version,checklist_sha256:META.checklist_sha256,reviewer,reviewed_at:new Date().toISOString(),decisions};
  const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)+'\\n'],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='content-review-decisions.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  message.textContent='JSON скачан. Запустите валидатор; статус содержания не изменён.';
});</script></body></html>'''


def validate_decisions(record, checklist_hash):
    if not isinstance(record, dict) or set(record) != {'schema_version','checklist_sha256','reviewer','reviewed_at','decisions'}:
        raise ValueError('Invalid decision record fields')
    if record['schema_version'] != 1 or record['checklist_sha256'] != checklist_hash:
        raise ValueError('Decision record refers to a different approval checklist')
    if not isinstance(record['reviewer'], str) or not 1 <= len(record['reviewer'].strip()) <= 120:
        raise ValueError('Reviewer name is required')
    try:
        when = datetime.fromisoformat(record['reviewed_at'].replace('Z','+00:00'))
        if when.tzinfo is None:
            raise ValueError('Time zone is required')
    except (AttributeError, ValueError) as exc:
        raise ValueError('Invalid reviewed_at timestamp') from exc
    rows = record['decisions']
    if not isinstance(rows, list) or [row.get('decision_id') for row in rows if isinstance(row,dict)] != list(IDS) or len(rows) != len(IDS):
        raise ValueError('All six decisions must be present exactly once in checklist order')
    for row in rows:
        if set(row) != {'decision_id','choice','evidence_confirmed','note'} or row['choice'] not in {'accept','reject','needs_review'}:
            raise ValueError('Invalid decision choice or fields')
        if not isinstance(row['evidence_confirmed'],bool) or not isinstance(row['note'],str) or len(row['note']) > 2000:
            raise ValueError('Invalid evidence confirmation or note')
        if row['choice']=='accept' and not row['evidence_confirmed']:
            raise ValueError('Accept requires personal source confirmation')
        if row['choice']!='needs_review' and not row['note'].strip():
            raise ValueError('Accept and Reject require a reason')
    return {'schema_version':1,'status':'recorded_for_review','application_allowed':False,
        'content_snapshot_created':False,'source_checklist_sha256':checklist_hash,
        'recorded_at_utc':datetime.now(timezone.utc).isoformat(),
        'reviewer':record['reviewer'].strip(),'reviewed_at':record['reviewed_at'],'decisions':rows}


def build(output=OUTPUT):
    if output.exists() and ((output/'CONTENT_REVIEW.html').exists() or (output/'temporal-evidence.json').exists()):
        raise FileExistsError('Review output already exists; never overwrite prior work')
    checklist, revision = review_inputs()
    audit=evidence_audit(checklist,revision)
    markup = render(checklist, revision, audit)
    if not output.exists():output.mkdir(parents=True,exist_ok=False)
    with (output/'temporal-evidence.json').open('x',encoding='utf-8') as stream:
        json.dump(audit,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    with (output/'CONTENT_REVIEW.html').open('x',encoding='utf-8') as stream:
        stream.write(markup)
    return output/'CONTENT_REVIEW.html'


def save(input_path, output=OUTPUT/'review-decisions.json'):
    if output.resolve().parent != OUTPUT.resolve() or output.exists():
        raise ValueError('Decision output must be a new file in the isolated review folder')
    review_inputs()
    record = json.loads(input_path.read_text(encoding='utf-8'))
    validated = validate_decisions(record,file_hash(CHECKLIST))
    with output.open('x',encoding='utf-8') as stream:
        json.dump(validated,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return output


def prepare_visual_bindings():
    """Stage exact candidate formula spans; every saved choice stays pending."""
    from app.services.visual_grounding import VisualWitness,assess_visual_claim,assess_audience_exclusion
    output_path=OUTPUT/'visual-bindings.pending-v2.json'
    if output_path.exists():
        raise FileExistsError('Visual candidate file already exists')
    checklist,revision=review_inputs()
    saved=json.loads(PREVIOUS_DECISIONS.read_text(encoding='utf-8'))
    result=json.loads((SOURCE_JOB/'result.json').read_text(encoding='utf-8'))
    video=SOURCE_JOB/'input.mp4'
    board_five=('1) A+B=B+A; 2) (A+B)+C=A+(B+C); 3) λ(A+B)=λA+λB; '
        '4) λ(AB)=(λA)B=A(λB); 5) A(BC)=(AB)C')
    specs=[
        ('C42-subtraction','C42',42,210.0,REVISION.parent/'frames/at-210.jpg',
         '[[3,1],[6,-2],[4,5]]-[[-4,3],[2,4],[-5,-1]]=[[7,-2],[4,-6],[9,6]]'),
        ('C27-scalar','C27',85,420.71,OUTPUT/'temporal-frames/source-85.jpg',
         'λ(AB)=(λA)B=A(λB)'),
        ('C27-associative','C27',85,420.71,OUTPUT/'temporal-frames/source-85.jpg',
         'A(BC)=(AB)C'),
        ('C28-five-properties','C28',86,424.83,OUTPUT/'temporal-frames/source-86.jpg',
         'Эти пять свойств такие же, как и для обычных чисел',board_five),
        ('C57-scalar-transpose','C57',98,485.95,OUTPUT/'temporal-frames/source-98.jpg',
         "(λA)'=λA'"),
        ('C58-lecturer-error','C58',101,499.77,OUTPUT/'temporal-frames/source-101.jpg',
         "(AB)'=A'B'"),
    ]
    candidates=[]
    for spec in specs:
        candidate_id,decision_id,source_id,at,frame,claim_text,*visual=spec
        visual_span=visual[0] if visual else claim_text
        witness=VisualWitness(decision_id=decision_id,claim_text=claim_text,
            source_id=source_id,source_timestamp=result['transcript']['segments'][source_id]['start'],
            frame_timestamp=at,video_sha256=file_hash(video),frame_sha256=file_hash(frame),
            visual_quote=visual_span,visual_span=visual_span)
        assessment=assess_visual_claim(witness,result['transcript'],result['notes_source_content'],
            video,frame,saved,checklist,checklist_sha256=file_hash(CHECKLIST))
        if assessment['status']!='needs_review':
            raise ValueError('Pending user decision unexpectedly grounded a visual claim')
        candidates.append(dict(candidate_id=candidate_id,witness=witness.model_dump(),
            frame_path=str(frame.relative_to(ROOT)),assessment=assessment))
    # The complete addition result is visible during source 38, before the
    # subtraction speech in 41-42. C42's old checklist cannot approve source 38.
    addition_frame=OUTPUT/'temporal-frames/source-38.jpg'
    addition='[[3,1],[6,-2],[4,5]]+[[-4,3],[2,4],[-5,-1]]=[[-1,4],[8,2],[-1,4]]'
    addition_witness=VisualWitness(decision_id='C42',claim_text=addition,
        source_id=38,source_timestamp=result['transcript']['segments'][38]['start'],
        frame_timestamp=188.0,video_sha256=file_hash(video),frame_sha256=file_hash(addition_frame),
        visual_quote=addition,visual_span=addition)
    try:
        assess_visual_claim(addition_witness,result['transcript'],result['notes_source_content'],
            video,addition_frame,saved,checklist,checklist_sha256=file_hash(CHECKLIST))
    except ValueError as exc:
        if 'not listed for this exact approval decision' not in str(exc):
            raise
        addition_assessment=dict(status='needs_review',reason=str(exc),
            required_action='Explicitly extend the C42 source decision to source 38 before accepting the addition result.')
    else:
        raise ValueError('Addition source 38 unexpectedly accepted by C42 checklist')
    candidates.append(dict(candidate_id='C42-addition-unbound',witness=addition_witness.model_dump(),
        frame_path=str(addition_frame.relative_to(ROOT)),assessment=addition_assessment))
    audience_assessment=assess_audience_exclusion(result['notes_source_content'],result['transcript'],saved)
    output=dict(status='needs_review',application_allowed=False,
        source_decisions_sha256=file_hash(PREVIOUS_DECISIONS),
        checklist_sha256=file_hash(CHECKLIST),candidates=candidates,
        audience_phrase=audience_assessment,
        independent_correction=dict(decision_id='C58',
            formula=revision['transpose_product']['correction'],
            origin=revision['transpose_product']['correction_origin'],
            source_quote=False,status='needs_review'),
        rule='A candidate frame and proposed transcription do not prove its pixels. Human confirmation of the exact witness, unchanged numeric/formula guards, independent scientific review and all slide gates remain required.')
    path=output_path
    with path.open('x',encoding='utf-8') as stream:
        json.dump(output,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('build')
    sub.add_parser('visual-preflight')
    validate=sub.add_parser('validate')
    validate.add_argument('input',type=Path)
    validate.add_argument('--output',type=Path,default=OUTPUT/'review-decisions.json')
    args=parser.parse_args()
    print(build() if args.command=='build' else
        prepare_visual_bindings() if args.command=='visual-preflight' else
        save(args.input,args.output))


if __name__=='__main__':
    main()

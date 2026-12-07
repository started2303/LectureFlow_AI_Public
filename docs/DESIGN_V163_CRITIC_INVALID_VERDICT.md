# Дизайн: невалидный ответ критика — отказ утверждения, а не остановка задания

Статус: **решения приняты** (2026-11-05): вариант **B** для `non_academic`; при нарушении схемы отклоняется **весь пакет**; причина отказа в `CandidateRejection` — **`critic`**, пометка `critic_invalid_verdict` — в аудите. Реализации ещё нет. Код не менялся, модель и сервер не запускались. Основа — код на коммите `21cf64c`. Повод — pass 11 (`docs/reports/v163-pass11/`): задание остановилось на concepts из-за одного ответа критика, режим черновика не проверен.

## 1. Путь ответа критика сейчас

Цепочка от вызова до статуса задания:
1. **Вызов.** `atomic_content._extract_content` вызывает `slide_critic.inspect_claims(...)` ([atomic_content.py:782](../app/services/atomic_content.py#L782)) — один раз в основном проходе и ещё раз внутри восстановления.
2. **Формальная часть.** `inspect_claims` сначала применяет детерминированные проверки: `validate_assertion` (→ `unclear`, метод `deterministic`), `formal_matrix_error` (→ `incorrect`), формальные доказательства (→ `clear`, метод `verified_*`). Утверждение, на которое сработал маркер риска (`risk_reasons`), уходит в `pending`.
3. **Пакеты.** `review_scientific(pending, model)` ([slide_critic.py:564-614](../app/services/slide_critic.py#L564-L614)) режет `pending` на пакеты по 6 и на каждый вызывает `llm.request_json(CriticDecisions, prompt, validate, max_attempts=2, format_schema=schema)`.
4. **Разбор ответа.** `llm.request_json` ([llm.py:146-240](../app/services/llm.py#L146-L240)) делает на каждую попытку два шага:
   - `schema.model_validate(...)` — Pydantic: неизвестный вердикт, лишнее поле, `reason` длиннее 160 символов;
   - `validator(value)` — проверка `validate` из `review_scientific`.

   Любой `ValueError` вызывает повтор с текстом ошибки. После `max_attempts` выбрасывается **`ValueError('Qwen JSON тексеруден өтпеді: …')`** ([llm.py:240](../app/services/llm.py#L240)).
5. **Где `validate` бросает `ValueError`** ([slide_critic.py:572-577](../app/services/slide_critic.py#L572-L577)):
   - решений меньше, чем элементов, или набор `item_id` не совпадает → «Return one explicit scientific verdict for every requested item_id»;
   - **у любого вердикта, кроме `clear`, причина короче 10 символов или совпадает с меткой риска** → «A scientific rejection needs an actual false or unresolved clause, never a risk label». Это случай pass 11.
6. **Перехвата нет.** Ни `review_scientific`, ни `inspect_claims`, ни `_extract_content` этот `ValueError` не ловят. В восстановлении родитель ловит только `QualityError` ([atomic_content.py, `except QualityError`](../app/services/atomic_content.py)), поэтому `ValueError` идёт выше.
7. **Статус задания.** [jobs.py:326-327](../app/services/jobs.py#L326-L327): `except ValueError` → `QualityError('Ұғымдарды дәлелмен тексеру мүмкін болмады…')`. Обработчик `QualityError` ([jobs.py:474-507](../app/services/jobs.py#L474-L507)) ставит `status='needs_review'`, `error_code='content_quality'`, `failed_stage='concepts'`. Шлюз покрытия и `draft_on_gate_block` не достигаются.

Другие вызывающие `inspect_claims` / `review_scientific` и как у них сейчас обрабатывается тот же `ValueError`:

| Место | Что происходит при `ValueError` сейчас |
|---|---|
| [atomic_content.py:782](../app/services/atomic_content.py#L782), основной проход и восстановление | задание → `needs_review` на concepts (pass 11) |
| [atomic_content.py:927](../app/services/atomic_content.py#L927), критик переведённых утверждений в `generate_deck` | не `QualityError`, поэтому попадает в общий `except Exception` в `jobs._process` → `status='failed'` |
| [jobs.py:183](../app/services/jobs.py#L183), `revise_slide` | `except Exception` → `failed` / `slide_revision` |
| [academic_notes.py:393](../app/services/academic_notes.py#L393) | пробрасывается из `academic_notes.build`; [jobs.py:361](../app/services/jobs.py#L361) ловит `ValueError` → `notes_error` |
| [notes_coverage.py:685](../app/services/notes_coverage.py#L685) | ловится там же (`except (ValueError, …)`) → `record_failure` |
| `scripts/benchmark_slide_critic.py:39`, `scripts/verify_current_translation.py:33` | исключение обрывает строку модели в бенчмарке |

## 2. Вердикты и обязательные поля

Схема `CriticDecision` ([slide_critic.py:15-21](../app/services/slide_critic.py#L15-L21)):

| Поле | Требование схемы (Pydantic + `format_schema` Ollama) | Требование `validate` |
|---|---|---|
| `item_id` | `int`; в `format_schema` — `enum` из запрошенных id | весь набор id ровно один раз |
| `verdict` | `Literal['clear','incorrect','unclear','non_academic']` | — |
| `reason` | `str`, по умолчанию `''`, не длиннее 160 | для **`incorrect`, `unclear`, `non_academic`**: от 10 символов и не равен метке риска; для `clear` — без требований |

**Есть ли в промпте инструкция про причину для `non_academic`? Прямой нет:**
- `non_academic` определён так: «greetings, subscriptions or narration without educational information».
- Про причины сказано: «A rejection reason must identify the actual false or unresolved clause…» и «Use an empty reason for clear assertions; use one short reason per rejected assertion».
- Отказ ли `non_academic` и нужна ли ему причина, промпт **не говорит**. Валидатор же требует причину для всех вердиктов, кроме `clear`. Промпт и валидатор здесь расходятся.

**Записанные ответы** (подсчёт по `llm-audit`, без модели):

| | Ответов критика | `non_academic` | `non_academic` без причины | Других отказов с причиной короче 10 символов |
|---|---|---|---|---|
| pass 9 | 18 | 0 | 0 | 0 |
| pass 10 | 15 | 0 | 0 | 0 |
| pass 11 | 4 | 2 | **2** (обе попытки по item 38) | 0 |

Item 38 — утверждение «Числа 1, минус 3, минус 2 и так далее.» (сегмент 42).

## 3. Предложение: невалидный вердикт → отказ этого утверждения

**Принцип:** невалидный ответ критика никогда не даёт `clear` и никогда не останавливает задание. Затронутое утверждение отклоняется с явной причиной и записью в аудит, остальные утверждения пакета сохраняют свои вердикты.

**Повтор сохраняется.** Валидатор `review_scientific` становится двухфазным: на первой попытке он строгий, как сейчас, и модель получает текст ошибки; на последней попытке он мягкий — принимает ответ и помечает невалидные элементы, а не выбрасывает исключение. Технически это замыкание-счётчик в `review_scientific`. Сигнатура `llm.request_json` не меняется.

| Случай | Сейчас | После |
|---|---|---|
| `incorrect` / `unclear` с причиной короче 10 символов или равной метке риска (на последней попытке) | `ValueError` → задание `needs_review` | отказ этого элемента: `verdict='unclear'`, `reason='critic_invalid_verdict: <verdict> without a reason'`, `method='critic_invalid_verdict'` |
| `non_academic` без причины (pass 11) | `ValueError` → задание `needs_review` | см. п. 4 — в любом варианте отказ этого элемента, не `clear` |
| Нет решения для `item_id` (на последней попытке) | `ValueError` | отказ только этого элемента: `reason='critic_invalid_verdict: missing verdict'`; лишние `item_id` игнорируются и пишутся в аудит |
| Неизвестный вердикт или нарушение схемы (падает `model_validate`, валидатор не вызывается) | `ValueError` | после попыток `request_json` всё равно выбросит `ValueError`. `review_scientific` ловит **только этот** `ValueError` (`LocalInferenceError` — не `ValueError`, транспортные ошибки не маскируются) и отклоняет **все элементы этого пакета**: `reason='critic_invalid_verdict: invalid response (<ошибка>)'`, `method='critic_invalid_response'`. Отдельного ответа по элементу при нарушении схемы нет, поэтому гранулярность — пакет (до 6 утверждений). Альтернатива — переспросить по одному элементу: точнее, но до 6 дополнительных вызовов модели. **Решение за вами.** |
| `clear` без причины | `clear` | без изменений |
| `non_academic` с причиной от 10 символов | отказ (`non_academic`) | без изменений |

**Аудит:** каждое срабатывание пишет событие `critic_invalid_verdict` (`item_id`, исходный вердикт и причина, попытка, тип нарушения) в `concept-audit` через `audit`; в `scientific-critic.json` у finding появляется поле `invalid: {...}`.

**Что это изменит для всех заданий** (места, читающие вердикты критика; все отклоняют по `verdict != 'clear'`):

| Место | Изменение |
|---|---|
| [atomic_content.py:785-791](../app/services/atomic_content.py#L785-L791) | отказ записывается как `CandidateRejection`. Причина (`cause`) выбирается по методу: `{'formal_matrix_error':'formal_error','deterministic':'deterministic'}.get(method,'critic')` → **`critic`**, а это **черновая причина** (`DRAFTABLE_CAUSES={'critic','lexical'}`, [atomic_content.py:521](../app/services/atomic_content.py#L521)). Значит, unit с таким отказом станет needs_review, а не блокером. **Решение за вами:** оставить `critic` (предлагаю: невалидный ответ — не доказательство ошибки) или ввести отдельную причину `critic_invalid`, расширив `CandidateRejection.cause`, и решить, черновая ли она |
| [atomic_content.py:927-930](../app/services/atomic_content.py#L927-L930), переведённые утверждения | вместо `failed` — отказ отдельных переведённых утверждений; дальше работает существующая логика `generate_deck` |
| [jobs.py:183-184](../app/services/jobs.py#L183-L184), `revise_slide` | вместо `failed` — пункт слайда отклоняется, слайд → `needs_review` (существующая ветка `if rejected`) |
| [academic_notes.py:393-395](../app/services/academic_notes.py#L393-L395), [notes_coverage.py:685-687](../app/services/notes_coverage.py#L685-L687) | вместо исключения на весь раздел — отказ отдельных абзацев; раздел может сохраниться частично |
| бенчмарки (`scripts/benchmark_slide_critic.py`, `scripts/verify_current_translation.py`) | строка модели не обрывается; невалидные элементы считаются `unclear`. Результаты прежних бенчмарков (`critic-comparison-*`) с новыми напрямую не сопоставимы, если в них были невалидные ответы. В записанных pass 9/10 таких не было |

**Есть ли путь, где такой отказ станет `clear`?**
- По коду — нет. Все читатели проверяют `verdict != 'clear'`, а у невалидного элемента вердикт ставится `unclear`. Чтобы этот вердикт не перекрылся, finding невалидного элемента пишется **вместо** исходного решения, а не рядом с ним.
- Тест 5 закрепляет это и на уровне `inspect_claims`, и на уровне `_extract_content` (утверждение не попадает в `claims`).

**Остаточный риск:**
- **`clear` из частично невалидного ответа.** Остальные элементы пакета принимаются по своим вердиктам из того же ответа, в котором один элемент невалиден. Сейчас такой ответ после повтора тоже приняли бы целиком, если бы он прошёл. Это не ослабление: критерий для `clear` не меняется.
- **Вне объёма.** Свои валидаторы `CriticDecisions` в `academic_writing.py` (строки ~285-330, 373-384, 490-513) так же могут остановить этап «Qwen JSON тексеруден өтпеді». Их это предложение не меняет — отмечаю как известный риск.

## 4. Нужна ли причина для `non_academic`

Задача валидатора — не дать критику отклонить верное утверждение без названного ложного места («risk label» вместо причины). `non_academic` — не утверждение об ошибке, а классификация «нет учебного содержания». Но и он **отклоняет** утверждение. Без причины ложный `non_academic` на учебном утверждении не объяснён.

**Варианты:**

- **A. Причина для `non_academic` обязательна (как сейчас), но её отсутствие даёт отказ элемента, а не остановку.**
  - Плюс: единое правило «любой отказ объяснён»; в аудите видно, что критик не обосновал отказ.
  - Минус: модель не получает инструкции про причину, поэтому промпт и валидатор по-прежнему расходятся. Повтор потрачен впустую: в pass 11 обе попытки дали пустую причину.
- **B. Причина для `non_academic` не обязательна; валидатор принимает пустую причину, а в finding ставится фиксированная: `'non_academic (no reason given by the critic)'`.**
  - Плюс: совпадает с промптом, повтор не тратится, утверждение отклоняется как и раньше.
  - Минус: нельзя отличить обоснованный `non_academic` от ленивого.
- **C. Как B, плюс в промпт добавляется одна фраза «for non_academic give a short reason, e.g. "only a list of numbers"».**
  - Плюс: снимает расхождение у источника.
  - Минус: **меняет промпт критика**, а сравнение qwen3:8b и qwen3:14b и разметка 71 утверждения сделаны на текущем промпте. Влияние на остальные вердикты не измерено.

**Предлагаю B.**
- `non_academic` по определению промпта — «нет учебного содержания»; специфического ложного места там может не быть, поэтому требовать причину — значит требовать то, чего промпт не просит.
- Утверждение всё равно отклоняется. В режиме черновика место остаётся видимым как «Требует проверки» (unit → needs_review). Без черновика unit блокирует как сейчас, если на нём нет других черновых причин.
- Записанные данные: в pass 9/10 `non_academic` не встречался ни разу, в pass 11 — 2 раза и оба на объективно неучебном фрагменте «Числа 1, минус 3, минус 2 и так далее.».
- Промпт не трогаем — сохраняется сопоставимость с бенчмарком критиков.
- Для `incorrect` / `unclear` требование причины от 10 символов **остаётся**: там оно защищает от «risk label».

Если выберете A или C — это решение за вами; тесты из п. 5 меняются только в строке про `non_academic`.

## 5. Тесты (красные на текущем коде)

Модель подменяется на уровне транспорта: `app.services.job_control.post` возвращает заранее заданные ответы Ollama. Настоящие `request_json`, схема, валидатор и повторы выполняются. Это фикстура, а не проверка модели.

| # | Тест | Вход (ответы по попыткам) | Ожидается после правки | Сейчас |
|---|---|---|---|---|
| 1 | `test_non_academic_without_reason_rejects_only_that_claim` | обе попытки: item A `non_academic` + `''`, item B `clear` | без исключения; A: не `clear`, причина `non_academic (no reason given by the critic)` (вариант B), событие в аудите; B: `clear` | `ValueError` |
| 1b | `test_pass11_recorded_critic_responses_do_not_stop_extraction` | **записанные** ответы pass 11 (`critic-attempt1-339731c8…`, `critic-validator-failure-da658e39…`) | item 38 отклонён; 41 `incorrect`, 42 `unclear`, 48 `clear`, 49 `incorrect` — как в ответе | `ValueError` |
| 1c | `test_invalid_critic_verdict_does_not_stop_the_job` (уровень `_extract_content`, режим черновика выключен и включён) | заглушка извлечения + критик как в 1 | без флага: доходит до шлюза, а не падает на критике; утверждение A — в `candidate_rejections` с причиной `critic`; с флагом — доходит до черновика | `ValueError` → `needs_review` на concepts |
| 2 | `test_clear_without_reason_is_unchanged` | `clear` + `''` | `clear`, одна попытка | проходит (регрессия) |
| 3 | `test_valid_non_academic_with_reason_is_unchanged` | `non_academic` + «only a list of numbers without structure» | `non_academic`, причина модели, одна попытка | проходит (регрессия) |
| 4 | `test_unknown_verdict_rejects_the_batch_without_stopping` | обе попытки: verdict `maybe` (нарушение схемы) | без исключения; все элементы пакета не `clear`, `method='critic_invalid_response'`; другие пакеты не затронуты | `ValueError` |
| 4b | `test_missing_item_rejects_only_the_missing_item` | обе попытки без решения для item B | B отклонён (`missing verdict`); A по своему вердикту | `ValueError` |
| 4c | `test_short_incorrect_reason_rejects_that_claim` | обе попытки: `incorrect` + `'bad'` | отказ этого элемента (`critic_invalid_verdict`) | `ValueError` |
| 4d | `test_first_attempt_invalid_second_valid_uses_second` | 1-я: пустая причина у `incorrect`; 2-я: валидная | вердикт 2-й попытки, повтор сохранён | проходит (регрессия) |
| 5 | `test_invalid_verdict_is_never_accepted` | случаи 1, 4, 4b, 4c | ни одного `clear` у затронутых; в `_extract_content` их нет в `claims`; в `scientific-critic.json` у них `invalid` | — (новое) |
| 6 | `test_transport_errors_still_raise` | `job_control.post` бросает `httpx.ConnectTimeout` | `LocalInferenceError`, как сейчас: транспорт не маскируется | проходит (регрессия) |

Ожидаемо красные на текущем коде: 1, 1b, 1c, 4, 4b, 4c, 5. Регрессионные 2, 3, 4d и 6 зелёные и должны остаться зелёными.

## 6. Что не делаем в этом шаге

- Не меняем промпт критика (при варианте B), модель, `max_attempts`, правило «причина от 10 символов» для `incorrect` / `unclear`.
- Не трогаем валидаторы `CriticDecisions` в `academic_writing.py` — это отдельный риск.
- Не меняем шлюз покрытия, режим черновика и формальные доказательства.
- Не запускаем pass 12 до принятия правки и прогона тестов.

## 7. Решения, нужные до кода

1. Причина для `non_academic`: **B** (предлагаю), A или C.
2. Нарушение схемы: отклонять весь пакет (предлагаю: без лишних вызовов модели) или переспрашивать по одному элементу.
3. Причина в `CandidateRejection` для невалидного вердикта: `critic`, то есть черновая (предлагаю), или отдельная `critic_invalid`.

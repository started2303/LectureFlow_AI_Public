# Дизайн шага 4: режим «доведи до черновика» (`draft_on_gate_block`)

Статус: **проект на утверждение**. Код не менялся, модель и сервер не запускались. Основа — код на коммите `e1afcb0` (ветка `recovery/v16.3-stabilization`).

## 0. Главное

- **Механизм черновика уже есть**, но включается только после этапа concepts. Если анализ источника прошёл, а конспект или фрагменты требуют проверки, [jobs.py:410-424](../app/services/jobs.py#L410-L424) собирает `draft/presentation-draft.pptx/.pdf` с меткой `DRAFT · NOT VERIFIED`, а задание получает `needs_review`.
- **Pass 10 до этого механизма не дошёл.** Он остановился раньше, на шлюзе покрытия в concepts ([atomic_content.py:823-829](../app/services/atomic_content.py#L823-L829)).
- **Суть шага 4:** при включённом флаге шлюз покрытия не останавливает задание. Непроверенные участки превращаются в явно помеченные «пробелы черновика», а дальше задание идёт по **существующему** пути черновика. Доказанная формальная ошибка по-прежнему останавливает задание.

## 1. Где задание останавливается сейчас

| Место | Что проверяется | Исключение / статус |
|---|---|---|
| [atomic_content.py:823-829](../app/services/atomic_content.py#L823-L829) | после одного восстановления остались непокрытые сегменты (`coverage_gaps`) или блокирующие units (`review_dispositions`: формальная ошибка, «никто не предложил утверждение», отказ только по детерминированной проверке) | `StructureError`, пишется `source-coverage.json` с phase `after_recovery_gate_stopped` |
| [atomic_content.py:498-523](../app/services/atomic_content.py#L498-L523) `review_dispositions` | `formal_error` в причинах → блокер «proven mathematical error»; нет причин из `DRAFTABLE_CAUSES` (critic/lexical) → блокер; иначе — `ReviewDisposition` (needs_review, черновик допустим) | — (данные для шлюза выше) |
| atomic_content.py:774 и 836, `minimum` / `QualityError` | меньше 3 независимых утверждений (в восстановлении — меньше 1) | `QualityError` |
| [jobs.py:310-313](../app/services/jobs.py#L310-L313) | `StructureError` пробрасывается; любой другой `ValueError` из `extract_content` становится `QualityError` | — |
| [jobs.py:393-394](../app/services/jobs.py#L393-L394) | `editorial_gate(deck)` не passed | `QualityError` |
| [jobs.py:398-400](../app/services/jobs.py#L398-L400) | презентация пропускает проверенные learning units (`missing_units`) | `QualityError` |
| [jobs.py:401](../app/services/jobs.py#L401) `structural_quality` / язык (380-385) | структура слайдов, язык | `StructureError` / `LanguageQualityError` / `QualityError` |
| [jobs.py:410-424](../app/services/jobs.py#L410-L424) | конспект под проверкой (`notes_review`) или непроверенные ограничения источника (`source_inaccuracy`, `requires_visual_context`, `review_dispositions`) | строится **черновик**, затем `QualityError` |
| [jobs.py:441-474](../app/services/jobs.py#L441-L474) обработчик `QualityError` | — | `status='needs_review'`, `stage='quality'`, `error_code`: `content_quality` / `notes_quality` / `slide_structure` / `language_quality`, `failed_stage`; в `result.json` — `quality={'status':'needs_review'}`, `deck=None`; черновик этого прогона сохраняется |
| Экспорт: [main.py:516-553](../app/main.py#L516-L553) `/download/{pptx,pdf}` | `current_assertion_issues`, задание активно или `slides_stale`, `notes_error` или notes needs_review, `quality.status!='passed'`, `content_engine`, язык, SHA рендера для PDF | **409** |
| [presentation_status.py](../app/presentation_status.py) `presentation_ready` | те же условия | `False` → в списке заданий `completed` показывается как `needs_review` ([storage.py:136-142](../app/storage.py#L136-L142)) |
| Черновик: [main.py:486-501](../app/main.py#L486-L501) `/draft/{pptx,pdf}`, `draft_presentation.download_issue` | статус записи `draft_needs_review`, совпадение SHA транскрипта и файлов | 409 / 404 |
| [main.py:424-445](../app/main.py#L424-L445) `notes.docx` | если `presentation_ready` — полный bundle; иначе сохранённый конспект, если он сверяется с источником | 409 при несовпадении |

## 2. Предложение

### a. Параметр и путь передачи

**Имя:** `draft_on_gate_block: bool = False`.

**Где сейчас читаются параметры задания:**
- `POST /api/jobs` ([main.py:176-215](../app/main.py#L176-L215)): `Form(...)` → `JobOptions` ([schemas.py:132-137](../app/models/schemas.py#L132-L137)) → `{**options.model_dump()}` в запись задания → `storage.save`;
- worker: `jobs.submit` → `process` → `_process(job_id, regenerate, reuse_generated)` ([jobs.py:152-155](../app/services/jobs.py#L152-L155), [199](../app/services/jobs.py#L199)), который читает `job = storage.update(...)` и потом `job.get('mode')`, `job.get('template')`, `job['presentation_language']`, `job.get('transcript_preparation')`, `job.get('domain_hint')`;
- `POST /regenerate?reclean&reuse_generated` ([main.py:270-284](../app/main.py#L270-L284)) — query-параметры, `reuse_generated` идёт аргументом в `submit`;
- `scripts/regenerate_saved.py:51` — `jobs.process(job_id, regenerate=True, reuse_generated=...)`.

**Предлагаемый путь:**
1. `JobOptions.draft_on_gate_block: bool = False` и `Form(False)` в `create_job`. Значение попадает в запись задания как остальные опции.
2. `POST /regenerate?draft_on_gate_block=true` и `POST /retry?draft_on_gate_block=true`: значение пишется в запись задания (`storage.update(job_id, draft_on_gate_block=...)`) **до** `submit`. Без параметра значение сбрасывается в `False`, чтобы флаг не «прилипал» от прошлого запуска.
3. `scripts/regenerate_saved.py --draft-on-gate-block` пишет флаг в запись задания перед `jobs.process`.
4. Worker читает **только** `job.get('draft_on_gate_block', False)` в `_process` и передаёт его явным аргументом: `extract_content(..., draft_on_gate_block=flag)` → `_extract_content`. ContextVar не используется: зависимость видна в сигнатуре и тестах.
5. **Кеш:** `pipeline_cache.write` не вызывается для результата с пробелами черновика, а `pipeline_cache.read` не отдаёт такой результат в обычном режиме. Иначе черновое содержание может попасть в проверенный прогон.

### b. Что разрешено после шлюза в режиме черновика

В `_extract_content`, если сработал шлюз (`uncovered or blockers`) и `draft_on_gate_block=True`:
- **формальная ошибка в любом блокере** (`'formal_error' in causes`) → `StructureError`, как сейчас; черновика нет;
- иначе непокрытые сегменты и блокеры без формальной ошибки становятся записями `DraftGap` (новая модель рядом с `ReviewDisposition`: `source_ids`, `source_timestamps`, `source_quotes` дословно, `reason`: `uncovered_speech` / `no_claim_proposed` / `deterministic_rejection`); `source-coverage.json` получает phase `after_recovery_gate_draft` и ключи шлюза; содержание помечается `content.draft_gaps=[...]`;
- остальные проверки concepts (минимум утверждений, дедупликация) не ослабляются.

**Этапы после этого — без изменений их собственных проверок:**
1. education (обогащение) — как сейчас;
2. notes: `from_verified` и `academic_notes.build`. В конспект `DraftGap` попадает дословной цитатой с плашкой «Не проверено: участок лекции не покрыт проверенными утверждениями» — по образцу `note_sections` для `review_dispositions` ([source_disposition.py:214-229](../app/services/source_disposition.py#L214-L229)). Пересказов и додумываний нет;
3. quality/слайды: `write_claims`, `generate_deck`, editorial, `missing_units`, структура, язык. Все гейты слайдов работают как сейчас; если любой не прошёл — `needs_review`, черновика нет (как сейчас);
4. ветка черновика [jobs.py:410](../app/services/jobs.py#L410): к `unverified_limits` добавляются `draft_gap {source_ids}`, затем **существующий** `draft_presentation.build` → `draft/`;
5. **не выполняются:** `render()` проверенного PPTX, `presentation.pptx`, `preview/`, `study.bundle`, `status='completed'`.

### c. Итоговый статус

**Точки, которые сравнивают статус** (grep `needs_review` и списков статусов):

| Место | Что делает | Что нужно при новом статусе `draft` |
|---|---|---|
| [main.py:112](../app/main.py#L112) | regex фильтра `/api/jobs?status=` | добавить `draft` |
| [main.py:299](../app/main.py#L299) | retry разрешён для `failed`, `needs_review`, `cancelled`, `interrupted` | добавить `draft` |
| [main.py:493](../app/main.py#L493) | загрузка черновика запрещена при `ACTIVE` | без изменений (`draft` не активный) |
| [storage.py:12](../app/storage.py#L12) `ACTIVE` | очередь и ёмкость | без изменений |
| [storage.py:136-143](../app/storage.py#L136-L143) | `completed` без `presentation_ready` показывается как `needs_review`; `counts` по фиксированному списку | добавить `draft` в `counts`; переопределение `completed` не трогает `draft` |
| [web/app.js:50, 53, 63, 133-135, 220, 245-250](../web/app.js#L50) | тексты ошибок, кнопка retry, `showError` для `needs_review`, блок черновика (`draftReady` по `draft_presentation.status`) | `draft`: показать плашку и блок черновика, **не** показывать как ошибку; retry разрешён |
| [web/workspace.html:153](../web/workspace.html#L153), [web/i18n.js:71](../web/i18n.js#L71) | фильтр и подписи статусов | добавить `status.draft` (kk/ru/en) |
| [scripts/smoke_video.py:99](../scripts/smoke_video.py#L99), [scripts/verify_job_control_live.py:21](../scripts/verify_job_control_live.py#L21) | терминальные статусы для ожидания | добавить `draft`, иначе скрипты ждут до тайм-аута |
| [scripts/test_ui.cjs](../scripts/test_ui.cjs) | DOM-тесты с `needs_review` и `draft_needs_review` | добавить кейс `draft` |

**Решение за вами:**
- **Вариант A (рекомендую):** новый терминальный статус `draft` + `error_code='draft_only'`, `failed_stage` = исходный этап остановки (`concepts`). Отличие от «нужна проверка без черновика» видно сразу; нужно около 10 точек из таблицы и DOM-тесты.
- **Вариант B (меньше правок):** статус остаётся `needs_review`, `error_code='draft_only'`, `outcome='draft'` в записи задания. UI уже показывает блок черновика по `draft_presentation.status`. Меньше риска регрессий, но в фильтрах и счётчиках черновик неотличим от остальных `needs_review`.

**Экспорт** в обоих вариантах: проверенный `/download/{pptx,pdf}` → 409; `/draft/{pptx,pdf}` — как сейчас, с меткой.

### d. Как зафиксировать `draft_mode`

- **Запись задания** (SQLite payload, `GET /api/jobs/{id}`): `draft_on_gate_block` (входной флаг) и, по итогу, `draft_mode: true|false` (фактически выдан черновик из-за шлюза). Пишутся через `storage.update`.
- **`report.json` прогонов** (`data/quality/.../pipeline-pass-N/report.json`) — его пишет внешняя обвязка: поле `final` там — копия записи задания (см. pass 10), поэтому оба поля попадут туда автоматически. Дополнительно в обвязке писать `draft_on_gate_block` на верхнем уровне (входной параметр прогона).
- **`result.json`:** `result['draft_mode']={'enabled':True,'gate':'concepts','draft_gaps':[...],'blocked_by_formal_error':False}`; `draft_presentation.reason` перечисляет `draft_gap`.
- **Файлы задания:** `source-coverage.json` (phase `after_recovery_gate_draft`), `source-review-dispositions.json` (+ `draft_gaps`), `quality-report.json` (`status='draft'`, `draft_mode=true`).

### e. Гарантия: проверенный экспорт заблокирован

Защита в три слоя, каждый закрыт тестом:
1. **Нет проверенных артефактов.** В режиме черновика `render()` не вызывается; `presentation.pptx` и `preview/` этого прогона не создаются; `result['quality']['status']!='passed'`, `result['deck']=None`.
2. **Явный запрет по флагу.** В `presentation_ready` и в `/download/{pptx,pdf}`: если `result.get('draft_mode',{}).get('enabled')` или `content.draft_gaps` не пуст → `False` / **409** «Draft mode: verified export is blocked». Это не зависит от остальных полей: даже если кто-то вручную поставит `quality.status='passed'`, экспорт останется закрыт.
3. **Конспект.** `notes.docx` в режиме черновика отдаётся только с меткой `DRAFT · NOT VERIFIED` в заголовке и свойствах документа (как `draft_presentation.mark`); `study.bundle` не строится.

Тест-доказательство: `test_draft_mode_blocks_verified_export` (раздел 3) с подделкой `quality.status='passed'` и существующим `presentation.pptx`, ожидается 409.

### f. Архивация при повторном запуске

**Есть:** [jobs.py:209-214](../app/services/jobs.py#L209-L214) при `regenerate` и наличии `result.json` копирует в `versions/<ns>/` файлы `result.json`, `presentation.pptx`, `quality-report.json`, `educational-content.json`, `clean-transcript.json`, `manual-transcript.json`, `first-clean-*`, `atomic-claims.json`, `presentation-plan.json`, `presentation-claims.json` и каталоги `audio-reanalysis`, `preview`. Черновик заменяется целиком ([draft_presentation.py:70](../app/services/draft_presentation.py#L70)). Есть переименование `source-coverage-before-recovery.json` в `.stale-*` (шаг 3).

**Не архивируется сейчас, добавить в тот же список:** `draft/` (каталог), `source-coverage.json`, `source-coverage-before-recovery.json`, `source-review-dispositions.json`, `lecture-coverage.json`, `verified-content.json`, `verified-notes.json`, `notes.docx`, `scientific-critic.json`, `concept-audit.json`, `llm-profile.json`. Плюс в архив пишется `versions/<ns>/archive.json` с `draft_on_gate_block`, `status`, `error_code` и SHA файлов. Ничего не удаляется.

## 3. Тесты шага 4

| Тест | Вход | Ожидается |
|---|---|---|
| `test_flag_off_keeps_current_gate_behaviour` (регрессия) | фикстура остановки на шлюзе (как `test_coverage_report_at_a_gate_stop_is_the_final_state`), флаг не передан / `False` | `StructureError`; phase `after_recovery_gate_stopped`; ни `draft/`, ни `draft_mode` в `result.json`; статус `needs_review`, `error_code='content_quality'`, `failed_stage='concepts'` — побайтно те же поля, что сейчас |
| `test_flag_default_is_false_everywhere` | `JobOptions()`, `create_job` без поля, `regenerate`/`retry` без параметра после запуска с `True` | `draft_on_gate_block is False`; флаг не наследуется от прошлого запуска |
| `test_draft_mode_continues_to_notes_with_uncovered_segments` | та же фикстура, флаг `True`, без формальных ошибок; модель — заглушка | `extract_content` не бросает; `content.draft_gaps` = непокрытые сегменты; phase `after_recovery_gate_draft`; в конспекте есть секция «Не проверено» с дословной цитатой; итог — статус `draft` (вариант A) / `needs_review`+`outcome='draft'` (B); `result['draft_presentation']['status']=='draft_needs_review'` |
| `test_draft_mode_blocks_verified_export` | задание из предыдущего теста; затем подделка: `quality.status='passed'`, файл `presentation.pptx` существует | `/download/pptx` и `/download/pdf` → **409**; `presentation_ready` → `False`; `/draft/pptx` → 200 с заголовком `X-LectureFlow-Verification: draft-not-verified` |
| `test_formal_error_blocks_even_in_draft_mode` | флаг `True`, среди причин блокера `formal_error` | `StructureError`; черновика нет; `draft_mode` не выставлен |
| `test_draft_mode_recorded_in_job_and_reports` | флаг `True` | запись задания: `draft_on_gate_block=True`, `draft_mode=True`; `result.json['draft_mode']['enabled']`; `quality-report.json['draft_mode']`; `source-coverage.json` phase; копия записи (как `report.json['final']`) содержит оба поля |
| `test_draft_content_is_not_written_to_pipeline_cache` | флаг `True`, затем обычный прогон без флага | второй прогон не берёт черновое содержание из кеша и снова останавливается на шлюзе |
| `test_regenerate_archives_draft_and_coverage_reports` | `regenerate` поверх черновика | в `versions/<ns>/` есть `draft/`, `source-coverage.json`, `archive.json`; исходные файлы не удалены |
| DOM (`scripts/test_ui.cjs`) | статус `draft` (вариант A) | плашка «Черновик · не проверено», блок черновика виден, кнопка проверенного экспорта скрыта, `showError` не вызывается |

Все тесты без модели (заглушки `llm.request_json`, `inspect_claims`, `review_claims`) и без сервера, кроме `TestClient` для 409.

## 4. Что в шаге 4 НЕ делаем

- Не меняем критика (qwen3:8b), промпты, `DRAFTABLE_CAUSES`, правила `review_dispositions`, формальные доказательства.
- Не чиним покрытие 56–60 и не добавляем новых детерминированных утверждений.
- Не ослабляем никакие гейты слайдов, конспекта, языка, editorial и `missing_units`: они работают как сейчас и при флаге.
- Не меняем путь проверенного экспорта, кроме дополнительного запрета по флагу.
- Не меняем UI сверх плашки, подписи статуса и видимости уже существующего блока черновика; без редизайна.
- Не включаем флаг по умолчанию и не делаем глобальной настройки в `.env`.
- Не удаляем файлы из истории заданий и `data/`.
- Не запускаем pass 11 и Whisper; e2e проверки режима — только после отдельного разрешения.

## 5. Решения, нужные до начала кода

1. Статус: вариант **A** (`draft`) или **B** (`needs_review` + `outcome='draft'`).
2. `notes.docx` в режиме черновика: отдавать с меткой DRAFT (предлагаю) или блокировать.
3. Расширение списка архивации (2f) — делать в шаге 4 или отдельным шагом.

## 6. Риски

- **Средний:** новый статус затрагивает около 10 мест и DOM-тесты (вариант A).
- **Средний:** кеш (`pipeline_cache`, `academic_cache`, `presentation_checkpoint`) не должен смешивать черновое и проверенное содержание — нужен ключ с флагом или запрет записи.
- **Низкий:** проверенный экспорт закрыт тремя независимыми слоями (2e).

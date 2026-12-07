# LectureFlow AI — передача сессии V16.3

Составлено 5 ноября 2026 по Git и файлам рабочей копии. Прогоны, сервер и код при составлении не затрагивались.

## 1. Git

- Ветка: `recovery/v16.3-stabilization`.
- Последние коммиты (`git log -3`):
  - `b129e0e` 2026-11-05 01:14 — docs(v16.3): pass 10 results and qwen3:8b vs qwen3:14b critic comparison
  - `256eb24` 2026-11-05 00:52 — fix(v16.3): deterministic segment-51 result proof, product-entry error, lexical repair cache and repeat guard
  - `5df99a1` 2026-11-05 00:40 — feat(v16.3): needs_review dispositions for critic/lexical losses - draft only, verified export blocked
- `git status` — **есть незакоммиченная работа (WIP, не проверена полностью):**
  - изменены `app/services/atomic_content.py`, `app/services/slide_critic.py`, `app/services/source_disposition.py` (+92/−4 строк);
  - новый `tests/test_pass10_followup.py`;
  - вне Git: `.claude/` (проектные субагенты), `LectureFlow_AI_Codex_Master_Prompt_RU.txt` (шпаргалка пользователя).
  - Этот WIP реализует открытые задачи 6a–6c (см. ниже). `tests/test_pass10_followup.py`: 10 passed. **Полный pytest на WIP: 3 failed, 716 passed** — все три в `tests/test_recovery_completeness.py`: `test_recovery_runs_become_small_separate_requests`, `test_real_pass8_runs_are_primary_targets_with_context_and_are_analysed`, `test_context_citations_never_count_as_covered`. Вероятная (не проверенная) причина: фикстура этих тестов содержит настоящий сегмент 60 «И так далее.», который WIP делает неучебным (6b). Последний полностью зелёный коммит — `256eb24` (pytest 709 passed, DOM 31 passed).

## 2. Последний прогон: pass 10

- Задание: `bb930ff1-b364-4a4a-bef4-fb43f21c8dec` (`data/quality/recovery-20261103/e2e-data/jobs/bb930ff1-b364-4a4a-bef4-fb43f21c8dec`; совпадает с `job_id` в `data/quality/v163-continuation/pipeline-pass-10/report.json`).
- Код `256eb24`, сохранённый ASR, без Whisper, один worker, критик qwen3:8b.
- Итог: **needs_review на concepts, 435.4 с** (concepts 423.1 с). Остановка: непокрытый участок **56–60** («Uncovered segments: [56, 57, 58, 59, 60]»). Notes/quality/export не запускались; DOCX, PPTX, PDF и черновик не созданы; `presentation.pptx`, `preview/`, `draft/` отсутствуют. 71 вызов модели, 407.1 с.
- Сегмент 51: детерминированное утверждение принято LLM-проверкой соответствия и критиком. Шлюз: 23 фрагмента needs_review, 0 блокирующих.

## 3. Отчёты: `docs/reports/v163-pass10/` (в Git, коммит `b129e0e`)

| Файл | Содержание |
|---|---|
| `pass10-report.json` | итог pass 10, этапы, время, неизменность входов |
| `pass10-llm-profile.json` | вызовы модели pass 10 по схемам |
| `pass9-llm-profile.json` | то же для pass 9 (сравнение) |
| `pass10-source-review-dispositions.json` | решения шлюза: needs_review, блокировки, непокрытые сегменты |
| `pass9-draft-gate-replay-v2.json` | replay шлюза на данных pass 9 (без модели) |
| `critic-comparison-summary.json` | сводка qwen3:8b vs qwen3:14b |
| `critic-comparison-qwen3_8b.json`, `critic-comparison-qwen3_14b.json` | вердикты по каждому из 71 утверждения |
| `labels-rejected-46.json`, `labels-accepted-25.json` | копии разметок на момент сравнения |

Сырые ответы модели — в `data/quality/v163-continuation/` (игнорируется Git).

## 4. Разметки (черновики, не окончательные)

- `data/quality/v163-continuation/critic-benchmark-pass9.labels-draft.json` — 46 утверждений, отклонённых критиком в pass 9: **12 correct, 1 incorrect, 33 unclear**.
- `data/quality/v163-continuation/critic-benchmark-pass9-accepted.labels-draft.json` — 25 утверждений, принятых qwen3:8b в pass 9: **18 correct, 6 unclear, 1 incorrect**.

## 5. Принятые решения — не менять без согласования

- Критик остаётся **qwen3:8b**. qwen3:14b проверен на 71 размеченном утверждении: ничья **50/71**; 14b — 4 ложных отказа и 17 ложных принятий (8b — 11 и 10), **в 6.6 раза медленнее** (443.9 с против 66.7 с), **42 % модели на CPU** (4.51 из 10.71 GB).
- Сегмент 51 решён формально (`product_result_link` / `source_product_result`) — не менять.
- Нельзя VERIFIED-экспорт при непокрытых участках или фрагментах needs_review: допускается только DRAFT · NOT VERIFIED.
- Ничего не удалять из истории заданий и `data/`.

## 6. Открытые задачи

- a. Сегменты 58 + 59 → элемент (2,2) формально по образцу сегмента 51. *Реализовано в незакоммиченном WIP* (`source_row_column_result`, `row_column_result_link`, ошибка `entry_position_mismatch`); не принято.
- b. «И так далее.» (сегмент 60) — неучебный фрагмент через существующий `context_only` в `source_disposition.py`. *Реализовано в WIP*; вероятная причина 3 падающих тестов (раздел 1) — требует проверки и обновления ожиданий тестов.
- c. `source-coverage.json` при остановке на шлюзе показывает промежуточное состояние; нужно итоговое. *Реализовано в WIP* (поле `phase`, итоговый отчёт при остановке); не принято.
- d. Режим «доведи до черновика» (флаг, по умолчанию выключен) — **не реализован** (в `app/` нет такого флага), ждёт разрешения.
- Pass 11 — только с разрешения пользователя.

## 7. Правила работы

- Windows; Python из `.venv`; команды для PowerShell/Git Bash.
- Без `git reset`, `git clean`, force push.
- `.env` и `data/` не коммитить (видео, модели, сырые ответы модели — вне Git).
- Перед рискованными изменениями — checkpoint-коммит.
- Один процесс Uvicorn и один model worker; Whisper не запускать для сохранённого ASR.
- Не ослаблять научные и математические проверки ради статуса passed; результаты записывать в `docs/VERIFICATION.md` и `DEVELOPMENT_PROGRESS.md`.

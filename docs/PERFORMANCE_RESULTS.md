# Измерения производительности, 22 ноября 2026

Исторический полный resume: 790,9 с, 86 новых попыток Qwen. Конспект занял 752,0 с; 55 сравнений покрытия — 554,7 с модельного времени. Это измерение старого Full Verification, не оценка скорости Quick Draft. Qwen3:8b работала локально с контекстом 8192 и batch 64. Без сравнительного измерения параметры не менялись.

Одна разрешённая попытка Quick Draft использовала реальное русское видео длительностью 120,04 с из прежнего короткого E2E в новом `data/quality/v163-quick-draft-benchmark-20261121/data`. FastAPI принял загрузку. FFmpeg извлёк звук за 0,139 с, Whisper large-v3 на CUDA дал русскую транскрипцию за 36,256 с, визуальный этап занял 2,461 с. Qwen начал 33 запроса, 32 завершил и сохранил в `llm-audit`; остановка процесса случилась во время следующего `GroundedDecisions` в этапе concepts. Причина завершения внешнего процесса по имеющимся журналам не установлена. Лимит был `MAX_LLM_REQUESTS=40`; повторного запуска или автоповтора не было. Изолированному job присвоен `interrupted`, `retryable=false`. Конспект и PPTX/PDF не созданы. Полное время Quick Draft и обещанное ускорение не измерены.

Во время Qwen `nvidia-smi` показал RTX 5060 Laptop GPU, 8151 МиБ всего, около 6825 МиБ занято и 97% загрузки. Ollama `/api/ps` показал qwen3:8b Q4_K_M, 6091995873 байт в VRAM, контекст 8192. Эти значения — моментальный снимок, не средние значения за обработку.

После benchmark выполнены две отдельные разрешённые проверки: `section6` — 2 Qwen, `coverage_notes` — 2 Qwen, каждая при `MAX_LLM_REQUESTS=4`. Совокупно начато 37 новых запросов Qwen, из них 36 завершены и сохранены. Авторизованный общий максимум 48 не превышен. Ни одна проверка не применяла изменения к основному заданию.

Оптимизация Quick Draft до benchmark: режим обходит глубокий академический rewrite и многократные comparisons, сохраняя исходный анализ claims, источник, детерминированное планирование и DRAFT-маркировку. Эффект на полном живом цикле пока не доказан: benchmark прервался до создания notes. По текущим audit нет основания удалять проверки claims как «дубликаты» ради скорости. Цель 5–7 минут для лекции 5–10 минут не подтверждена.

## P0: разбор остановки и офлайн восстановление

Запрос №32 завершился в 23:09:10,867, его `GroundedDecisions` сохранён. Запрос №33 начался в 23:09:10,903 и не имеет HTTP-ответа в журнале worker или audit-файла. Последняя выборка ресурсов сделана через 428,423 с после старта. Windows зарегистрировала попытку перехода в сон от `winlogon.exe` (Kernel-Power 187, 23:09:27), вход в сон (42, 23:09:28) и выход из него (107, 23:09:30). Ollama успела начать генерацию последнего ответа. Код выхода Python, событие аварии приложения, OOM и сброс GPU не установлены. Совпадение со сном помогает выбрать условия ретеста, но не доказывает, какой процесс завершил worker.

Основной проход (№1–15) включал 4 `ClaimBatch`, 6 `ClaimRepairs`, 3 `GroundedDecisions`, 2 `CriticDecisions`. Восстановление покрытия (№16–33) включало 6 `ClaimBatch`, 10 `ClaimRepairs` и 2 `GroundedDecisions`, последний из которых оборвался. Все 33 старта имеют транспортный `attempt=1`. Это не исключает повтор предметной работы или второй раунд лексических исправлений. Отдельный журнал зафиксировал 5 попаданий в кэш проверок. Сохранённые модельные времена составили 149,757 с для основного прохода и 227,472 с для восстановления. Для каждого завершённого запроса доступен audit с точным prompt, схемой, моделью и токенами. [Журнал всех 33 попыток](../data/quality/v163-quick-draft-offline-replay-20261122-v2/historical-attempts.json).

Запросы №8 и №16 имели одинаковые входы и разные ответы. Сортировка случайных имён файлов вначале возвращала более поздний ответ, из-за чего следующий prompt ремонта уже не совпадал с сохранённым. Теперь выбирается первый пригодный audit по времени сохранения с повторной валидацией. Quick Draft откладывает второй проход восстановления покрытия, сохраняя ограничения, цитаты и исходные сегменты как пробелы проверки. Проверки утверждений и Full Verification выполняются по прежним правилам. Контрольная копия на 27 сохранённых сегментах использовала 15 audit-ответов при заблокированном транспорте, собрала 19 разделов конспекта и создала DRAFT из 5 слайдов и 5 PDF-страниц. 12 утверждений вошли в слайды, 9 source ID остались в диагностике пропусков. HTTP загрузка обоих экспортов, пяти PNG и DOCX прошла. VERIFIED выгрузка заблокирована.

Новый холодный прогон может дать другое число окон, исправлений и запросов. Контрольное значение — 15 вызовов для сохранённого основного прохода, а не верхняя граница. 40 новых запросов остаются жёстким пределом одного запуска. Изменение исходников меняет ключи, в которые входит их хеш. Совпадающие кэши проверяются штатно, старые записи не переписываются. В проверенной копии повторное использование шло через точные audit-входы и текущие валидаторы.

## Один контролируемый живой ретест

Запускать после разрешения на живой ретест. Система должна оставаться активной на время обработки. Оставьте сервер в отдельном открытом терминале PowerShell. Из корня проекта:

```powershell
$env:DATA_DIR='C:\Projects\LectureFlow_AI\data\quality\v163-quick-draft-retest-20261122\data'
if (Test-Path -LiteralPath $env:DATA_DIR) { throw 'Choose a fresh isolated DATA_DIR' }
$env:PORT='8770'
$env:MAX_LLM_REQUESTS='40'
$env:MIN_DURATION_SECONDS='60'
$env:ASR_REANALYSIS='false'
$env:TRANSCRIPT_PREPARATION='evidence_first'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8770 --workers 1
```

После сообщения `Application startup complete` выполните из второго терминала ровно одну загрузку:

```powershell
.\.venv\Scripts\python.exe -m scripts.smoke_video 'data/quality/v163-short-e2e-20261113/data/jobs/2627b816-dcf0-4b2e-b043-eac7f7f874c8/input.mp4' --language ru --presentation-language source --verification-mode quick_draft --draft --url http://127.0.0.1:8770 --timeout 1800 --report 'data/quality/v163-quick-draft-retest-20261122/smoke-report.json'
```

При остановке сохраните `app.log`, `inference-attempts.jsonl`, `worker-interruption.json` после запуска сервера на том же `DATA_DIR` и все готовые checkpoint. Повторная отправка видео начинает новое задание. Для восстановления сохранённого ASR используйте явный Resume только после отдельного разрешения на новый бюджет.

## Живой ретест 22 ноября 2026

**FAIL для полного Quick Draft.** Одна загрузка оригинального ролика 120,04 с привела к заданию `a28e8dec-50c9-4bbf-abcb-4f8544a05944` в изолированном каталоге. Worker сохранил статус `needs_review` и код `content_quality`. На третьем планируемом слайде редакторский gate отклонил короткое одиночное утверждение «Матрицы обозначаются заглавными буквами и заключаются в скобки» с причиной `isolated short assertion needs grouping`. Утверждение опирается на source 4, 00:13,88, совпадающий с исходной транскрипцией. Сохранение 16 разделов конспекта было последним завершённым этапом перед планированием и отказом. Экспорт PPTX/PDF не запускался, сбоя worker не было. Загрузки Draft и VERIFIED вернули 409. Исходный транскрипт и DOCX с пометкой DRAFT / NOT VERIFIED вернули 200.

По сохранённому состоянию worker обработка заняла 119,770 с до записи времени завершения. Smoke-клиент измерил 120,404 с от загрузки до проверки результата. FFmpeg извлёк аудио за 0,146 с. Whisper large-v3 на CUDA занял 28,547 с, стадия ASR с записью результата — 28,562 с. Все 27 русских сегментов совпадают с предыдущей расшифровкой этого файла по тексту и таймкодам. Анализ `concepts` занял 89,872 с, включая сборку конспекта. Между сохранением `educational-content.json` и `verified-notes.json` прошло 0,017 с. Это файловый интервал, а не отдельно профилированная стадия. Планирование до отказа заняло 0,077 с.

Начато и завершено 16 из разрешённых 40 запросов Qwen3:8b, все с HTTP 200. Выполнены 4 `ClaimBatch`, 7 `ClaimRepairs`, 3 `GroundedDecisions` и 2 `CriticDecisions`. Попаданий в кэши ответов, проверок и анализа нет. Ollama сообщила 88,544 с модельного времени. На RTX 5060 Laptop измерено до 96% загрузки и 6692 МиБ VRAM на этапе `concepts`. Временный запрос Windows на удержание системы активной сработал, профиль не зафиксировал разницы времени, указывающей на сон. Системные параметры питания не изменялись.

Готова сохранённая демонстрация v6. Живому Quick Draft ещё нужна редакторски корректная группировка коротких утверждений без потери источников. В конспекте этого прогона также есть неудачный заголовок «в матрицы» и повтор определения. Выполнен ровно один прогон, без повторной загрузки и без Full Verification. SHA-256 совпали у всех 178 защищённых артефактов. [Машиночитаемый отчёт](../data/quality/v163-quick-draft-retest-20261122/benchmark-report.json).

## Один полный живой Quick Draft, 22 ноября 2026

Новая изолированная загрузка того же 120,04-секундного видео через FastAPI завершилась `draft` за 122,687 с от загрузки до HTTP-проверок (worker: 122,247 с). Стенограмма: Whisper large-v3, 27 русских сегментов, 26,887 с. Concepts вместе со сборкой конспекта: 81,418 с; отдельное время notes не профилируется. Quality/планирование: 0,025 с; PPTX/PDF с рендерингом LibreOffice: 12,582 с. Четырнадцать попыток Qwen3:8b из лимита 40, все завершены: 4 ClaimBatch, 5 ClaimRepairs, 3 GroundedDecisions, 2 CriticDecisions. Cache hits: 0. Живой результат: 14 разделов конспекта, 5 слайдов и 5 страниц PDF. Пять PNG и черновые загрузки доступны; VERIFIED заблокирован. Исходные файлы этого прогона сохранены без перезаписи в `data/quality/v163-quick-draft-live-20261122-v2/`. После измерения адресная офлайн-поправка убрала второй смысловой повтор и вернула доказанный claim об обозначениях; результат этой поправки пока проверен только офлайн, без второго живого запуска.

## V17 baseline audit — 2026-11-24

From the saved cold 8:31 Quick Draft `inference-attempts.jsonl`: 54 started
and completed local Qwen attempts: 12 ClaimBatch, 26 ClaimRepairs,
9 GroundedDecisions and 7 CriticDecisions. Prompt characters by type:
50,034; 131,452; 40,675; 48,083 respectively (270,244 total).
No exact cache hits or failed attempts occurred in this saved run.
Measured total remained 483.744 s: ASR 98.204 s, concepts/notes 367.572 s,
planning/quality 0.081 s, export 13.922 s. No V17 speedup is measured.

## V17 compact request payload — 2026-11-24

The ClaimBatch and ClaimRepairs prompts now encode their JSON evidence arrays
without optional whitespace. The saved cold-run audit contains 12 ClaimBatch
and 26 ClaimRepairs requests. Parsing each historical array and serializing
it with the new separators preserved every JSON value while reducing their
combined array text from 128,256 to 122,893 characters (5,363 characters,
4.18%). The reduction is an offline input-size measurement, not a measured
runtime or model-call reduction. Full source, scientific and coverage checks
are unchanged. Historical generated-response keys may miss because the prompt
bytes change; exact old cache reuse is not claimed. A new cold benchmark has
not been executed.

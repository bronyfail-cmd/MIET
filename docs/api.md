# API модуля

## Загрузчик методик (app/methods/base.py)
- `load_methodologies(data_dir=None) -> (methods, errors)`:
  `methods` — словарь `{id: Methodology}`, `errors` — список `{"file", "error"}`
  для битых JSON (загрузка не падает).

## Methodology
Поля: `id`, `title`, `kind` ("scale" | "choice" | "ipsative" | "open"), `demo`, `spec`.
- `questions() -> list[dict]`: формат вопроса для движка:
  `{"id": "<method>.<n>", "text": str, "type": "scale"|"choice"|"open",
    "options": [{"value": int, "label": str}, ...]}`
  Для `open`-вопросов `options` пуст, ответ — текст; в вопросе также есть
  `parts` и `answer_fields` — отдельные поля ввода для пунктов а)/б)/в) и
  пояснений (см. `docs/contracts.md`).
- `qid(n) -> str`: id вопроса `<method>.<n>`.
- `options_for(item) -> list[dict]`: варианты для шаблона;
  баллы ключей и скобки вида "(-3)" в label не попадают.
- `score(answers) -> dict`: результат методики (формат — `docs/portrait_format.md`);
  `answers = {qid: int | str | None}`, None = пропуск.
- `check_keys() -> list[str]`: внутренние проблемы ключей (пусто = ок).
- `level_for(percent) -> dict`: уровень по доле набранного.

## Движок (app/engine.py)
`Survey(methods: dict, method_ids: list, answers=None, position=0)`
- `flow` — список вопросов: блоки идут целыми в порядке `method_ids`;
- `total`, `position`, `current()`;
- `next()`, `prev()`, `is_last()`, `is_last_in_method()`;
- `answer(qid, value)` — ValueError, если value нет среди вариантов (для open
  принимается текст);
- `skip(qid)` — пропуск (значение None);
- `answers` — `{qid: value | None}`;
- `grouped_answers() -> {method_id: {qid: value | None}}` — группировка по спектрам;
- `progress() -> {"done", "total", "percent"}`;
- `unanswered() -> list[qid]`;
- `errors -> [{"method_id", "error"}]`: неизвестный или упавший блок изолируется,
  опрос продолжается без него.

## Сборщик (app/collector.py)
- `check_result_format(result) -> list[str]`: пусто = формат корректен.
- `Collector.submit(result, team=None, elapsed=None)`;
- `Collector.pick_best(method_id)`: выбор лучшей реализации пары:
  корректность формата → полнота (answered) → скорость (elapsed);
- `Collector.build_portrait(method_ids) -> portrait`: missing/invalid не теряются;
- `collect_from_methods(methods, grouped_answers, person=None) -> portrait`: прямой сбор из методик.

## Валидатор (app/validator.py)
`validate(methods, load_errors, expected_ids=None, min_methods=None) -> report`
`report = {"ok": bool, "methods": [id...], "issues": [{"level", "method", "check", "message"}]}`
level: "error" (запуск запрещён) / "warning". Проверки: presence, load, format,
integrity (дубликаты id, пустые тексты), keys, sums, сценарии подсчёта.

## Веб-слой (app/web.py)
Вспомогательные функции:
- `method_order() -> list[str]` — общий порядок методик из конфигурации.
- `assigned_methods(user_id) -> set[str]` — множество `method_id` из
  `method_assignments` для пользователя.
- `method_order_for_user(user_id) -> list[str]` — порядок с учётом назначения:
  пустое назначение = все методики, иначе только назначенные в общем порядке.
- `load_survey(attempt)` — создаёт `Survey` с порядком для владельца попытки.
- `join_open_answer(fields, values)` / `split_open_answer(value, fields)` —
  сборка ответа письменного блока из отдельных полей и обратное распределение
  сохранённого текста по полям для предзаполнения формы.
- `attempt_with_user(attempt_id)` / `attempt_answers_data(attempt)` — попытка с
  данными студента (включая пол и возраст) и её ответы, сгруппированные по
  методикам; используются страницей ответов и CSV-экспортом ответов.
- `filtered_results(args)` — выборка результатов для `/admin` и экспорта;
  фильтры: `group`, `method`, `level`, `status`, `q` (ФИО), `date_from`,
  `date_to`; сортировка `sort=new|old|name` (по умолчанию `new`).

| Метод | Путь | Роль | Назначение |
| --- | --- | --- | --- |
| GET | /health | — | проверка живости (200) |
| GET/POST | /register | — | регистрация студента: обязательные пол (М/Ж), возраст 14–100, ФИО и группа |
| GET/POST | /login, POST /logout | — | вход/выход |
| GET | /cabinet | студент | список попыток и кнопка «Пройти/Продолжить опрос» (состав методик не показывается) |
| POST | /survey/start | студент | создать/продолжить попытку, показать общую инструкцию и инструкцию текущей методики |
| GET/POST | /survey/<id>/continue | студент | экран паузы между блоками |
| GET/POST | /survey/<id> | студент | вопрос, приём ответа (`next`/`prev`/`finish`/`skip`; для open — `value_0`, `value_1`, …), общая и индивидуальная инструкция перед новой методикой (`action=start_method`) |
| GET | /thanks/<id> | владелец | экран «Спасибо за участие!» после завершения |
| GET | /result/<id> | преподаватель | «Портрет личности» |
| GET | /result/<id>/export.json, export.csv | преподаватель | экспорт попытки |
| GET | /admin | преподаватель | результаты, фильтры, сортировка, назначение методик |
| POST | /admin/assign | преподаватель | сохранить назначение методик студенту (`user_id`, `method_ids[]`) |
| GET | /admin/answers/<attempt_id> | преподаватель | ответы студента по попытке |
| GET | /admin/export.csv | преподаватель | выгрузка результатов (с полом и возрастом) |
| GET | /admin/export_answers.csv | преподаватель | выгрузка всех вопросов и ответов по фильтрам админки |
| GET | /admin/export_matrix.csv | преподаватель | матрица шкал для SPSS |
| GET | /admin/validate | преподаватель | отчёт валидатора (ссылка в меню скрыта) |

### Общая и индивидуальная инструкция в веб-слое
- Перед стартом `survey_start` рендерит `instruction.html` с общей инструкцией
  и `method_instruction` — текстом `instruction` методики текущего вопроса;
  кнопка «Начать тестирование» ведёт на `/survey/<id>`.
- При входе на первый вопрос новой методики (`is_block_start`) и отсутствии
  ключа `f"{attempt_id}:{position}"` в `session["seen_instructions"]`
  рендерится `instruction.html` с `block_instruction=True`,
  `method_instruction` этой методики и кнопкой «Продолжить».
- POST с `action=start_method` добавляет ключ в сессию и перенаправляет на
  вопрос; повторно для этого блока инструкция не показывается.
- Номер и название методики в шаблон не передаются и ученику не показываются.

### Назначение методик
- `POST /admin/assign` принимает `user_id` и повторяющиеся `method_ids`;
  сохраняет только известные методики в `method_assignments`.
- Если набор изменился, у студента удаляются ответы незавершённых попыток и
  `position` сбрасывается в `0`; при том же наборе прогресс сохраняется.
- Завершённые попытки не изменяются.

## CLI
`flask --app wsgi init-db | create-teacher EMAIL "ФИО" | validate | run [--port N]`
(команда `create-teacher` интерактивно запрашивает пароль).

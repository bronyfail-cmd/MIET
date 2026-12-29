# Контракты данных

## Вопрос (методика → движок)
```json
{"id": "critical_thinking.1", "text": "…", "type": "scale|choice|open",
 "options": [{"value": 1, "label": "Совсем не согласен"}]}
```
Для вопросов с `type: "open"` поле `options` пустое, ответ — текст; дополнительно
передаётся `answer_fields` — список полей ввода `{"label": "а)"|"" ,
"letter": "а"|"" , "prompt": str}`. Каждая строка с меткой а)/б)/в) и каждая
строка без метки (например, «Обоснуй свой выбор.») становится отдельным полем.

### Формат options
Поддерживаются два вида `options` для `choice`-вопросов:
- `["строка", ...]` — список подписей; значение варианта — его индекс.
- `[{"value": int, "label": str}, ...]` — явные значение и подпись.

## Файл методики (`app/methods/data/<id>.json`)
```json
{
  "id": "critical_thinking",
  "title": "Критическое мышление",
  "kind": "scale",                       // или "choice" / "ipsative" / "open"
  "demo": false,
  "scale": {"min": 1, "max": 5, "labels": {"1": "…"}},
  "subscales": {"analysis": "Анализ информации"},
  "questions": [
    {"n": 1, "text": "…", "subscale": "analysis", "reverse": false}
  ],
  "levels": [
    {"upto": 0.4, "name": "низкий", "text": "…"},
    {"upto": 0.7, "name": "средний", "text": "…"},
    {"upto": 1.0, "name": "высокий", "text": "…"}
  ]
}
```
- `scale`: балл = значение (для `reverse` — `min + max − значение`).
- `choice`: у вопроса `options: [...]` и `correct: <индекс верного>`; 1 балл за верный.
- Уровень выбирается по доле набранного от максимума: первый `upto`, не меньший доли.
- Поле `instruction` обязательно для каждой методики: его текст выводится
  ученику на экране `instruction.html` перед началом соответствующего блока
  вместе с общей инструкцией из `app/templates/_general_instructions.html`.
  Номер и название методики при этом не показываются.

### kind="ipsative" (ипсативные методики выбора)

Для методик, где ответ — выбор одного варианта из пары, а баллы считаются как
частота выборов каждой категории:
```json
{
  "id": "communication_styles",
  "kind": "ipsative",
  "subscales": {"action": "Действие", "people": "Люди"},
  "interpretations": {"action": "Стиль «Действие»", "people": "Стиль «Люди»"},
  "questions": [
    {"n": 1, "text": "…", "options": [
      {"value": 0, "label": "А: …", "subscale": "action"},
      {"value": 1, "label": "Б: …", "subscale": "people"}
    ]}
  ],
  "levels": [
    {"upto": 0.34, "name": "низкий"},
    {"upto": 0.66, "name": "средний"},
    {"upto": 1.0, "name": "высокий"}
  ]
}
```
- У каждого варианта обязателен `subscale`, входящий в `subscales`; поле `correct`
  не используется и считается ошибкой.
- `counts[subscale]` — число выбранных вариантов этой категории (пропуски не
  учитываются). `subscales[имя] = {"score": count, "max": N, "percent": count/N}`,
  где `N` — общее число вопросов.
- Доминанта — субшкала с максимальным `count` (при равенстве — первая по порядку
  в `subscales`). `score = counts[dom]`, `max_score = N`, `percent = score/N`.
- `interpretation` берётся из `interpretations[dom]`; если текста нет — из уровня.
- `levels_note` (необязательно) фиксирует, что пороги условные.

### kind="open" (открытые задания с обоснованием)

Используется в методике 15 (`logical_reasoning`): студент вводит текстовый
ответ и обоснование.
```json
{
  "id": "logical_reasoning",
  "kind": "open",
  "categories": {
    "1": {"title": "Умение делать логические умозаключения", "questions": [2, 3, 4]}
  },
  "questions": [
    {
      "n": 1,
      "category": "3",
      "max": 4,
      "text": "Текст задания…",
      "parts": [
        {
          "prompt": "а) …",
          "answer_keywords": ["нет"],
          "answer_points": 1,
          "just_keywords": ["сух", "свет"],
          "just_points": 2
        }
      ]
    }
  ],
  "levels": [{"upto": 0.4, "name": "низкий"}, {"upto": 0.7, "name": "средний"}, {"upto": 1.0, "name": "высокий"}]
}
```
- У каждого задания обязательны `parts`; `categories` связывают категории со
  списками номеров вопросов.
- Студент заполняет отдельную строку для каждого пункта `answer_fields`
  (а)/б)/в) и пояснения); значения объединяются в одну строку вида
  `"а) ...\nб) ...\n..."` и сохраняются в `answers.value`; пропуск — `None`.
  Старые одиночные ответы (`value`) поддерживаются как резервный вариант.
  Баллы начисляются за вхождение ключевых слов (без учёта регистра) в текст
  ответа: `answer_keywords` → `answer_points`, `just_keywords` → `just_points`;
  сумма ограничивается `max`.
- По категориям формируются субшкалы; статус формирования: `сформирована`
  (набраны все `answer_max` и `just_max`), `частично` (есть баллы за ответ),
  иначе `несформирована`.
- Итоговый `status` — `incomplete`, если пропущено более 20% заданий.

## Результат методики (методика → сборщик)
```json
{"method_id": "…", "title": "…", "score": 21.0, "max_score": 30.0, "percent": 0.7,
 "level": "высокий", "interpretation": "…",
 "subscales": {"Анализ информации": {"score": 12, "max": 15, "percent": 0.8}},
 "answered": 6, "skipped": [], "status": "ok|incomplete"}
```

## Портрет личности (сборщик → интерфейс)
```json
{"person": {"name": "…", "group": "…", "gender": "М|Ж", "age": 21}, "generated_at": "ISO-8601",
 "sections": [ /* результат методики | {"method_id","status":"missing|invalid"} */ ],
 "summary": {"expected": 3, "ok": 3, "incomplete": 0, "missing": [], "invalid": [], "block_errors": []}}
```
В портрет попадают только методики, входящие в поток попытки (с учётом
назначения преподавателем).

## Назначение методик (БД)
Таблица `method_assignments`:
- `user_id` — ссылка на `users.id` (студент);
- `method_id` — id методики;
- уникальная пара `(user_id, method_id)`, индекс `idx_assignments_user`.
Отсутствие строк для студента означает прохождение всех методик. Набор
`method_id` определяет поток вопросов и раздел «Портрет».

## Отчёт валидатора
```json
{"ok": true, "methods": ["…"],
 "issues": [{"level": "error|warning", "method": "…", "check": "presence|load|questions|integrity|keys|format|scoring|sums|content", "message": "…"}]}
```
Проверки: наличие и загрузка методик, непустые вопросы, уникальность id,
минимум два варианта ответа, корректность ключей и уровней, пробный прогон
(все мин. / все макс. / все пропуски), формат результата, сумма субшкал = общий балл.

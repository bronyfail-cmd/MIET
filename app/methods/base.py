"""Контракт тематического блока (методики).

Каждая методика описывается JSON-файлом в app/methods/data/ и загружается
классом Methodology. Движок опроса знает только про интерфейс
questions() / score(), а логику ключей и интерпретации держит сама методика.

Формат вопроса (то, что получает движок):
    {"id": "<method>.<n>", "text": str, "type": "scale" | "choice",
     "options": [{"value": int, "label": str}, ...]}

Формат результата (то, что получает сборщик):
    {"method_id": str, "title": str, "score": float, "max_score": float,
     "percent": float, "level": str, "interpretation": str,
     "subscales": {name: {"score": float, "max": float, "percent": float}},
     "answered": int, "skipped": [question_id, ...], "status": "ok" | "incomplete"}
"""
import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"

# Если пропущено больше этой доли вопросов, результат помечается "incomplete".
MAX_SKIPPED_SHARE = 0.2

RESULT_FIELDS = (
    "method_id", "title", "score", "max_score", "percent",
    "level", "interpretation", "subscales", "answered", "skipped", "status",
)

_OPEN_ITEM_RE = re.compile(r"^\s*([а-яёa-z])\s*[\)\.]\s*(.*)$", re.IGNORECASE)


def open_answer_fields(parts):
    """Разбивает части открытого задания на отдельные поля ответа.

    Каждая строка с меткой «а)», «б)», «в)» становится отдельным полем;
    строки без метки (например, «Обоснуй свой выбор.») — тоже отдельными
    полями. Текст вопроса при этом не дублируется в сохранённом ответе.
    """
    fields = []
    for part in parts:
        prompt = str(part.get("prompt", "")).strip()
        if not prompt:
            continue
        for line in prompt.splitlines():
            line = line.strip()
            if not line:
                continue
            match = _OPEN_ITEM_RE.match(line)
            if match:
                letter = match.group(1).lower()
                fields.append({"label": f"{letter})", "letter": letter, "prompt": line})
            else:
                fields.append({"label": "", "letter": "", "prompt": line})
    return fields


class MethodologyError(Exception):
    """Ошибка в описании методики или в переданных ей данных."""


class Methodology:
    def __init__(self, spec):
        self.spec = spec
        self.id = spec["id"]
        self.num = int(spec.get("num", 0))
        self.title = spec["title"]
        self.kind = spec.get("kind", "scale")
        self.description = spec.get("description", "")
        self.instruction = spec.get("instruction", "")
        self.demo = bool(spec.get("demo", False))
        self._items = spec["questions"]
        self._levels = spec["levels"]
        self._subscales = spec.get("subscales", {})
        self._interpretations = spec.get("interpretations", {})
        self._scale = spec.get("scale", {"min": 1, "max": 5, "labels": {}})
        self._categories = spec.get("categories", {})
        if self.kind == "ipsative" and (not self._subscales or not self._interpretations):
            raise MethodologyError("для ipsative нужны subscales и interpretations")
        if self.kind == "open" and (not self._items or not self._categories
                                    or any(not item.get("parts") for item in self._items)):
            raise MethodologyError("для open нужны questions, parts и categories")

    # ---------- вопросы ----------
    def qid(self, n):
        return f"{self.id}.{n}"

    def options_for(self, item):
        if self.kind == "open":
            return []
        if self.kind in ("choice", "ipsative"):
            out = []
            for i, opt in enumerate(item["options"]):
                if isinstance(opt, dict):
                    value = opt.get("value", i)
                    label = str(opt.get("label", ""))
                else:
                    value = i
                    label = str(opt)
                # Убираем баллы типа "(-3)", "(-2)" из label
                label = re.sub(r'\s*\(-?\d+\)\s*', ' ', label).strip()
                # Добавляем нумерацию: "1) Вариант"
                out.append({"value": value, "label": label})
            return out
        lo, hi = self._scale["min"], self._scale["max"]
        disp = self._scale.get("display_labels", {})
        labels = self._scale.get("labels", {})
        out = []
        for i, v in enumerate(range(lo, hi + 1)):
            lab = disp.get(str(v)) or labels.get(str(v), str(v))
            if str(lab).isdigit() or (str(lab).startswith('-') and str(lab)[1:].isdigit()):
                lab = str(v)
            lab = re.sub(r"\s*\(-?\d+\)\s*", " ", lab).strip()
            out.append({"value": v, "label": lab})
        return out

    def questions(self):
        out = []
        for item in self._items:
            qtype = "open" if self.kind == "open" else ("choice" if self.kind == "choice" else "scale")
            question = {
                "id": self.qid(item["n"]),
                "text": item["text"],
                "type": qtype,
                "options": self.options_for(item),
            }
            if self.kind == "open":
                question["parts"] = item["parts"]
                question["answer_fields"] = open_answer_fields(item["parts"])
            out.append(question)
        return out

    def check_keys(self):
        """Проверка самих ключей методики (используется валидатором)."""
        problems = []
        for item in self._items:
            if self.kind == "choice":
                correct = item.get("correct")
                if not isinstance(correct, int) or not 0 <= correct < len(item.get("options", [])):
                    problems.append(f"вопрос {item['n']}: ключ {correct!r} не указывает на вариант ответа")
            elif self.kind == "ipsative":
                options = item.get("options", [])
                if len(options) < 2:
                    problems.append(f"вопрос {item['n']}: меньше двух вариантов ответа")
                if "correct" in item:
                    problems.append(f"вопрос {item['n']}: поле correct недопустимо для ipsative")
                for opt in options:
                    if not isinstance(opt, dict) or "subscale" not in opt:
                        problems.append(f"вопрос {item['n']}: у варианта нет subscale")
                    elif opt["subscale"] not in self._subscales:
                        problems.append(
                            f"вопрос {item['n']}: неизвестная субшкала {opt['subscale']!r}")
            elif item.get("subscale") and item["subscale"] not in self._subscales:
                problems.append(f"вопрос {item['n']}: неизвестная субшкала {item['subscale']!r}")
        previous = 0.0
        for level in self._levels:
            if level["upto"] <= previous and previous:
                problems.append("границы уровней должны возрастать")
            previous = level["upto"]
        if not self._levels or self._levels[-1]["upto"] < 1:
            problems.append("последний уровень должен покрывать значения до 1.0")
        return problems

    # ---------- подсчёт ----------
    def _item_points(self, item, value):
        """Баллы за один ответ. Бросает MethodologyError, если ответ вне допустимых."""
        if self.kind == "choice":
            if not isinstance(value, int) or not 0 <= value < len(item["options"]):
                raise MethodologyError(f"недопустимый вариант {value!r} для вопроса {item['n']}")
            return 1 if value == item["correct"] else 0
        lo, hi = self._scale["min"], self._scale["max"]
        if not isinstance(value, int) or not lo <= value <= hi:
            raise MethodologyError(f"ответ {value!r} вне шкалы {lo}..{hi} (вопрос {item['n']})")
        return lo + hi - value if item.get("reverse") else value

    def _item_max(self, item):
        return 1 if self.kind == "choice" else self._scale["max"]

    def level_for(self, percent):
        for level in self._levels:
            if percent <= level["upto"]:
                return level
        return self._levels[-1]

    def _score_open(self, answers):
        total = 0.0
        max_total = 0.0
        skipped = []
        answered = 0
        categories = {}
        for key, meta in self._categories.items():
            categories[key] = {
                "answer_score": 0, "answer_max": 0,
                "just_score": 0, "just_max": 0, "max": 0,
            }
            for item in self._items:
                if item["n"] not in meta.get("questions", []):
                    continue
                categories[key]["max"] += item["max"]
                for part in item["parts"]:
                    categories[key]["answer_max"] += part.get("answer_points", 0)
                    categories[key]["just_max"] += part.get("just_points", 0)

        for item in self._items:
            qid = self.qid(item["n"])
            text = answers.get(qid)
            if text is None:
                skipped.append(qid)
                continue
            answered += 1
            text = str(text).lower()
            category = categories[str(item["category"])]
            for part in item["parts"]:
                if any(k.lower() in text for k in part.get("answer_keywords", [])):
                    points = part.get("answer_points", 0)
                    total += points
                    category["answer_score"] += points
                if any(k.lower() in text for k in part.get("just_keywords", [])):
                    points = part.get("just_points", 0)
                    total += points
                    category["just_score"] += points
            max_total += item["max"]

        subscales = {}
        for key, meta in self._categories.items():
            category = categories[key]
            if (category["answer_score"] >= category["answer_max"]
                    and category["just_score"] >= category["just_max"]):
                formation = "сформирована"
            elif category["answer_score"] > 0:
                formation = "частично"
            else:
                formation = "несформирована"
            score = category["answer_score"] + category["just_score"]
            subscales[meta["title"]] = {
                "score": score,
                "max": category["max"],
                "percent": round(score / category["max"], 4) if category["max"] else 0.0,
                "formation": formation,
            }

        percent = round(total / max_total, 4) if max_total else 0.0
        too_many_skips = len(skipped) > MAX_SKIPPED_SHARE * len(self._items)
        level = self.level_for(percent)
        return {
            "method_id": self.id,
            "title": self.title,
            "score": total,
            "max_score": max_total,
            "percent": percent,
            "level": level["name"],
            "interpretation": level["text"] if answered else "Нет ответов — вывод невозможен.",
            "subscales": subscales,
            "answered": answered,
            "skipped": skipped,
            "status": "incomplete" if too_many_skips or not answered else "ok",
        }

    def _score_ipsative(self, answers):
        total_n = len(self._items)
        counts = {key: 0 for key in self._subscales}
        skipped = []
        answered = 0
        for item in self._items:
            qid = self.qid(item["n"])
            value = answers.get(qid)
            if value is None:
                skipped.append(qid)
                continue
            options = item.get("options", [])
            if not isinstance(value, int) or not 0 <= value < len(options):
                raise MethodologyError(f"недопустимый вариант {value!r} для вопроса {item['n']}")
            opt = options[value]
            sub = opt.get("subscale") if isinstance(opt, dict) else None
            if sub not in counts:
                raise MethodologyError(
                    f"вариант {value!r} вопроса {item['n']} без корректной субшкалы")
            counts[sub] += 1
            answered += 1

        dom = None
        for key in self._subscales:
            if dom is None or counts[key] > counts[dom]:
                dom = key
        score = counts[dom] if dom is not None else 0
        max_score = total_n
        percent = round(score / max_score, 4) if max_score else 0.0
        too_many_skips = len(skipped) > MAX_SKIPPED_SHARE * total_n
        level = self.level_for(percent)
        interpretation = (self._interpretations.get(dom)
                          or level.get("text") or level.get("name", ""))
        subscales = {}
        for key in self._subscales:
            subscales[self._subscales[key]] = {
                "score": counts[key],
                "max": max_score,
                "percent": round(counts[key] / max_score, 4) if max_score else 0.0,
            }
        return {
            "method_id": self.id,
            "title": self.title,
            "score": score,
            "max_score": max_score,
            "percent": percent,
            "level": level["name"],
            "interpretation": interpretation,
            "subscales": subscales,
            "answered": answered,
            "skipped": skipped,
            "status": "incomplete" if too_many_skips or not answered else "ok",
        }

    def score(self, answers):
        """answers: {question_id: int | None}. None или отсутствие ключа = пропуск."""
        if self.kind == "open":
            return self._score_open(answers)
        if self.kind == "ipsative":
            return self._score_ipsative(answers)
        total = 0.0
        max_total = 0.0
        skipped = []
        sub = {}
        answered = 0
        for item in self._items:
            qid = self.qid(item["n"])
            value = answers.get(qid)
            if value is None:
                skipped.append(qid)
                continue
            points = self._item_points(item, value)
            top = self._item_max(item)
            total += points
            max_total += top
            answered += 1
            key = item.get("subscale")
            if key:
                s = sub.setdefault(key, {"score": 0.0, "max": 0.0})
                s["score"] += points
                s["max"] += top

        # Нормировка по отвеченным вопросам: пропуск не штрафует, но фиксируется.
        percent = round(total / max_total, 4) if max_total else 0.0
        too_many_skips = len(skipped) > MAX_SKIPPED_SHARE * len(self._items)
        level = self.level_for(percent)
        subscales = {}
        for key, s in sub.items():
            name = self._subscales.get(key, key)
            subscales[name] = {
                "score": s["score"], "max": s["max"],
                "percent": round(s["score"] / s["max"], 4) if s["max"] else 0.0,
            }
        return {
            "method_id": self.id,
            "title": self.title,
            "score": total,
            "max_score": max_total,
            "percent": percent,
            "level": level["name"],
            "interpretation": level["text"] if answered else "Нет ответов — вывод невозможен.",
            "subscales": subscales,
            "answered": answered,
            "skipped": skipped,
            "status": "incomplete" if too_many_skips or not answered else "ok",
        }


def load_methodologies(directory=DATA_DIR):
    """Загружает все *.json из каталога. Битые файлы не роняют приложение —
    они возвращаются вторым значением как список ошибок (их покажет валидатор)."""
    methods, errors = {}, []
    for path in sorted(Path(directory).glob("*.json")):
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
            method = Methodology(spec)
            if method.id in methods:
                raise MethodologyError(f"дубликат id методики {method.id}")
            methods[method.id] = method
        except (OSError, ValueError, KeyError, MethodologyError) as exc:
            errors.append({"file": path.name, "error": f"{type(exc).__name__}: {exc}"})
    return methods, errors

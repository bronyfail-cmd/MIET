import csv
import functools
import io
import json
import re

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify,
                   redirect, render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from .collector import collect_from_methods
from .db import get_db
from .engine import Survey
from .validator import validate

NAME_RE  = re.compile(r"^[А-Яа-яЁёA-Za-z]+(?:[ -][А-Яа-яЁёA-Za-z]+)+$")
GROUP_RE = re.compile(r"^[А-Яа-яЁёA-Za-z0-9][^,;]*$")
GENDERS = ("М", "Ж")
AGE_RE = re.compile(r"^\d{1,3}$")

bp = Blueprint("web", __name__)


@bp.app_template_filter()
def num(value):
    if value is None:
        return ""
    f = float(value)
    return str(int(f)) if f == int(f) else f"{f:.1f}"


# ---------- вспомогательное ----------
@bp.before_app_request
def load_user():
    uid = session.get("user_id")
    g.user = None
    if uid is not None:
        g.user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def login_required(view):
    @functools.wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("web.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def teacher_required(view):
    @functools.wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("web.login", next=request.path))
        if g.user["role"] != "teacher":
            abort(403)
        return view(*a, **kw)
    return wrapped


def method_order():
    return current_app.config["METHOD_ORDER"] or list(current_app.methods)


def assigned_methods(user_id):
    rows = get_db().execute(
        "SELECT method_id FROM method_assignments WHERE user_id = ?", (user_id,)).fetchall()
    return {r["method_id"] for r in rows}


def method_order_for_user(user_id):
    order = method_order()
    assigned = assigned_methods(user_id)
    if not assigned:
        return order
    selected = [mid for mid in order if mid in assigned]
    return selected or order


def get_attempt(attempt_id):
    """Попытка доступна владельцу и преподавателю."""
    row = get_db().execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
    if row is None:
        abort(404)
    if row["user_id"] != g.user["id"] and g.user["role"] != "teacher":
        abort(403)
    return row


def load_survey(attempt):
    rows = get_db().execute(
        "SELECT question_id, value FROM answers WHERE attempt_id = ?", (attempt["id"],)).fetchall()
    return Survey(current_app.methods, method_order_for_user(attempt["user_id"]),
                  answers={r["question_id"]: r["value"] for r in rows},
                  position=attempt["position"])


def save_answer(attempt_id, survey, qid, value):
    method_id = survey._find(qid)["method_id"]
    db = get_db()
    db.execute(
        "INSERT INTO answers (attempt_id, question_id, method_id, value) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(attempt_id, question_id) DO UPDATE SET value = excluded.value",
        (attempt_id, qid, method_id, value))


def join_open_answer(fields, values):
    fields = fields or []
    if not fields:
        return ""
    values = list(values or [])
    values += [""] * max(0, len(fields) - len(values))
    if not any(value.strip() for value in values):
        return ""
    if len(fields) == 1:
        return values[0].strip()
    lines = []
    for field, value in zip(fields, values):
        value = value.strip()
        label = field.get("label") or ""
        lines.append(f"{label} {value}".rstrip() if label else value)
    return "\n".join(lines)


def split_open_answer(value, fields):
    fields = fields or []
    if not fields:
        return []
    text = "" if value is None else str(value)
    if len(fields) == 1:
        return [text]
    values = [""] * len(fields)
    for index, line in enumerate(text.split("\n")[:len(fields)]):
        line = line.strip()
        label = fields[index].get("label") or ""
        if label and line.startswith(label):
            line = line[len(label):].strip()
        values[index] = line
    return values


# ---------- общие страницы ----------
@bp.route("/")
def index():
    if g.user:
        return redirect(url_for("web.cabinet"))
    return render_template("index.html")


@bp.route("/health")
def health():
    report = validate(current_app.methods, current_app.method_errors)
    return jsonify(status="ok" if report["ok"] else "degraded", methods=report["methods"])


# ---------- аккаунты ----------
@bp.route("/register", methods=("GET", "POST"))
def register():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        name = request.form.get("full_name", "").strip()
        group = request.form.get("study_group", "").strip()
        gender = request.form.get("gender", "").strip().upper()
        age_raw = request.form.get("age", "").strip()
        password = request.form.get("password", "")
        age = int(age_raw) if AGE_RE.fullmatch(age_raw) else None
        error = None
        if gender not in GENDERS:
            error = "Выберите пол."
        elif age is None or not 14 <= age <= 100:
            error = "Укажите возраст от 14 до 100 лет."
        elif "@" not in email or len(email) < 5:
            error = "Введите корректный e-mail."
        elif len(name) < 3:
            error = "Введите ФИО."
        elif not NAME_RE.match(name):
            error = "ФИО: минимум два слова, только буквы."
        elif group and not GROUP_RE.match(group):
            error = "Группа: начните с буквы или цифры, без запятых и точек с запятой."
        elif len(password) < 6:
            error = "Пароль должен быть не короче 6 символов."
        if error is None:
            db = get_db()
            try:
                db.execute(
                    "INSERT INTO users (email, full_name, study_group, gender, age, password_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (email, name, group, gender, age, generate_password_hash(password)))
                db.commit()
            except Exception:
                error = "Пользователь с таким e-mail уже есть."
            else:
                flash("Регистрация прошла успешно, войдите.", "ok")
                return redirect(url_for("web.login"))
        flash(error, "error")
    return render_template("register.html")


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], request.form.get("password", "")):
            flash("Неверный e-mail или пароль.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("web.cabinet"))
    return render_template("login.html")


@bp.route("/logout", methods=("POST",))
def logout():
    session.clear()
    return redirect(url_for("web.index"))


# ---------- личный кабинет ----------
@bp.route("/cabinet")
@login_required
def cabinet():
    attempts = get_db().execute(
        "SELECT * FROM attempts WHERE user_id = ? ORDER BY id DESC", (g.user["id"],)).fetchall()
    return render_template("cabinet.html", attempts=attempts)


@bp.route("/survey/start", methods=("POST",))
@login_required
def survey_start():
    db = get_db()
    open_attempt = db.execute(
        "SELECT id FROM attempts WHERE user_id = ? AND status = 'in_progress' ORDER BY id DESC LIMIT 1",
        (g.user["id"],)).fetchone()
    if open_attempt:
        attempt_id = open_attempt["id"]
    else:
        cur = db.execute("INSERT INTO attempts (user_id) VALUES (?)", (g.user["id"],))
        db.commit()
        attempt_id = cur.lastrowid
    survey = load_survey(get_attempt(attempt_id))
    question = survey.current()
    method = current_app.methods.get(question["method_id"]) if question else None
    return render_template("instruction.html", attempt_id=attempt_id,
                           method_instruction=method.instruction if method else "")


@bp.route("/survey/<int:attempt_id>/continue", methods=("GET", "POST"))
@login_required
def interstitial(attempt_id):
    attempt = get_attempt(attempt_id)
    if attempt["user_id"] != g.user["id"]:
        abort(403)
    if attempt["status"] == "finished":
        return redirect(url_for("web.thanks", attempt_id=attempt_id))
    if request.method == "POST":
        sv = load_survey(attempt)
        q = sv.current()
        if (q is not None and not sv.is_last()
                and sv.is_last_in_method() and q["id"] in sv.answers):
            sv.next()
            db = get_db()
            db.execute("UPDATE attempts SET position = ? WHERE id = ?",
                       (sv.position, attempt_id))
            db.commit()
        return redirect(url_for("web.survey", attempt_id=attempt_id))
    return render_template("interstitial.html", attempt_id=attempt_id)


# ---------- прохождение опроса ----------
@bp.route("/survey/<int:attempt_id>", methods=("GET", "POST"))
@login_required
def survey(attempt_id):
    attempt = get_attempt(attempt_id)
    if attempt["user_id"] != g.user["id"]:
        abort(403)
    if attempt["status"] == "finished":
        return redirect(url_for("web.thanks", attempt_id=attempt_id))
    sv = load_survey(attempt)
    if sv.total == 0:
        return render_template("error.html", message="Нет доступных вопросов: ни один блок не ответил.",
                               errors=sv.errors), 503

    question = sv.current()
    is_block_start = (sv.position > 0
                      and sv.flow[sv.position - 1]["method_id"] != question["method_id"])
    instr_key = f"{attempt_id}:{sv.position}"
    seen_instr = list(session.get("seen_instructions", []))

    if request.method == "POST":
        action = request.form.get("action", "next")
        if action == "start_method":
            if is_block_start and instr_key not in seen_instr:
                session["seen_instructions"] = seen_instr + [instr_key]
            return redirect(url_for("web.survey", attempt_id=attempt_id))
        qid = request.form.get("question_id", "")
        raw = request.form.get("value", "")
        current = sv.current()
        is_open = bool(current and current.get("type") == "open")
        if is_open:
            fields = current.get("answer_fields") or []
            if fields and any(key.startswith("value_") for key in request.form):
                raw = join_open_answer(
                    fields, [request.form.get(f"value_{i}", "") for i in range(len(fields))])
        try:
            if action in ("next", "finish"):
                if is_open:
                    sv.answer(qid, raw)
                    save_answer(attempt_id, sv, qid, raw)
                elif raw != "":
                    sv.answer(qid, int(raw))
                    save_answer(attempt_id, sv, qid, int(raw))
                elif qid not in sv.answers:
                    flash("Выберите один из вариантов ответа.", "error")
                    return redirect(url_for("web.survey", attempt_id=attempt_id))
        except (ValueError, KeyError):
            flash("Некорректный ответ.", "error")
            return redirect(url_for("web.survey", attempt_id=attempt_id))

        if action == "skip":
            sv.skip(qid)
            save_answer(attempt_id, sv, qid, None)
            if sv.is_last_in_method() and not sv.is_last():
                db = get_db()
                db.execute("UPDATE attempts SET position = ? WHERE id = ?",
                           (sv.position, attempt_id))
                db.commit()
                return redirect(url_for("web.interstitial", attempt_id=attempt_id))
            sv.next()
            db = get_db()
            db.execute("UPDATE attempts SET position = ? WHERE id = ?", (sv.position, attempt_id))
            db.commit()
            return redirect(url_for("web.survey", attempt_id=attempt_id))

        if action == "prev":
            sv.prev()
        elif action == "finish":
            return finish_attempt(attempt, sv)
        elif action == "next":
            if sv.is_last_in_method() and not sv.is_last():
                db = get_db()
                db.execute("UPDATE attempts SET position = ? WHERE id = ?",
                           (sv.position, attempt_id))
                db.commit()
                return redirect(url_for("web.interstitial", attempt_id=attempt_id))
            sv.next()
        db = get_db()
        db.execute("UPDATE attempts SET position = ? WHERE id = ?", (sv.position, attempt_id))
        db.commit()
        return redirect(url_for("web.survey", attempt_id=attempt_id))

    if is_block_start and instr_key not in seen_instr:
        method = current_app.methods.get(question["method_id"])
        return render_template("instruction.html", attempt_id=attempt_id,
                               block_instruction=True,
                               method_instruction=method.instruction if method else "")
    current_answer = sv.answers.get(question["id"])
    open_values = []
    if question.get("type") == "open":
        open_values = split_open_answer(current_answer, question.get("answer_fields"))
    return render_template("survey.html", attempt=attempt, q=question,
                           current_answer=current_answer, open_values=open_values,
                           progress=sv.progress(), is_last=sv.is_last(),
                           position=sv.position, total=sv.total, block_errors=sv.errors)


def finish_attempt(attempt, sv):
    portrait = collect_from_methods(
        current_app.methods, sv.grouped_answers(),
        person={"name": g.user["full_name"], "group": g.user["study_group"],
                "gender": g.user["gender"], "age": g.user["age"]})
    portrait["summary"]["block_errors"] = sv.errors
    db = get_db()
    db.execute("DELETE FROM results WHERE attempt_id = ?", (attempt["id"],))
    for s in portrait["sections"]:
        db.execute(
            "INSERT INTO results (attempt_id, method_id, title, score, max_score, percent, level, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (attempt["id"], s["method_id"],
             s.get("title") or current_app.methods[s["method_id"]].title,
             s.get("score"), s.get("max_score"), s.get("percent"), s.get("level"), s["status"]))
    db.execute(
        "UPDATE attempts SET status = 'finished', finished_at = datetime('now'), portrait = ? WHERE id = ?",
        (json.dumps(portrait, ensure_ascii=False), attempt["id"]))
    db.commit()
    return redirect(url_for("web.thanks", attempt_id=attempt["id"]))


# ---------- результаты ----------
@bp.route("/thanks/<int:attempt_id>")
@login_required
def thanks(attempt_id):
    attempt = get_attempt(attempt_id)
    if attempt["user_id"] != g.user["id"]:
        abort(403)
    return render_template("thanks.html", attempt=attempt)


def portrait_of(attempt):
    if attempt["status"] != "finished" or not attempt["portrait"]:
        abort(404)
    return json.loads(attempt["portrait"])


@bp.route("/result/<int:attempt_id>")
@teacher_required
def result(attempt_id):
    attempt = get_attempt(attempt_id)
    if attempt["status"] != "finished":
        return redirect(url_for("web.survey", attempt_id=attempt_id))
    return render_template("result.html", attempt=attempt, portrait=portrait_of(attempt))


@bp.route("/result/<int:attempt_id>/export.json")
@teacher_required
def export_json(attempt_id):
    attempt = get_attempt(attempt_id)
    return Response(json.dumps(portrait_of(attempt), ensure_ascii=False, indent=2),
                    mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename=portrait_{attempt_id}.json"})


def rows_to_csv(rows, header):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    w.writerows(rows)
    return "﻿" + buf.getvalue()  # BOM, чтобы Excel открыл кириллицу


@bp.route("/result/<int:attempt_id>/export.csv")
@teacher_required
def export_csv(attempt_id):
    attempt = get_attempt(attempt_id)
    portrait = portrait_of(attempt)
    rows = [(s.get("title", s["method_id"]), s.get("score", ""), s.get("max_score", ""),
             f"{s.get('percent', 0) * 100:.0f}%" if "percent" in s else "", s.get("level", ""),
             s.get("interpretation", ""), s["status"]) for s in portrait["sections"]]
    return Response(rows_to_csv(rows, ["Методика", "Балл", "Максимум", "Процент", "Уровень", "Вывод", "Статус"]),
                    mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=portrait_{attempt_id}.csv"})


# ---------- раздел преподавателя: фильтрация данных ----------
def filtered_results(args):
    sql = ("SELECT a.id AS attempt_id, u.full_name, u.study_group, u.gender, u.age, "
           "a.finished_at, r.method_id, r.title, r.score, r.max_score, r.percent, r.level, r.status "
           "FROM results r JOIN attempts a ON a.id = r.attempt_id JOIN users u ON u.id = a.user_id WHERE 1=1")
    params = []
    if args.get("group"):
        sql += " AND u.study_group = ?"
        params.append(args["group"])
    if args.get("method"):
        sql += " AND r.method_id = ?"
        params.append(args["method"])
    if args.get("level"):
        sql += " AND r.level = ?"
        params.append(args["level"])
    if args.get("status"):
        sql += " AND r.status = ?"
        params.append(args["status"])
    if args.get("q"):
        sql += " AND u.full_name LIKE ?"
        params.append(f"%{args['q']}%")
    if args.get("date_from"):
        sql += " AND date(a.finished_at) >= date(?)"
        params.append(args["date_from"])
    if args.get("date_to"):
        sql += " AND date(a.finished_at) <= date(?)"
        params.append(args["date_to"])
    sort = args.get("sort", "new")
    if sort == "old":
        sql += " ORDER BY a.finished_at ASC, r.method_id"
    elif sort == "name":
        sql += " ORDER BY u.full_name COLLATE NOCASE, a.finished_at DESC, r.method_id"
    else:
        sql += " ORDER BY a.finished_at DESC, r.method_id"
    return get_db().execute(sql, params).fetchall()


@bp.route("/admin")
@teacher_required
def admin():
    db = get_db()
    rows = filtered_results(request.args)
    groups = [r[0] for r in db.execute(
        "SELECT DISTINCT study_group FROM users WHERE study_group != '' ORDER BY 1")]
    students = db.execute(
        "SELECT id, email, full_name, study_group FROM users "
        "WHERE role = 'student' ORDER BY full_name, email").fetchall()
    student_id = request.args.get("student", type=int)
    selected_student = next((s for s in students if s["id"] == student_id), None)
    assigned = assigned_methods(selected_student["id"]) if selected_student else set()
    assignment_counts = {r["user_id"]: r["cnt"] for r in db.execute(
        "SELECT user_id, COUNT(*) AS cnt FROM method_assignments GROUP BY user_id")}
    ordered_methods = [(mid, current_app.methods[mid])
                       for mid in method_order() if mid in current_app.methods]
    return render_template("admin.html", rows=rows, groups=groups,
                           methods=current_app.methods, args=request.args,
                           students=students, selected_student=selected_student,
                           assigned=assigned, assignment_counts=assignment_counts,
                           ordered_methods=ordered_methods)


@bp.route("/admin/assign", methods=("POST",))
@teacher_required
def admin_assign():
    db = get_db()
    user_id = request.form.get("user_id", type=int)
    student = db.execute(
        "SELECT id FROM users WHERE id = ? AND role = 'student'", (user_id,)).fetchone()
    if student is None:
        flash("Студент не найден.", "error")
        return redirect(url_for("web.admin"))
    wanted = set(request.form.getlist("method_ids"))
    selected = [mid for mid in method_order()
                if mid in current_app.methods and mid in wanted]
    old_assigned = assigned_methods(user_id)
    db.execute("DELETE FROM method_assignments WHERE user_id = ?", (user_id,))
    for mid in selected:
        db.execute("INSERT INTO method_assignments (user_id, method_id) VALUES (?, ?)",
                   (user_id, mid))
    reset_attempts = 0
    if old_assigned != set(selected):
        open_attempts = db.execute(
            "SELECT id FROM attempts WHERE user_id = ? AND status = 'in_progress'",
            (user_id,)).fetchall()
        if open_attempts:
            db.execute(
                "DELETE FROM answers WHERE attempt_id IN "
                "(SELECT id FROM attempts WHERE user_id = ? AND status = 'in_progress')",
                (user_id,))
            db.execute(
                "UPDATE attempts SET position = 0 "
                "WHERE user_id = ? AND status = 'in_progress'", (user_id,))
            reset_attempts = len(open_attempts)
    db.commit()
    if selected:
        message = f"Сохранено назначение: методик {len(selected)}."
    else:
        message = "Назначение снято: студент проходит все методики."
    if reset_attempts:
        message += " Незавершённая попытка начнётся заново."
    flash(message, "ok")
    return redirect(url_for("web.admin", student=user_id))


def attempt_with_user(attempt_id):
    return get_db().execute(
        "SELECT a.*, u.full_name, u.study_group, u.email, u.gender, u.age FROM attempts a "
        "JOIN users u ON u.id = a.user_id WHERE a.id = ?", (attempt_id,)).fetchone()


def attempt_answers_data(attempt):
    db = get_db()
    rows = db.execute(
        "SELECT question_id, method_id, value FROM answers WHERE attempt_id = ?",
        (attempt["id"],)).fetchall()
    answers_by_method = {}
    for r in rows:
        answers_by_method.setdefault(r["method_id"], {})[r["question_id"]] = r["value"]

    order = [mid for mid in method_order() if mid in answers_by_method]
    order += sorted(set(answers_by_method) - set(order))
    methods_answers = []
    for mid in order:
        method = current_app.methods.get(mid)
        if method is None:
            continue
        method_answers = answers_by_method[mid]
        q_rows = []
        for q in method.questions():
            if q["id"] not in method_answers:
                continue
            value = method_answers[q["id"]]
            if value is None:
                shown = "Пропущен"
                status = "Пропущен"
            elif q["type"] == "open":
                shown = str(value) if str(value).strip() else "—"
                status = "Отвечен"
            else:
                shown = next((o["label"] for o in q["options"]
                              if str(o["value"]) == str(value)), str(value))
                status = "Отвечен"
            q_rows.append({"id": q["id"], "text": q["text"], "answer": shown,
                           "type": q["type"], "status": status})
        if q_rows:
            methods_answers.append({"method_id": mid, "title": method.title,
                                    "num": method.num, "questions": q_rows})
    return methods_answers


@bp.route("/admin/answers/<int:attempt_id>")
@teacher_required
def admin_answers(attempt_id):
    attempt = attempt_with_user(attempt_id)
    if attempt is None:
        abort(404)
    return render_template("admin_answers.html", attempt=attempt,
                           methods_answers=attempt_answers_data(attempt))


@bp.route("/admin/export.csv")
@teacher_required
def admin_export():
    rows = filtered_results(request.args)
    data = [(r["attempt_id"], r["full_name"], r["gender"] or "", r["age"] if r["age"] is not None else "",
             r["study_group"], r["finished_at"], r["title"],
             r["score"], r["max_score"], r["level"], r["status"]) for r in rows]
    return Response(
        rows_to_csv(data, ["Попытка", "ФИО", "Пол", "Возраст", "Группа", "Завершено",
                           "Методика", "Балл", "Максимум", "Уровень", "Статус"]),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=results.csv"})


@bp.route("/admin/export_answers.csv")
@teacher_required
def admin_export_answers():
    rows = filtered_results(request.args)
    data = []
    seen = set()
    for r in rows:
        attempt_id = r["attempt_id"]
        if attempt_id in seen:
            continue
        seen.add(attempt_id)
        attempt = attempt_with_user(attempt_id)
        if attempt is None:
            continue
        for method in attempt_answers_data(attempt):
            method_title = f"{method['num']}. {method['title']}"
            for q in method["questions"]:
                data.append((
                    attempt["id"], attempt["full_name"],
                    attempt["gender"] or "",
                    attempt["age"] if attempt["age"] is not None else "",
                    attempt["study_group"], attempt["email"],
                    attempt["finished_at"] or "",
                    method_title, q["text"], q["answer"], q["status"],
                ))
    header = ["Попытка", "ФИО", "Пол", "Возраст", "Группа", "E-mail", "Завершено",
              "Методика", "Вопрос", "Ответ", "Статус"]
    return Response(
        rows_to_csv(data, header),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=answers.csv"})


@bp.route("/admin/export_matrix.csv")
@teacher_required
def admin_export_matrix():
    """Экспорт матрицы всех результатов для SPSS: строки=испытуемые, столбцы=шкалы."""
    rows = filtered_results(request.args)
    # Собираем уникальные шкалы
    scales = []
    for r in rows:
        attempt = get_db().execute(
            "SELECT portrait FROM attempts WHERE id = ?", (r["attempt_id"],)).fetchone()
        if attempt and attempt["portrait"]:
            portrait = json.loads(attempt["portrait"])
            for section in portrait.get("sections", []):
                for sub_name in section.get("subscales", {}).keys():
                    scale_key = f"{section['method_id']}_{sub_name}"
                    if scale_key not in scales:
                        scales.append(scale_key)
    
    # Заголовок
    header = ["attempt_id", "ФИО", "Группа", "Завершено"] + scales
    # Данные
    data = []
    seen_attempts = set()
    for r in rows:
        if r["attempt_id"] in seen_attempts:
            continue
        seen_attempts.add(r["attempt_id"])
        
        attempt = get_db().execute(
            "SELECT portrait FROM attempts WHERE id = ?", (r["attempt_id"],)).fetchone()
        row = [r["attempt_id"], r["full_name"], r["study_group"], r["finished_at"]]
        
        scale_values = {s: "" for s in scales}
        if attempt and attempt["portrait"]:
            portrait = json.loads(attempt["portrait"])
            for section in portrait.get("sections", []):
                for sub_name, sub_data in section.get("subscales", {}).items():
                    scale_key = f"{section['method_id']}_{sub_name}"
                    if scale_key in scale_values:
                        scale_values[scale_key] = sub_data.get("score", "")
        
        row += [scale_values[s] for s in scales]
        data.append(row)
    
    return Response(
        rows_to_csv(data, header),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=matrix_spss.csv"})


@bp.route("/admin/validate")
@teacher_required
def admin_validate():
    report = validate(current_app.methods, current_app.method_errors,
                      min_methods=current_app.config["MIN_METHODS"])
    return render_template("validate.html", report=report)

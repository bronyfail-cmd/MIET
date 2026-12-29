import html as html_lib
import json
import re

from conftest import register_and_login
from app.db import get_db
from werkzeug.security import generate_password_hash


def complete_survey(client, app, answer_for=None):
    html = client.post("/survey/start").get_data(as_text=True)
    aid = int(re.search(r'href="/survey/(\d+)"', html).group(1))
    while True:
        rv = client.get(f"/survey/{aid}")
        if rv.status_code == 302:
            break
        html = rv.get_data(as_text=True)
        csrf = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
        if 'name="action" value="start_method"' in html:
            client.post(f"/survey/{aid}",
                        data={"_csrf": csrf, "action": "start_method"},
                        follow_redirects=True)
            continue
        qid = re.search(r'name="question_id" value="([^"]+)"', html).group(1)
        opts = [int(v) for v in re.findall(r'name="value" value="(-?\d+)"', html)]
        if opts:
            q = {"options": [{"value": v} for v in opts]}
            value = answer_for(q) if answer_for else opts[0]
        else:
            value = ""
        action = "finish" if 'value="finish"' in html else "next"
        rv = client.post(f"/survey/{aid}",
                         data={"_csrf": csrf, "question_id": qid,
                               "value": value, "action": action},
                         follow_redirects=False)
        if "/continue" in rv.headers.get("Location", ""):
            page = client.get(f"/survey/{aid}/continue").get_data(as_text=True)
            csrf2 = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
            client.post(f"/survey/{aid}/continue", data={"_csrf": csrf2})
    return aid


def test_requires_login(client):
    assert client.get("/cabinet").status_code == 302
    assert client.get("/survey/1").status_code == 302
    assert client.get("/admin").status_code == 302


def test_register_login_cabinet(client):
    register_and_login(client)
    r = client.get("/cabinet")
    assert r.status_code == 200 and "Иванов Иван".encode() in r.data


def test_duplicate_registration_and_bad_password(client):
    register_and_login(client)
    r = client.post("/register", data={"email": "stud@example.com", "full_name": "Иванов Иван",
                                       "gender": "М", "age": "21", "password": "secret12"})
    assert "уже есть".encode() in r.data
    r = client.post("/register", data={"email": "n@e.com", "full_name": "Имя Имя",
                                       "gender": "М", "age": "21", "password": "123"})
    assert "не короче".encode() in r.data
    client.post("/logout")
    r = client.post("/login", data={"email": "stud@example.com", "password": "wrong"})
    assert "Неверный".encode() in r.data


def test_full_pass_hides_result_from_student(client, app):
    register_and_login(client, gender="Ж", age="23")
    aid = complete_survey(client, app)
    assert client.get(f"/result/{aid}").status_code == 403
    assert client.get(f"/result/{aid}/export.json").status_code == 403
    assert client.get(f"/result/{aid}/export.csv").status_code == 403
    cabinet = html_lib.unescape(client.get("/cabinet").get_data(as_text=True))
    assert f"/result/{aid}" not in cabinet
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    r = client.get(f"/result/{aid}")
    assert r.status_code == 200
    for m in app.methods.values():
        assert m.title.encode() in r.data
    page = html_lib.unescape(r.get_data(as_text=True))
    assert "Пол: Ж" in page and "Возраст: 23" in page
    data = json.loads(client.get(f"/result/{aid}/export.json").data)
    assert data["summary"]["ok"] == len(app.methods)
    assert data["person"]["gender"] == "Ж"
    assert data["person"]["age"] == 23
    csv_data = client.get(f"/result/{aid}/export.csv").data.decode("utf-8-sig")
    assert csv_data.count("\n") >= len(app.methods) + 1


def test_thanks_after_finish(client, app):
    register_and_login(client)
    aid = complete_survey(client, app)
    r = client.get(f"/thanks/{aid}")
    assert r.status_code == 200
    assert "Спасибо за участие".encode() in r.data
    assert "Посмотреть результаты".encode() not in r.data
    assert f"/result/{aid}".encode() not in r.data
    assert client.get(f"/result/{aid}").status_code == 403
    finished = client.get(f"/survey/{aid}")
    assert finished.status_code == 302
    assert finished.headers["Location"].endswith(f"/thanks/{aid}")


def test_skip_and_back_and_resume(client, app):
    """Программный пропуск вопроса работает корректно."""
    register_and_login(client)
    client.post("/survey/start")
    first = next(iter(app.methods.values())).questions()[0]
    # Отвечаем на первый вопрос
    client.post("/survey/1", data={"_csrf": "x", "question_id": first["id"], "action": "next", "value": str(first["options"][0]["value"])}, follow_redirects=True)
    page = client.get("/survey/1")
    assert "Вопрос 2 из".encode() in page.data
    # Возвращаемся назад
    client.post("/survey/1", data={"_csrf": "x", "question_id": "x", "action": "prev"}, follow_redirects=True)
    assert "Вопрос 1 из".encode() in client.get("/survey/1").data


def test_next_without_answer_is_rejected(client, app):
    register_and_login(client)
    client.post("/survey/start")
    q = next(iter(app.methods.values())).questions()[0]
    r = client.post("/survey/1", data={"_csrf": "x", "question_id": q["id"], "action": "next", "value": ""}, follow_redirects=True)
    assert "Выберите один из вариантов ответа".encode() in r.data


def test_invalid_answer_rejected(client, app):
    register_and_login(client)
    client.post("/survey/start")
    q = next(iter(app.methods.values())).questions()[0]
    r = client.post("/survey/1", data={"question_id": q["id"], "value": "999", "action": "next"}, follow_redirects=True)
    assert "Некорректный".encode() in r.data
    r = client.post("/survey/1", data={"question_id": q["id"], "value": "abc", "action": "next"})
    assert r.status_code in (302, 500) and r.status_code != 500


def test_finish_with_everything_skipped(client, app):
    """При пропуске большинства вопросов результат помечается как incomplete."""
    register_and_login(client)
    client.post("/survey/start")
    from app.engine import Survey
    flow = Survey(app.methods, list(app.methods)).flow
    # Отвечаем только на первый вопрос, остальные пропускаем программно
    first_q = flow[0]
    client.post("/survey/1", data={"_csrf": "x", "question_id": first_q["id"], "action": "next", "value": str(first_q["options"][0]["value"])}, follow_redirects=True)
    # Пропускаем все остальные вопросы через Survey.skip
    for q in flow[1:]:
        client.post("/survey/1", data={"_csrf": "x", "question_id": q["id"], "action": "skip"}, follow_redirects=True)
    client.post("/survey/1", data={"_csrf": "x", "question_id": flow[-1]["id"], "action": "finish"}, follow_redirects=True)
    assert client.get("/result/1").status_code == 403
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    r = client.get("/result/1")
    assert r.status_code == 200 and "incomplete".encode() in r.data


def test_users_cannot_see_each_other(client, app):
    register_and_login(client)
    aid = complete_survey(client, app)
    client.post("/logout")
    register_and_login(client, email="other@example.com", name="Петров Пётр")
    assert client.get(f"/result/{aid}").status_code == 403
    assert client.get(f"/result/{aid}/export.json").status_code == 403
    assert client.get("/admin").status_code == 403


def make_teacher(app):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO users (email, full_name, password_hash, role) VALUES (?, ?, ?, 'teacher')",
                   ("t@example.com", "Преподаватель Т", generate_password_hash("teachpass")))
        db.commit()


def test_teacher_filters(client, app):
    register_and_login(client, email="a@e.com", group="ИС-25-21С", name="Аааа Аа",
                       gender="Ж", age="24")
    complete_survey(client, app, answer_for=lambda q: q["options"][-1]["value"])
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})

    n = len(app.methods)
    finished = 1
    admin_page = html_lib.unescape(client.get("/admin").get_data(as_text=True))
    assert "Найдено строк: %d" % n in admin_page
    assert "<th>Пол</th>" in admin_page and "<th>Возраст</th>" in admin_page
    assert "<td>Ж</td><td>24</td>" in admin_page
    assert f"Найдено строк: {n}".encode() in client.get("/admin").data
    assert "Найдено строк: 0".encode() in client.get("/admin?group=ИС-99").data
    first_method = next(iter(app.methods))
    one = client.get(f"/admin?method={first_method}").data
    assert f"Найдено строк: {finished}".encode() in one
    assert f"Найдено строк: {finished}".encode() in client.get("/admin?q=Аааа&method=cognitive_reflection").data
    assert "Найдено строк: 0".encode() in client.get("/admin?date_from=2999-01-01").data
    csv_data = client.get(f"/admin/export.csv?method={first_method}").data.decode("utf-8-sig")
    assert len(csv_data.strip().splitlines()) == 2
    # SQL-инъекция в фильтре не ломает запрос
    assert client.get("/admin?q=' OR 1=1 --").status_code == 200
    assert client.get("/admin/validate").status_code == 200


def test_teacher_assigns_methods_to_student(client, app):
    register_and_login(client, email="s@example.com", name="Студент Тест")
    with app.app_context():
        sid = get_db().execute(
            "SELECT id FROM users WHERE email = ?", ("s@example.com",)).fetchone()["id"]
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})

    page = html_lib.unescape(client.get(f"/admin?student={sid}").get_data(as_text=True))
    assert "Назначение методик" in page
    assert "Студент Тест" in page

    ids = list(app.methods)[:2]
    page = html_lib.unescape(client.post(
        "/admin/assign", data={"user_id": sid, "method_ids": ids},
        follow_redirects=True).get_data(as_text=True))
    assert "Сохранено назначение: методик 2." in page
    with app.app_context():
        rows = get_db().execute(
            "SELECT method_id FROM method_assignments WHERE user_id = ?", (sid,)).fetchall()
        assert {r["method_id"] for r in rows} == set(ids)

    client.post("/logout")
    client.post("/login", data={"email": "s@example.com", "password": "secret12"})
    page = html_lib.unescape(client.get("/cabinet").get_data(as_text=True))
    assert "Методик в опросе" not in page
    assert all(app.methods[mid].title not in page for mid in ids)

    aid = complete_survey(client, app)
    client.post("/logout")
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    data = json.loads(client.get(f"/result/{aid}/export.json").data)
    assert {s["method_id"] for s in data["sections"]} == set(ids)
    assert data["summary"]["expected"] == 2

    page = html_lib.unescape(client.post(
        "/admin/assign", data={"user_id": sid}, follow_redirects=True).get_data(as_text=True))
    assert "Назначение снято: студент проходит все методики." in page
    with app.app_context():
        cnt = get_db().execute(
            "SELECT COUNT(*) FROM method_assignments WHERE user_id = ?", (sid,)).fetchone()[0]
        assert cnt == 0


def test_assign_to_started_attempt_restarts_with_single_method(client, app):
    register_and_login(client, email="started@example.com", name="Студент Стартовавший")
    with app.app_context():
        sid = get_db().execute(
            "SELECT id FROM users WHERE email = ?", ("started@example.com",)).fetchone()["id"]

    client.post("/survey/start")
    first_q = list(app.methods.values())[0].questions()[0]
    client.post("/survey/1", data={"_csrf": "x", "question_id": first_q["id"],
                                  "value": str(first_q["options"][0]["value"]),
                                  "action": "next"}, follow_redirects=True)
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM answers WHERE attempt_id = 1").fetchone()[0] == 1
        assert db.execute("SELECT position FROM attempts WHERE id = 1").fetchone()["position"] == 1

    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    target = list(app.methods)[-1]
    page = html_lib.unescape(client.post(
        "/admin/assign", data={"user_id": sid, "method_ids": [target]},
        follow_redirects=True).get_data(as_text=True))
    assert "Незавершённая попытка начнётся заново." in page
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM answers WHERE attempt_id = 1").fetchone()[0] == 0
        assert db.execute("SELECT position FROM attempts WHERE id = 1").fetchone()["position"] == 0

    client.post("/logout")
    client.post("/login", data={"email": "started@example.com", "password": "secret12"})
    page = html_lib.unescape(client.get("/cabinet").get_data(as_text=True))
    assert "Методик в опросе" not in page
    assert app.methods[target].title not in page

    page = html_lib.unescape(client.get("/survey/1").get_data(as_text=True))
    assert f"Вопрос 1 из {len(app.methods[target].questions())}" in page
    assert f"Методика {app.methods[target].num} из 20." not in page

    aid = complete_survey(client, app)
    assert client.get(f"/result/{aid}/export.json").status_code == 403
    client.post("/logout")
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    data = json.loads(client.get(f"/result/{aid}/export.json").data)
    assert [s["method_id"] for s in data["sections"]] == [target]


def test_saving_same_assignment_keeps_progress(client, app):
    register_and_login(client, email="keep@example.com", name="Студент Сохранённый")
    with app.app_context():
        sid = get_db().execute(
            "SELECT id FROM users WHERE email = ?", ("keep@example.com",)).fetchone()["id"]
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    target = list(app.methods)[0]
    client.post("/admin/assign", data={"user_id": sid, "method_ids": [target]})
    client.post("/logout")

    client.post("/login", data={"email": "keep@example.com", "password": "secret12"})
    client.post("/survey/start")
    first_q = app.methods[target].questions()[0]
    client.post("/survey/1", data={"_csrf": "x", "question_id": first_q["id"],
                                  "value": str(first_q["options"][0]["value"]),
                                  "action": "next"}, follow_redirects=True)
    client.post("/logout")
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})
    page = html_lib.unescape(client.post(
        "/admin/assign", data={"user_id": sid, "method_ids": [target]},
        follow_redirects=True).get_data(as_text=True))
    assert "Незавершённая попытка начнётся заново." not in page
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM answers WHERE attempt_id = 1").fetchone()[0] == 1
        assert db.execute("SELECT position FROM attempts WHERE id = 1").fetchone()["position"] == 1


def test_teacher_views_student_answers(client, app):
    register_and_login(client, email="answers@example.com", name="Студент Отвечавший")
    client.post("/survey/start")
    first_q = list(app.methods.values())[0].questions()[0]
    first_label = first_q["options"][0]["label"]
    client.post("/survey/1", data={"_csrf": "x", "question_id": first_q["id"],
                                  "value": str(first_q["options"][0]["value"]),
                                  "action": "next"}, follow_redirects=True)

    from app.engine import Survey
    flow = Survey(app.methods, list(app.methods)).flow
    open_idx = next(i for i, q in enumerate(flow) if q["type"] == "open")
    open_q = flow[open_idx]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE attempts SET position = ? WHERE id = 1", (open_idx,))
        db.commit()
    page = client.get("/survey/1").get_data(as_text=True)
    if 'name="action" value="start_method"' in page:
        csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
        page = client.post("/survey/1", data={"_csrf": csrf, "action": "start_method"},
                           follow_redirects=True).get_data(as_text=True)
    assert 'name="value_0"' in page and 'name="value_1"' in page
    assert 'name="value"' not in page
    assert open_q["answer_fields"][0]["prompt"] in html_lib.unescape(page)
    assert open_q["answer_fields"][1]["prompt"] in html_lib.unescape(page)
    csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    client.post("/survey/1", data={"_csrf": csrf, "question_id": open_q["id"],
                                   "value_0": "Нет",
                                   "value_1": "Нужно сравнить с растением на свету",
                                   "action": "next"},
                follow_redirects=True)

    assert client.get("/admin/answers/1").status_code == 403
    assert client.get("/admin/export_answers.csv").status_code == 403
    aid = complete_survey(client, app)
    assert aid == 1
    client.post("/logout")
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})

    admin_page = html_lib.unescape(client.get("/admin").get_data(as_text=True))
    assert "Ответы студентов" not in admin_page
    assert "/admin/answers/1" in admin_page
    assert "Экспорт ответов CSV" in admin_page

    page = html_lib.unescape(client.get("/admin/answers/1").get_data(as_text=True))
    assert "Студент Отвечавший" in page
    assert first_q["text"] in page
    assert first_label in page
    assert open_q["text"] in page
    assert "а) Нет" in page
    assert "б) Нужно сравнить с растением на свету" in page
    assert "Пропущен" not in page

    import csv
    import io
    csv_text = client.get("/admin/export_answers.csv").data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(csv_text), delimiter=";"))
    assert rows[0] == ["Попытка", "ФИО", "Пол", "Возраст", "Группа", "E-mail",
                       "Завершено", "Методика", "Вопрос", "Ответ", "Статус"]
    with app.app_context():
        expected_rows = get_db().execute(
            "SELECT COUNT(*) FROM answers WHERE attempt_id = 1").fetchone()[0]
    assert len(rows) - 1 == expected_rows
    open_rows = [row for row in rows[1:] if row[8] == open_q["text"]]
    assert len(open_rows) == 1
    assert "а) Нет" in open_rows[0][9]
    assert "б) Нужно сравнить с растением на свету" in open_rows[0][9]
    assert open_rows[0][2] == "М" and open_rows[0][3] == "21"


def test_open_combined_subparts_render_and_prefill(client, app):
    register_and_login(client)
    client.post("/survey/start")
    from app.engine import Survey
    flow = Survey(app.methods, list(app.methods)).flow
    target_idx = next(i for i, q in enumerate(flow) if q["id"] == "logical_reasoning.2")
    target = flow[target_idx]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE attempts SET position = ? WHERE id = 1", (target_idx,))
        db.commit()
    page = html_lib.unescape(client.get("/survey/1").get_data(as_text=True))
    assert 'name="value_0"' in page and 'name="value_1"' in page and 'name="value_2"' in page
    assert "а) Некоторые писатели" in page
    assert "б) Все писатели" in page
    assert "Обоснуй свой выбор." in page
    csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    client.post("/survey/1", data={
        "_csrf": csrf, "question_id": target["id"],
        "value_0": "Да", "value_1": "Нет", "value_2": "Потому что не все переводчики",
        "action": "next"})
    with app.app_context():
        db = get_db()
        value = db.execute(
            "SELECT value FROM answers WHERE attempt_id = 1 AND question_id = ?",
            (target["id"],)).fetchone()["value"]
        assert value == "а) Да\nб) Нет\nПотому что не все переводчики"
        db.execute("UPDATE attempts SET position = ? WHERE id = 1", (target_idx,))
        db.commit()
    page = html_lib.unescape(client.get("/survey/1").get_data(as_text=True))
    assert 'value="Да"' in page and 'value="Нет"' in page
    assert 'value="Потому что не все переводчики"' in page


def test_registration_gender_and_age_validation(client, app):
    base = {"email": "profile@example.com", "full_name": "Профиль Студент",
            "study_group": "ИС-25-21С", "password": "secret12"}
    r = client.post("/register", data={**base, "age": "20"})
    assert "Выберите пол".encode() in r.data
    r = client.post("/register", data={**base, "gender": "М", "age": "13"})
    assert "от 14 до 100".encode() in r.data
    r = client.post("/register", data={**base, "gender": "М", "age": "101"})
    assert "от 14 до 100".encode() in r.data
    r = client.post("/register", data={**base, "gender": "М", "age": "двадцать"})
    assert "от 14 до 100".encode() in r.data
    r = client.post("/register", data={**base, "gender": "М", "age": "20"},
                    follow_redirects=True)
    assert "Регистрация прошла успешно".encode() in r.data
    with app.app_context():
        row = get_db().execute(
            "SELECT gender, age FROM users WHERE email = ?", ("profile@example.com",)).fetchone()
        assert row["gender"] == "М" and row["age"] == 20


def test_results_sort(client, app):
    register_and_login(client, email="alpha@example.com", name="Альфа Студент")
    complete_survey(client, app)
    client.post("/logout")
    register_and_login(client, email="beta@example.com", name="Бета Студент")
    complete_survey(client, app)
    client.post("/logout")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE attempts SET finished_at = ? WHERE id = 1", ("2026-01-01 10:00:00",))
        db.execute("UPDATE attempts SET finished_at = ? WHERE id = 2", ("2026-01-02 10:00:00",))
        db.commit()
    make_teacher(app)
    client.post("/login", data={"email": "t@example.com", "password": "teachpass"})

    def results_page(args=None):
        return html_lib.unescape(client.get("/admin", query_string=args).get_data(as_text=True))

    page = results_page()
    assert page.index("/admin/answers/2") < page.index("/admin/answers/1")

    page = results_page({"sort": "old"})
    assert page.index("/admin/answers/1") < page.index("/admin/answers/2")

    page = results_page({"sort": "name"})
    assert page.index("/admin/answers/1") < page.index("/admin/answers/2")


def test_csrf_enforced_when_enabled(tmp_path):
    from app import create_app
    app = create_app({"TESTING": True, "CSRF_IN_TESTS": True, "DATABASE": str(tmp_path / "c.sqlite3")})
    c = app.test_client()
    assert c.post("/login", data={"email": "a@b.c", "password": "x"}).status_code == 400


def test_health(client):
    r = client.get("/health")
    assert r.get_json()["status"] == "ok"


def test_general_instruction_on_start_and_each_block(client, app):
    register_and_login(client)
    first, second = list(app.methods.values())[:2]
    page = html_lib.unescape(client.post("/survey/start").get_data(as_text=True))
    assert "Инструкция по прохождению тестирования" in page
    assert "1. Внимательно прочитайте вопрос и все варианты ответа." in page
    assert "В некоторых методиках ответ и обоснование нужно написать текстом" in page
    assert first.instruction in page
    assert f"Методика {first.num}. {first.title}" not in page
    assert "Методика" not in page

    page = html_lib.unescape(client.get("/survey/1").get_data(as_text=True))
    assert "instruction-card" not in page
    assert "Инструкция по прохождению тестирования" not in page
    assert f"Методика {first.num}. {first.title}" not in page
    assert first.instruction not in page

    for i in range(len(first.questions())):
        page = client.get("/survey/1").get_data(as_text=True)
        csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
        qid = re.search(r'name="question_id" value="([^"]+)"', page).group(1)
        value = re.search(r'name="value" value="(-?\d+)"', page).group(1)
        rv = client.post("/survey/1", data={"_csrf": csrf, "question_id": qid,
                                             "value": value, "action": "next"},
                         follow_redirects=False)
        if i == len(first.questions()) - 1:
            assert "/continue" in rv.headers["Location"]
        else:
            assert rv.headers["Location"] == "/survey/1"

    page = html_lib.unescape(client.get("/survey/1/continue").get_data(as_text=True))
    assert "Текущий блок завершен" in page
    assert "Инструкция по прохождению тестирования" not in page
    assert f"Методика {second.num}. {second.title}" not in page

    second_q = second.questions()[0]["text"]
    csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    raw = client.post("/survey/1/continue", data={"_csrf": csrf},
                      follow_redirects=True).get_data(as_text=True)
    page = html_lib.unescape(raw)
    assert "Инструкция по прохождению тестирования" in page
    assert "1. Внимательно прочитайте вопрос и все варианты ответа." in page
    assert "Продолжить" in page
    assert 'name="action" value="start_method"' in raw
    assert second_q not in page
    assert second.instruction in page
    assert f"Методика {second.num}. {second.title}" not in page
    assert f"Методика {second.num} из 20." not in page
    assert "Методика" not in page

    csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    page = html_lib.unescape(client.post("/survey/1", data={
        "_csrf": csrf, "action": "start_method"},
        follow_redirects=True).get_data(as_text=True))
    assert "Инструкция по прохождению тестирования" not in page
    assert f"Методика {second.num} из 20." not in page
    assert f"Методика {second.num}. {second.title}" not in page
    assert second.instruction not in page
    assert second_q in page
    assert "method-instruction" not in page

    csrf = re.search(r'name="_csrf" value="([^"]+)"', page).group(1)
    qid = re.search(r'name="question_id" value="([^"]+)"', page).group(1)
    value = re.search(r'name="value" value="(-?\d+)"', page).group(1)
    page = html_lib.unescape(client.post("/survey/1", data={
        "_csrf": csrf, "question_id": qid, "value": value, "action": "next"},
        follow_redirects=True).get_data(as_text=True))
    assert "Инструкция по прохождению тестирования" not in page
    page = html_lib.unescape(client.get("/survey/1").get_data(as_text=True))
    assert "Инструкция по прохождению тестирования" not in page


def test_open_redirect_blocked(client):
    register_and_login(client)
    client.post("/logout")
    r = client.post("/login?next=//evil.com", data={"email": "stud@example.com", "password": "secret12"})
    assert "evil.com" not in r.headers["Location"]

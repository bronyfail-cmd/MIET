import sqlite3

import click
from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    study_group TEXT NOT NULL DEFAULT '',
    gender TEXT NOT NULL DEFAULT '' CHECK (gender IN ('', 'М', 'Ж')),
    age INTEGER CHECK (age IS NULL OR (age >= 14 AND age <= 100)),
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'student' CHECK (role IN ('student', 'teacher')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'finished')),
    position INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT,
    portrait TEXT
);

-- value NULL = вопрос пропущен
CREATE TABLE IF NOT EXISTS answers (
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    method_id TEXT NOT NULL,
    value INTEGER,
    PRIMARY KEY (attempt_id, question_id)
);

CREATE TABLE IF NOT EXISTS results (
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    method_id TEXT NOT NULL,
    title TEXT NOT NULL,
    score REAL,
    max_score REAL,
    percent REAL,
    level TEXT,
    status TEXT NOT NULL,
    PRIMARY KEY (attempt_id, method_id)
);

CREATE TABLE IF NOT EXISTS method_assignments (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    method_id TEXT NOT NULL,
    assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, method_id)
);

CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id);
CREATE INDEX IF NOT EXISTS idx_results_method ON results(method_id, level);
CREATE INDEX IF NOT EXISTS idx_assignments_user ON method_assignments(user_id);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _ensure_user_profile_columns(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
    if "gender" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN gender TEXT NOT NULL DEFAULT ''")
    if "age" not in columns:
        db.execute("ALTER TABLE users ADD COLUMN age INTEGER")


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    _ensure_user_profile_columns(db)
    db.commit()


@click.command("init-db")
def init_db_command():
    """Создать таблицы."""
    init_db()
    click.echo("База данных инициализирована.")


@click.command("create-teacher")
@click.argument("email")
@click.argument("full_name")
@click.password_option()
def create_teacher_command(email, full_name, password):
    """Создать учётную запись преподавателя (доступ к разделу фильтрации)."""
    init_db()
    db = get_db()
    email = email.strip().lower()
    full_name = full_name.strip()
    if "@" not in email or len(email) < 5:
        raise click.ClickException("Введите корректный e-mail.")
    if len(full_name) < 3:
        raise click.ClickException("Введите ФИО.")
    if len(password) < 6:
        raise click.ClickException("Пароль должен быть не короче 6 символов.")
    row = db.execute("SELECT id, role FROM users WHERE email = ?", (email,)).fetchone()
    if row is not None:
        if row["role"] != "teacher":
            raise click.ClickException(
                "Пользователь с таким e-mail уже существует и не является преподавателем.")
        db.execute(
            "UPDATE users SET full_name = ?, password_hash = ? WHERE id = ?",
            (full_name, generate_password_hash(password), row["id"]),
        )
        db.commit()
        click.echo("Данные преподавателя обновлены.")
        return
    db.execute(
        "INSERT INTO users (email, full_name, password_hash, role) VALUES (?, ?, ?, 'teacher')",
        (email, full_name, generate_password_hash(password)),
    )
    db.commit()
    click.echo("Преподаватель создан.")


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(create_teacher_command)

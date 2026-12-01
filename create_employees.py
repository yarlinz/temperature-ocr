"""Initialize a local database and create an employee with a generated password."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3

from werkzeug.security import generate_password_hash

DATABASE_DIR = Path(__file__).resolve().parent / "database"
POSITIONS = {
    "admin": "Администратор",
    "storekeeper": "Кладовщик",
    "technologist": "Технолог",
    "purchaser": "Закупщик",
}


def initialize_database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'Продукты'").fetchone():
            return
        statement = ""
        for line in (DATABASE_DIR / "init.sql").read_text(encoding="utf-8-sig").splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ""


def main():
    parser = argparse.ArgumentParser(description="Создать учётную запись в локальной базе.")
    parser.add_argument("--full-name", required=True, help="ФИО для входа в приложение")
    parser.add_argument("--role", choices=POSITIONS, default="admin")
    args = parser.parse_args()
    full_name = args.full_name.strip()
    if not full_name:
        parser.error("Введите ФИО.")

    path = Path(os.environ.get("TEMPERATURE_DB", DATABASE_DIR / "temperature.db"))
    initialize_database(path)
    from app import подключить_базу

    password = secrets.token_urlsafe(18)
    with closing(подключить_базу()) as db, db:
        result = db.execute(
            """INSERT INTO Сотрудники (фио, должность, роль, пароль_хеш)
               VALUES (?, ?, ?, ?) ON CONFLICT(фио) DO NOTHING""",
            (full_name, POSITIONS[args.role], args.role, generate_password_hash(password)),
        )
    if result.rowcount == 0:
        parser.exit(1, "Эта учётная запись уже существует. Её пароль сохранён.\n")
    print(f"ФИО: {full_name}\nПароль: {password}")


if __name__ == "__main__":
    main()

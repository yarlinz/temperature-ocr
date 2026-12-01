"""Serve a fresh demonstration database on a local tunnel origin."""

import os
from contextlib import closing
from pathlib import Path
import secrets
import sqlite3
from tempfile import mkdtemp

from waitress import serve
from werkzeug.security import generate_password_hash


BASE = Path(__file__).resolve().parent
DEMO_DIR = BASE / ".public-demo"
DEMO_USER = "Демо Преподаватель"
DEMO_PORT = 5083


def main():
    DEMO_DIR.mkdir(exist_ok=True)
    instance_dir = Path(mkdtemp(prefix="run-", dir=DEMO_DIR))
    db_path = instance_dir / "temperature.db"
    password = secrets.token_urlsafe(18)

    with closing(sqlite3.connect(db_path)) as db:
        db.executescript((BASE / "database" / "init.sql").read_text(encoding="utf-8-sig"))

    os.environ.update({
        "SECRET_KEY": secrets.token_urlsafe(48),
        "COOKIE_SECURE": "1",
        "TEMPERATURE_DB": str(db_path),
        "TEMPERATURE_UPLOADS": str(instance_dir / "uploads"),
    })
    from app import app

    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            """INSERT INTO Сотрудники (фио, должность, роль, пароль_хеш)
               VALUES (?, 'Кладовщик', 'storekeeper', ?)""",
            (DEMO_USER, generate_password_hash(password)),
        )

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    print(f"Login: {DEMO_USER}\nPassword: {password}", flush=True)
    serve(
        app,
        host="127.0.0.1",
        port=DEMO_PORT,
        threads=2,
        max_request_body_size=app.config["MAX_CONTENT_LENGTH"],
        expose_tracebacks=False,
    )


if __name__ == "__main__":
    main()


from flask import (
    Flask, render_template, request,
    redirect, url_for, session, abort, g, make_response
)
from werkzeug.security import check_password_hash
from functools import wraps
from hashlib import sha256
from pathlib import Path
from datetime import datetime, timedelta
import sqlite3
import os
import secrets
import time

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=16 * 1024 * 1024
)

BASE_DIR = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("TEMPERATURE_DB", BASE_DIR / "database" / "temperature.db"))
CALENDAR_ASSETS = {
    asset: sha256((BASE_DIR / "static" / asset).read_bytes()).hexdigest()[:16]
    for asset in ("js/calendar.js", "css/calendar.css")
}

# попытки входа
попытки_входа = {}


def подключить_базу():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def получить_сотрудника(id_сотрудника):
    connection = подключить_базу()

    try:
        return connection.execute(
            'SELECT * FROM "Сотрудники" WHERE id = ?',
            (id_сотрудника,)
        ).fetchone()
    finally:
        connection.close()


def получить_продукты(операция):
    connection = подключить_базу()

    try:
        return connection.execute(
            """
            SELECT "Продукты"."id", "Продукты"."название"
            FROM "Продукты"
            WHERE "Продукты"."операция" = ?
            ORDER BY "Продукты"."id"
            """,
            (операция,)
        ).fetchall()
    finally:
        connection.close()


@app.before_request
def проверить_сессию():
    g.сотрудник = None

    id_сотрудника = session.get("employee_id")

    if id_сотрудника is None:
        return

    сотрудник = получить_сотрудника(id_сотрудника)

    if (сотрудник is None or not сотрудник["активен"]
            or session.get("session_version") != сотрудник["версия_сессии"]):
        session.clear()
        return

    g.сотрудник = сотрудник
    if сотрудник["сменить_пароль"] and request.endpoint not in {
        "сменить_пароль", "logout", "static"
    }:
        return redirect(url_for("сменить_пароль"))


@app.before_request
def проверить_csrf():
    if request.method == "POST":
        токен = request.form.get("csrf_token", "")
        if not токен or not secrets.compare_digest(токен, session.get("csrf_token", "")):
            abort(403)


def требуется_вход(функция):
    @wraps(функция)
    def проверка(*args, **kwargs):
        if g.сотрудник is None:
            return redirect(url_for("login"))

        return функция(*args, **kwargs)

    return проверка


def разрешены_роли(*роли):
    def декоратор(функция):
        @wraps(функция)
        @требуется_вход
        def проверка(*args, **kwargs):
            if g.сотрудник["роль"] not in роли:
                abort(403)

            return функция(*args, **kwargs)

        return проверка

    return декоратор


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.сотрудник is not None:
        return redirect(url_for("главная"))

    error = None

    if request.method == "POST":
        фио = request.form.get("full_name", "").strip()
        пароль = request.form.get("password", "")

        адрес = request.remote_addr or "local"
        сейчас = time.monotonic()

        история = [
            t for t in попытки_входа.get(адрес, [])
            if сейчас - t < 300
        ]

        if len(история) >= 5:
            error = "Слишком много попыток. Попробуйте через 5 минут."

        else:
            connection = подключить_базу()

            try:
                сотрудник = connection.execute(
                    'SELECT * FROM "Сотрудники" WHERE фио = ?',
                    (фио,)
                ).fetchone()
            finally:
                connection.close()

            if (
                сотрудник is not None
                and сотрудник["активен"]
                and check_password_hash(
                    сотрудник["пароль_хеш"],
                    пароль
                )
            ):
                попытки_входа.pop(адрес, None)

                session.clear()
                session["employee_id"] = сотрудник["id"]

                # сессия браузера, без постоянного cookie
                session["session_version"] = сотрудник["версия_сессии"]
                session.permanent = True

                return redirect(url_for("главная"))

            история.append(сейчас)
            попытки_входа[адрес] = история
            error = "Неверное ФИО или пароль"

    return render_template("login.html", error=error)


@app.route("/welcome")
@требуется_вход
def welcome():
    return redirect(url_for("главная"))


@app.route("/")
@требуется_вход
def главная():
    if g.сотрудник["роль"] in MEASUREMENT_ROLES:
        return камера_склада(подключить_базу)
    return render_template(
        "index.html",
        сотрудник=g.сотрудник
    )


@app.route("/приемка")
@разрешены_роли("storekeeper", "admin")
def приемка():
    продукты = получить_продукты("Приемка")

    return render_template(
        "products.html",
        название="ПРИЕМКА СЫРЬЯ",
        продукты=продукты,
        сотрудник=g.сотрудник
    )


@app.route("/отгрузка")
@разрешены_роли("storekeeper", "admin")
def отгрузка():
    продукты = получить_продукты("Отгрузка")

    return render_template(
        "products.html",
        название="ОТГРУЗКА ТОВАРА",
        продукты=продукты,
        сотрудник=g.сотрудник
    )


@app.route("/calendar")
@разрешены_роли(
    "storekeeper",
    "technologist",
    "admin"
)
def календарь():
    response = make_response(render_template(
        "calendar.html",
        today=datetime.now(LOCAL_ZONE).date().isoformat(),
        сотрудник=g.сотрудник,
        asset_versions=CALENDAR_ASSETS,
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/logout", methods=["POST"])
@требуется_вход
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.context_processor
def общие_данные():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)

    return {
        "current_user": g.сотрудник,
        "csrf_token": session["csrf_token"]
    }


from measurements import LOCAL_ZONE, MEASUREMENT_ROLES, камера_склада, register_measurements, migrate
from administration import register_admin

migrate(подключить_базу)
register_measurements(app, подключить_базу, разрешены_роли)
register_admin(app, подключить_базу, разрешены_роли, требуется_вход)

if __name__ == "__main__":
    app.run()

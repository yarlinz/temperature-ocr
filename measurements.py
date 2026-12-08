from contextlib import closing
from base64 import b64encode
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import math
import os
import re
import secrets
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, g, jsonify, make_response, redirect, render_template, request, send_from_directory, url_for
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from recognition import analyze

HISTORY_ROLES = ("storekeeper", "technologist", "admin")
MEASUREMENT_ROLES = ("storekeeper", "admin")
OPERATIONS = {"Приемка": "приемка", "Отгрузка": "отгрузка"}
LOCAL_ZONE = ZoneInfo(os.environ.get("TEMPERATURE_TIMEZONE", "Europe/Moscow"))
UPLOADS = Path(os.environ.get("TEMPERATURE_UPLOADS", Path(__file__).parent / "uploads"))
MAX_PIXELS = 32_000_000
register_heif_opener()

RETAKE_HINTS = {
    "glare": "На дисплее возможен блик. Измените угол съёмки так, чтобы все цифры были видны.",
    "blur": "Показание выглядит размытым. Наведите фокус на дисплей и удерживайте телефон неподвижно.",
    "contrast": "Показание слабо различимо. Поднесите телефон ближе и осветите дисплей равномерно.",
    "ambiguous": "Распознавание дало разные показания. Сверьте число с фотографией или переснимите дисплей.",
}


def migrate(connect):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS Сотрудники (
                id INTEGER PRIMARY KEY, фио TEXT UNIQUE NOT NULL, должность TEXT NOT NULL,
                роль TEXT NOT NULL CHECK (роль IN ('storekeeper','technologist','purchaser','admin')),
                пароль_хеш TEXT NOT NULL, активен INTEGER NOT NULL DEFAULT 1,
                сменить_пароль INTEGER NOT NULL DEFAULT 0
            )
        """)
        migrations = {
            "Сотрудники": {"версия_сессии": "INTEGER NOT NULL DEFAULT 0"},
            "Измерения": {
                "id_сотрудника": "INTEGER REFERENCES Сотрудники(id)",
                "роль_сотрудника": "TEXT", "имя_продукта": "TEXT",
                "фотография": "TEXT", "ключ_запроса": "TEXT",
                "источник_температуры": "TEXT",
            },
        }
        for table, additions in migrations.items():
            existing = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
            for name, definition in additions.items():
                if name not in existing:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS измерения_ключ
            ON Измерения(id_сотрудника, ключ_запроса)
        """)
        db.execute("CREATE INDEX IF NOT EXISTS измерения_дата ON Измерения(дата_и_время)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS Журнал_действий (
                id INTEGER PRIMARY KEY, id_администратора INTEGER NOT NULL REFERENCES Сотрудники(id),
                действие TEXT NOT NULL, объект TEXT NOT NULL, id_объекта INTEGER NOT NULL,
                описание TEXT NOT NULL, дата_и_время TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def format_number(value):
    return f"{value:g}".replace(".", ",").replace("-", "−")


def format_range(lower, upper):
    if lower is None:
        return f"не выше {format_number(upper)} °C" if upper is not None else "не задана"
    if upper is None:
        return f"не ниже {format_number(lower)} °C"
    return f"от {format_number(lower)} до {format_number(upper)} °C"


def compare(value, lower, upper):
    value = Decimal(str(value))
    if lower is not None and value < Decimal(str(lower)):
        delta = Decimal(str(lower)) - value
        return "ниже", f"Ниже нормы на {format_number(float(delta))} °C."
    if upper is not None and value > Decimal(str(upper)):
        delta = value - Decimal(str(upper))
        return "выше", f"Выше нормы на {format_number(float(delta))} °C."
    return "норма", None


def load_photo(upload):
    if not upload:
        raise ValueError("Сделайте снимок или загрузите фото.")
    try:
        with Image.open(upload.stream, formats=("JPEG", "PNG", "WEBP", "HEIF")) as original:
            if original.width * original.height > MAX_PIXELS:
                raise ValueError("Фото слишком большое. Загрузите изображение до 32 мегапикселей.")
            photo = ImageOps.exif_transpose(original).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("Загрузите читаемое фото в формате JPEG, PNG, WebP или HEIC.") from error
    photo.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    return photo


def record_time(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).astimezone(LOCAL_ZONE)


def camera_region(form_value):
    try:
        left, top, right, bottom = map(float, form_value.split(","))
        if 0 <= left < right <= 1 and 0 <= top < bottom <= 1:
            return left, top, right, bottom
    except ValueError:
        pass
    return None


def jpeg_preview(image, max_size):
    thumbnail = image.copy()
    thumbnail.thumbnail((max_size, max_size))
    buffer = BytesIO()
    thumbnail.save(buffer, "JPEG", quality=85)
    return b64encode(buffer.getbuffer()).decode("ascii")


CAMERA_SCRIPT = Path(__file__).parent / "static" / "js" / "camera.js"
CAMERA_VERSION = sha256(CAMERA_SCRIPT.read_bytes()).hexdigest()[:16]
CAMERA_STYLE = Path(__file__).parent / "static" / "css" / "warehouse.css"
CAMERA_STYLE_VERSION = sha256(CAMERA_STYLE.read_bytes()).hexdigest()[:16]


def камера_склада(connect, selected_id=None):
    with closing(connect()) as db:
        rows = db.execute("""
            SELECT p.id, p.название, p.операция,
                   n.минимальная_температура AS lower, n.максимальная_температура AS upper
            FROM Продукты p
            LEFT JOIN Нормативы_температуры n ON n.id = (
                SELECT MAX(id) FROM Нормативы_температуры WHERE id_продукта = p.id
            )
            WHERE p.операция IN (?, ?)
            ORDER BY p.id
        """, tuple(OPERATIONS)).fetchall()
    groups = {operation: [] for operation in OPERATIONS}
    for row in rows:
        groups[row["операция"]].append({
            "id": row["id"], "name": row["название"],
            "norm": format_range(row["lower"], row["upper"]),
        })
    response = make_response(render_template(
        "camera.html", groups=groups, selected_id=selected_id,
        request_key=secrets.token_hex(16), camera_script_version=CAMERA_VERSION,
        camera_style_version=CAMERA_STYLE_VERSION,
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def register_measurements(app, connect, roles):

    @app.route("/camera/<int:product_id>", methods=["GET", "POST"])
    @roles(*MEASUREMENT_ROLES)
    def камера(product_id):
        with closing(connect()) as db:
            product = db.execute("""
                SELECT p.*, n.минимальная_температура AS lower, n.максимальная_температура AS upper
                FROM Продукты p LEFT JOIN Нормативы_температуры n ON n.id_продукта = p.id
                WHERE p.id = ? ORDER BY n.id DESC LIMIT 1
            """, (product_id,)).fetchone()
        if product is None or product["операция"] not in OPERATIONS:
            abort(404)
        if request.method == "GET":
            return камера_склада(connect, product_id)

        key = request.form.get("request_key", "")
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            return jsonify(error="Откройте экран съёмки заново."), 400
        employee = g.сотрудник

        def previous(db):
            return db.execute("""
                SELECT id, id_продукта FROM Измерения WHERE id_сотрудника=? AND ключ_запроса=?
            """, (employee["id"], key)).fetchone()

        def existing_response(row):
            if row["id_продукта"] != product_id:
                return jsonify(error="Этот запрос уже использован для другого продукта."), 409
            return jsonify(url=url_for("результат", measurement_id=row["id"]))

        with closing(connect()) as db:
            existing = previous(db)
        if existing:
            return existing_response(existing)

        try:
            photo = load_photo(request.files.get("photo"))
            manual = request.form.get("manual", "").strip()
            if manual:
                if not re.fullmatch(r"[+−-]?[0-9]{1,3}(?:[.,][0-9]{1,2})?", manual):
                    raise ValueError("Введите температуру, например −18,5.")
                value = float(manual.replace("−", "-").replace(",", "."))
                if not math.isfinite(value) or not -100 <= value <= 300:
                    raise ValueError("Введите показание от −100 до 300 °C.")
                confidence = None
                source = "manual"
            else:
                result = analyze(photo, camera_region(request.form.get("region", "")))
                if result.reading is None:
                    preview = jpeg_preview(photo, 900) if request.form.get("needs_preview") == "1" else None
                    display_preview = None
                    if result.display is not None:
                        display = Image.fromarray(result.display if result.display.ndim == 2 else result.display[:, :, ::-1])
                        display_preview = jpeg_preview(display, 640)
                    return jsonify(
                        error=RETAKE_HINTS.get(
                            result.issue,
                            "Не удалось уверенно определить температуру. Переснимите дисплей или введите показание с фотографии.",
                        ),
                        manual=True, preview=preview, display_preview=display_preview,
                    ), 422
                value, confidence = result.reading
                source = "ocr"
        except ValueError as error:
            return jsonify(error=str(error)), 400

        filename = f"{uuid4().hex}.jpg"
        path = UPLOADS / filename
        saved = False
        committed = False
        try:
            with closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                current_employee = db.execute("""
                    SELECT роль, активен, сменить_пароль, версия_сессии FROM Сотрудники WHERE id=?
                """, (employee["id"],)).fetchone()
                if (not current_employee or not current_employee["активен"]
                        or current_employee["роль"] not in MEASUREMENT_ROLES
                        or current_employee["сменить_пароль"]
                        or current_employee["версия_сессии"] != employee["версия_сессии"]):
                    return jsonify(error="Доступ к сохранению измерений изменился. Войдите заново."), 403
                existing = previous(db)
                if existing:
                    return existing_response(existing)
                current = db.execute("""
                    SELECT p.название, p.операция, n.минимальная_температура AS lower,
                           n.максимальная_температура AS upper
                    FROM Продукты p LEFT JOIN Нормативы_температуры n ON n.id_продукта=p.id
                    WHERE p.id=? ORDER BY n.id DESC LIMIT 1
                """, (product_id,)).fetchone()
                if current is None or (current["lower"] is None and current["upper"] is None):
                    return jsonify(error="Для этого продукта пока не задан норматив."), 409
                lower, upper = current["lower"], current["upper"]
                status, adjustment = compare(value, lower, upper)
                UPLOADS.mkdir(parents=True, exist_ok=True)
                encoded = BytesIO()
                photo.save(encoded, "JPEG", quality=90)
                with path.open("xb") as file:
                    saved = True
                    file.write(encoded.getbuffer())
                result = db.execute("""
                    INSERT INTO Измерения (
                        id_продукта, операция, распознанная_температура, минимальная_температура,
                        максимальная_температура, результат, корректировка, уверенность_OCR,
                        id_сотрудника, роль_сотрудника, имя_продукта, фотография, ключ_запроса,
                        источник_температуры
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (product_id, current["операция"], value, lower, upper, status, adjustment,
                      confidence, employee["id"], current_employee["роль"], current["название"], filename, key, source))
                measurement_id = result.lastrowid
            committed = True
        finally:
            if saved and not committed:
                path.unlink(missing_ok=True)
        return jsonify(url=url_for("результат", measurement_id=measurement_id)), 201

    @app.get("/measurement/<int:measurement_id>")
    @roles(*HISTORY_ROLES)
    def результат(measurement_id):
        with closing(connect()) as db:
            row = db.execute("""
                SELECT m.*, COALESCE(m.имя_продукта, p.название) AS product, e.фио AS employee
                FROM Измерения m JOIN Продукты p ON p.id=m.id_продукта
                LEFT JOIN Сотрудники e ON e.id=m.id_сотрудника WHERE m.id=?
            """, (measurement_id,)).fetchone()
        if row is None:
            abort(404)
        return render_template("result.html", record=row,
                               temperature=format_number(row["распознанная_температура"]),
                               norm=format_range(row["минимальная_температура"], row["максимальная_температура"]),
                               when=record_time(row["дата_и_время"]).strftime("%d.%m.%Y %H:%M"),
                               ok=row["результат"] == "норма",
                               can_repeat=g.сотрудник["роль"] in MEASUREMENT_ROLES)

    @app.get("/measurement/<int:measurement_id>/photo")
    @roles(*HISTORY_ROLES)
    def фото_измерения(measurement_id):
        with closing(connect()) as db:
            row = db.execute("SELECT фотография FROM Измерения WHERE id=?", (measurement_id,)).fetchone()
        if not row or not row["фотография"]:
            abort(404)
        response = send_from_directory(UPLOADS, row["фотография"], mimetype="image/jpeg")
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/calendar")
    @roles(*HISTORY_ROLES)
    def данные_календаря():
        try:
            month = date.fromisoformat(request.args.get("month", "") + "-01")
            if not 2000 <= month.year <= 2099:
                raise ValueError
            end = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
        except ValueError:
            return jsonify(error="Укажите месяц в формате ГГГГ-ММ."), 400
        limits = [
            datetime(day.year, day.month, day.day, tzinfo=LOCAL_ZONE)
            .astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            for day in (month, end)
        ]
        with closing(connect()) as db:
            rows = db.execute("""
                SELECT m.*, COALESCE(m.имя_продукта, p.название) AS product
                FROM Измерения m JOIN Продукты p ON p.id=m.id_продукта
                WHERE m.дата_и_время >= ? AND m.дата_и_время < ?
                ORDER BY m.дата_и_время, m.id
            """, limits).fetchall()
        records = []
        for row in rows:
            timestamp = record_time(row["дата_и_время"])
            records.append({
                "date": timestamp.date().isoformat(),
                "time": timestamp.strftime("%H:%M"),
                "type": "receiving" if row["операция"] == "Приемка" else "shipping",
                "product": row["product"],
                "temperature": f'{format_number(row["распознанная_температура"])} °C',
                "ok": row["результат"] == "норма",
                "url": url_for("результат", measurement_id=row["id"]),
                "photo_url": url_for("фото_измерения", measurement_id=row["id"]) if row["фотография"] else None,
            })
        return jsonify(records)

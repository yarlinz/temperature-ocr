from contextlib import closing
import math
import sqlite3

from flask import abort, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

ROLE_NAMES = {"storekeeper": "Кладовщик", "technologist": "Технолог",
              "purchaser": "Закупщик", "admin": "Администратор"}


def audit(db, action, kind, object_id, description):
    db.execute("""
        INSERT INTO Журнал_действий
        (id_администратора, действие, объект, id_объекта, описание)
        VALUES (?, ?, ?, ?, ?)
    """, (g.сотрудник["id"], action, kind, object_id, description))


def password_hash(password):
    if not 10 <= len(password) <= 128:
        raise ValueError("Пароль должен содержать от 10 до 128 символов.")
    return generate_password_hash(password)


def number(field):
    value = request.form.get(field, "").strip().replace(",", ".").replace("−", "-")
    if not value:
        return None
    try:
        converted = float(value)
    except ValueError as error:
        raise ValueError("Введите числовые границы температуры.") from error
    if not math.isfinite(converted) or not -100 <= converted <= 300:
        raise ValueError("Допустимые границы от −100 до 300 °C.")
    return converted


def register_admin(app, connect, roles, login_required):
    @app.get("/admin")
    @roles("admin")
    def admin():
        return render_template("admin.html", section="home", title="Панель администратора")

    @app.get("/admin/employees")
    @roles("admin")
    def сотрудники():
        with closing(connect()) as db:
            rows = db.execute("SELECT id, фио, должность, роль, активен FROM Сотрудники ORDER BY фио").fetchall()
        return render_template("admin.html", section="employees", title="Сотрудники",
                               rows=rows, role_names=ROLE_NAMES)

    @app.route("/admin/employees/add", methods=["GET", "POST"])
    @app.route("/admin/employees/<int:employee_id>/edit", methods=["GET", "POST"])
    @roles("admin")
    def редактировать_сотрудника(employee_id=None, reset=False):
        error = None
        employee = None
        with closing(connect()) as db:
            if employee_id is not None:
                employee = db.execute("""
                    SELECT id, фио, должность, роль, активен FROM Сотрудники WHERE id=?
                """, (employee_id,)).fetchone()
                if employee is None:
                    abort(404)
            if request.method == "POST":
                try:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        if employee is not None:
                            employee = db.execute("""
                                SELECT id, фио, должность, роль, активен FROM Сотрудники WHERE id=?
                            """, (employee_id,)).fetchone()
                        if reset:
                            db.execute("""
                                UPDATE Сотрудники SET пароль_хеш=?, сменить_пароль=1,
                                версия_сессии=версия_сессии+1 WHERE id=?
                            """, (password_hash(request.form.get("password", "")), employee_id))
                            audit(db, "Сброс пароля", "Сотрудник", employee_id, employee["фио"])
                        else:
                            name = request.form.get("full_name", "").strip()
                            position = request.form.get("position", "").strip()
                            role = request.form.get("role", "")
                            active = int(request.form.get("active") == "1")
                            if not name or len(name) > 160 or not position or len(position) > 100 or role not in ROLE_NAMES:
                                raise ValueError("Укажите ФИО, должность и роль.")
                            if employee is None:
                                created = db.execute("""
                                    INSERT INTO Сотрудники (фио, должность, роль, пароль_хеш, сменить_пароль)
                                    VALUES (?, ?, ?, ?, 1)
                                """, (name, position, role, password_hash(request.form.get("password", ""))))
                                audit(db, "Добавление", "Сотрудник", created.lastrowid, name)
                            else:
                                if employee["роль"] == "admin" and employee["активен"] and (role != "admin" or not active):
                                    other = db.execute("""
                                        SELECT 1 FROM Сотрудники WHERE роль='admin' AND активен=1 AND id<>?
                                    """, (employee_id,)).fetchone()
                                    if not other:
                                        raise ValueError("Последний активный администратор должен сохранить доступ.")
                                db.execute("""
                                    UPDATE Сотрудники SET фио=?, должность=?, роль=?, активен=?,
                                    версия_сессии=версия_сессии+? WHERE id=?
                                """, (name, position, role, active,
                                      int(active != employee["активен"]), employee_id))
                                description = (
                                    f'{employee["фио"]} → {name}. Должность: {employee["должность"]} → {position}. '
                                    f'Роль: {ROLE_NAMES[employee["роль"]]} → {ROLE_NAMES[role]}. '
                                    f'Активен: {"да" if employee["активен"] else "нет"} → {"да" if active else "нет"}.'
                                )
                                audit(db, "Редактирование", "Сотрудник", employee_id, description)
                    return redirect(url_for("сотрудники"))
                except ValueError as problem:
                    error = str(problem)
                except sqlite3.IntegrityError:
                    error = "Сотрудник с таким ФИО уже существует."
        return render_template("admin.html", section="employee", title="Учётная запись",
                               employee=employee, role_names=ROLE_NAMES, error=error), 400 if error else 200

    @app.post("/admin/employees/<int:employee_id>/reset-password")
    def сбросить_пароль(employee_id):
        return редактировать_сотрудника(employee_id, reset=True)

    @app.route("/change-password", methods=["GET", "POST"])
    @login_required
    def сменить_пароль():
        employee = g.сотрудник
        if not employee["сменить_пароль"]:
            return redirect(url_for("главная"))
        error = None
        if request.method == "POST":
            try:
                password = request.form.get("password", "")
                if password != request.form.get("confirm"):
                    raise ValueError("Введённые пароли различаются.")
                if check_password_hash(employee["пароль_хеш"], password):
                    raise ValueError("Укажите новый пароль.")
                hashed = password_hash(password)
                with closing(connect()) as db, db:
                    updated = db.execute("""
                        UPDATE Сотрудники SET пароль_хеш=?, сменить_пароль=0,
                        версия_сессии=версия_сессии+1 WHERE id=? AND версия_сессии=? AND активен=1
                    """, (hashed, employee["id"], employee["версия_сессии"]))
                session.clear()
                if updated.rowcount:
                    session["employee_id"] = employee["id"]
                    session["session_version"] = employee["версия_сессии"] + 1
                    session.permanent = True
                    return redirect(url_for("главная"))
                return redirect(url_for("login"))
            except ValueError as problem:
                error = str(problem)
        return render_template("admin.html", section="password", title="Смена временного пароля", error=error)

    @app.route("/admin/standards", methods=["GET", "POST"])
    @roles("admin")
    def нормативы():
        error = None
        with closing(connect()) as db:
            if request.method == "POST":
                try:
                    name = request.form.get("product", "").strip()
                    operation = request.form.get("operation", "")
                    lower, upper = number("lower"), number("upper")
                    product_id = request.form.get("product_id", type=int)
                    if not name or len(name) > 160 or operation not in {"Приемка", "Отгрузка"}:
                        raise ValueError("Укажите продукт и операцию.")
                    if lower is None and upper is None:
                        raise ValueError("Укажите хотя бы одну границу.")
                    if lower is not None and upper is not None and lower > upper:
                        raise ValueError("Нижняя граница должна быть меньше верхней или равна ей.")
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        if product_id is not None:
                            previous = db.execute("""
                                SELECT p.название, p.операция, n.минимальная_температура, n.максимальная_температура
                                FROM Продукты p LEFT JOIN Нормативы_температуры n ON n.id_продукта=p.id
                                WHERE p.id=? ORDER BY n.id DESC LIMIT 1
                            """, (product_id,)).fetchone()
                            if previous is None:
                                abort(404)
                            db.execute("UPDATE Продукты SET название=?, операция=? WHERE id=?",
                                       (name, operation, product_id))
                            changed = db.execute("""
                                UPDATE Нормативы_температуры SET минимальная_температура=?,
                                максимальная_температура=? WHERE id_продукта=?
                            """, (lower, upper, product_id)).rowcount
                            old = f'{previous["название"]}, {previous["операция"]}, {previous[2]} … {previous[3]} → '
                        else:
                            product_id = db.execute("INSERT INTO Продукты (название, операция) VALUES (?, ?)",
                                                    (name, operation)).lastrowid
                            changed = 0
                            old = ""
                        if not changed:
                            db.execute("""
                                INSERT INTO Нормативы_температуры (id_продукта, минимальная_температура,
                                максимальная_температура) VALUES (?, ?, ?)
                            """, (product_id, lower, upper))
                        audit(db, "Изменение норматива", "Продукт", product_id,
                              f"{old}{name}, {operation}, {lower} … {upper}")
                    return redirect(url_for("нормативы"))
                except ValueError as problem:
                    error = str(problem)
            rows = db.execute("""
                SELECT p.*, n.минимальная_температура AS lower, n.максимальная_температура AS upper
                FROM Продукты p LEFT JOIN Нормативы_температуры n ON n.id=(
                    SELECT id FROM Нормативы_температуры WHERE id_продукта=p.id ORDER BY id DESC LIMIT 1
                ) ORDER BY p.операция, p.название
            """).fetchall()
        return render_template("admin.html", section="standards", title="Нормативы",
                               rows=rows, error=error), 400 if error else 200

    @app.get("/admin/audit")
    @roles("admin")
    def журнал():
        with closing(connect()) as db:
            rows = db.execute("""
                SELECT j.*, e.фио FROM Журнал_действий j JOIN Сотрудники e ON e.id=j.id_администратора
                ORDER BY j.id DESC
            """).fetchall()
        return render_template("admin.html", section="audit", title="Журнал действий", rows=rows)

import importlib
from contextlib import closing
from io import BytesIO
from pathlib import Path
import os
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw
from werkzeug.security import generate_password_hash
from recognition import Recognition


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PHOTO = ROOT / "data" / "evaluation" / "photo-06.jpg"


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.database = root / "test.db"
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript((ROOT / "database" / "init.sql").read_text(encoding="utf-8-sig"))
        env = patch.dict(os.environ, {
            "TEMPERATURE_DB": str(self.database), "TEMPERATURE_UPLOADS": str(root / "photos"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.measurements = importlib.reload(importlib.import_module("measurements"))
        self.app = importlib.reload(importlib.import_module("app")).app
        self.app.testing = True
        self.roles = ["storekeeper", "technologist", "purchaser", "admin"]
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM Измерения")
            for role in self.roles:
                db.execute("""
                    INSERT INTO Сотрудники (фио, должность, роль, пароль_хеш)
                    VALUES (?, ?, ?, ?)
                """, (role, role, role, generate_password_hash("test-only-password")))

    def sign_in(self, role, password="test-only-password"):
        client = self.app.test_client()
        self.assertEqual(client.get("/").status_code, 302)
        self.assertEqual(client.get("/login").status_code, 200)
        response = self.post(client, "/login", {"full_name": role, "password": password})
        self.assertEqual(response.location, "/")
        self.assertEqual(client.get("/", follow_redirects=True).status_code, 200)
        return client

    def post(self, client, url, fields):
        with client.session_transaction() as session:
            token = session["csrf_token"]
        return client.post(url, data={**fields, "csrf_token": token})

    def test_measurement_permissions_and_norm_snapshot(self):
        store, tech, purchase, admin = map(self.sign_in, self.roles)
        for route in ["/", "/приемка", "/отгрузка", "/calendar"]:
            self.assertEqual(store.get(route).status_code, 200)
        store_home = store.get("/").get_data(as_text=True)
        self.assertIn('id="cameraVideo"', store_home)
        self.assertIn('id="scanNavigation"', store_home)
        self.assertIn('id="productPicker"', store_home)
        self.assertNotIn('aria-pressed="true"', store_home)
        self.assertNotIn('href="/admin"', store_home)
        self.assertIn('href="/admin"', admin.get("/").get_data(as_text=True))
        self.assertNotIn('id="cameraVideo"', tech.get("/").get_data(as_text=True))
        calendar = tech.get("/calendar")
        self.assertIn("no-store", calendar.headers["Cache-Control"])
        self.assertIn('id="monthSummary"', calendar.get_data(as_text=True))
        self.assertRegex(calendar.get_data(as_text=True), r'<summary\b[^>]*>Сводка за месяц</summary>')
        self.assertRegex(calendar.get_data(as_text=True), r"/static/js/calendar\.js\?v=[0-9a-f]{16}")
        self.assertEqual(purchase.get("/").status_code, 200)
        self.assertEqual(purchase.get("/calendar").status_code, 403)
        self.assertEqual(tech.get("/camera/9").status_code, 403)
        self.assertEqual(store.get("/admin").status_code, 403)
        for route in ["/admin", "/admin/employees", "/admin/employees/add", "/admin/standards", "/admin/audit"]:
            self.assertEqual(admin.get(route).status_code, 200)
        camera_page = store.get("/camera/9")
        self.assertIn("no-store", camera_page.headers["Cache-Control"])
        page = camera_page.get_data(as_text=True)
        self.assertRegex(page, r'data-action="/camera/9"\s+data-norm="[^"]+"\s+aria-pressed="true"')
        self.assertRegex(page, r"/static/js/camera\.js\?v=[0-9a-f]{16}")
        key = re.search('name="request_key" value="([^"]+)', page)[1]

        def measure(manual=None, photo=None):
            if photo is None:
                photo = BytesIO()
                Image.new("RGB", (240, 240), "black").save(photo, "JPEG")
                photo.seek(0)
            fields = {"request_key": key, "photo": (photo, "temp.jpg")}
            if manual is not None:
                fields["manual"] = manual
            return self.post(store, "/camera/9", fields)

        self.assertEqual(measure(photo=BytesIO(b"invalid")).status_code, 400)
        review = Recognition(issue="glare", display=np.full((100, 160), 120, dtype=np.uint8))
        with patch.object(self.measurements, "analyze", return_value=review):
            declined = measure()
        self.assertEqual(declined.status_code, 422)
        self.assertTrue(declined.json["manual"])
        self.assertIn("блик", declined.json["error"])
        self.assertIsNotNone(declined.json["display_preview"])
        response = measure("-18,0")
        self.assertEqual(response.status_code, 201)
        url = response.json["url"]
        self.assertEqual(measure("-10").json["url"], url)
        result_page = tech.get(url)
        self.assertEqual(result_page.status_code, 200)
        self.assertIn('id="measurementPhotoViewer"', result_page.get_data(as_text=True))
        with tech.get(url + "/photo") as photo_response:
            self.assertEqual(photo_response.status_code, 200)
            self.assertEqual(photo_response.mimetype, "image/jpeg")
        self.assertEqual(purchase.get(url + "/photo").status_code, 403)

        month = self.measurements.datetime.now(self.measurements.LOCAL_ZONE).strftime("%Y-%m")
        history = "/api/calendar?month=" + month
        self.assertEqual(purchase.get(history).status_code, 403)
        initial = tech.get(history).json
        self.assertEqual(len(initial), 1)
        self.assertTrue(initial[0]["ok"])
        self.assertEqual(initial[0]["url"], url)
        self.assertEqual(initial[0]["photo_url"], url + "/photo")
        self.assertEqual(self.post(admin, "/admin/standards", {
            "product_id": "9", "product": "Другое название", "operation": "Отгрузка", "upper": "-20",
        }).status_code, 302)
        self.assertEqual(tech.get(history).json, initial)

        next_page = store.get("/camera/9").get_data(as_text=True)
        key = re.search('name="request_key" value="([^"]+)', next_page)[1]
        with patch.object(self.measurements, "analyze", return_value=Recognition((-19.5, 0.9))):
            response = measure()
        self.assertEqual(response.status_code, 201)
        self.assertIn("Выше нормы на 0,5 °C", store.get(response.json["url"]).get_data(as_text=True))

    def test_password_reset_revokes_existing_session(self):
        admin, employee = self.sign_in("admin"), self.sign_in("storekeeper")
        with closing(sqlite3.connect(self.database)) as db:
            employee_id = db.execute("SELECT id FROM Сотрудники WHERE фио='storekeeper'").fetchone()[0]
        edit_url = f"/admin/employees/{employee_id}/edit"
        reset_url = f"/admin/employees/{employee_id}/reset-password"
        self.assertIn(reset_url, admin.get(edit_url).get_data(as_text=True))
        self.assertEqual(self.post(admin, reset_url, {"password": "temporary-password"}).status_code, 302)
        self.assertEqual(employee.get("/").location, "/login")
        employee = self.sign_in("storekeeper", "temporary-password")
        self.assertEqual(employee.get("/").location, "/change-password")
        self.assertEqual(employee.get("/change-password").status_code, 200)
        response = self.post(employee, "/change-password", {
            "password": "permanent-password", "confirm": "permanent-password",
        })
        self.assertEqual(response.location, "/")
        self.assertEqual(employee.get("/").status_code, 200)
        logout = self.post(employee, "/logout", {})
        self.assertEqual(logout.location, "/login")
        self.assertEqual(employee.get("/").location, "/login")

    @unittest.skipUnless(SAMPLE_PHOTO.is_file(), "Требуется локальный снимок photo-06.jpg")
    def test_reads_synthetic_minus_and_checks_frozen_product(self):
        employee = self.sign_in("storekeeper")
        page = employee.get("/camera/9").get_data(as_text=True)
        key = re.search('name="request_key" value="([^"]+)', page)[1]
        with Image.open(SAMPLE_PHOTO) as original:
            photo = original.convert("RGB")
        # Add a synthetic leading minus to a real photograph of the Testo 830‑T1.
        ImageDraw.Draw(photo).polygon(
            [(353, 769), (365, 767), (373, 770), (367, 774), (355, 774), (350, 772)],
            fill=(32, 42, 27),
        )
        upload = BytesIO()
        photo.save(upload, "PNG")
        upload.seek(0)
        result = self.post(employee, "/camera/9", {"request_key": key, "photo": (upload, "synthetic-minus.png")})
        self.assertEqual(result.status_code, 201)
        page = employee.get(result.json["url"]).get_data(as_text=True)
        self.assertIn("−14,6 °C", page)
        self.assertIn("Выше нормы на 3,4 °C", page)
        compare = self.measurements.compare
        self.assertEqual(compare(-18.1, None, -18), ("норма", None))
        self.assertEqual(compare(-18, None, -18), ("норма", None))
        self.assertEqual(compare(-17.9, None, -18), ("выше", "Выше нормы на 0,1 °C."))


if __name__ == "__main__":
    unittest.main()

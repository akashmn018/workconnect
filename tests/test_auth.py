import io
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PIL import Image

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect
from werkzeug.security import check_password_hash, generate_password_hash


class FakeCursor:
    def __init__(self, connection, dictionary=False):
        self.connection = connection
        self.dictionary = dictionary
        self.lastrowid = 41
        self.result = connection.result
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        if "SELECT user_id, account_type, password_hash" in statement:
            self.result = self.connection.result
        elif "SELECT COUNT(*) AS rating_count" in statement:
            self.result = {"rating_count": 0, "average_rating": None}
        elif "SELECT COUNT(*) AS completed_jobs_count" in statement:
            self.result = {
                "completed_jobs_count": self.connection.completed_jobs_count
            }

    def fetchone(self):
        return self.result

    def fetchall(self):
        statement = self.statements[-1][0] if self.statements else ""
        if "FROM arrival_notifications AS n" in statement:
            return self.connection.notification_rows
        if "a.work_status = 'completion_pending_verification'" in statement:
            return self.connection.pending_verifications
        if "a.work_status = 'completed'" in statement:
            return self.connection.completed_history
        if "FROM job_reviews AS r" in statement:
            return self.connection.profile_reviews
        if "SELECT j.job_id, j.title, j.location, a.work_status" in statement:
            return self.connection.work_history
        return self.connection.rows

    def close(self):
        pass


class FakeConnection:
    def __init__(
        self,
        result=None,
        rows=None,
        notification_rows=None,
        pending_verifications=None,
        completed_history=None,
        profile_reviews=None,
        work_history=None,
        completed_jobs_count=0,
    ):
        self.result = result
        self.rows = rows or []
        self.notification_rows = notification_rows or []
        self.pending_verifications = pending_verifications or []
        self.completed_history = completed_history or []
        self.profile_reviews = profile_reviews or []
        self.work_history = work_history or []
        self.completed_jobs_count = completed_jobs_count
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        cursor = FakeCursor(self, dictionary=dictionary)
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class AuthenticationRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def test_vercel_deployments_use_secure_session_cookies_by_default(self):
        with patch.dict(
            os.environ,
            {"VERCEL": "1", "SESSION_COOKIE_SECURE": "false"},
            clear=False,
        ):
            self.assertTrue(workconnect._secure_session_cookies())

        with patch.dict(
            os.environ,
            {"VERCEL": "0", "SESSION_COOKIE_SECURE": "true"},
            clear=False,
        ):
            self.assertTrue(workconnect._secure_session_cookies())

        with patch.dict(
            os.environ,
            {"VERCEL": "0", "SESSION_COOKIE_SECURE": "false"},
            clear=False,
        ):
            self.assertFalse(workconnect._secure_session_cookies())

    def _csrf_token(self, path):
        self.client.get(path)
        with self.client.session_transaction() as browser_session:
            return browser_session["_csrf_token"]

    def _photo_upload(self, image_format="JPEG", filename="worker-photo.jpg"):
        photo = io.BytesIO()
        Image.new("RGB", (24, 24), color=(40, 100, 180)).save(
            photo, format=image_format
        )
        photo.seek(0)
        return photo, filename

    def test_registration_hashes_password_creates_role_profile_and_logs_in(self):
        connection = FakeConnection()
        csrf = self._csrf_token("/register")

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/register",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "email": "ASHA@example.test",
                    "password": "a-strong-password",
                    "account_type": "worker",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        user_insert = connection.cursors[0].statements[0]
        self.assertIn("INSERT INTO users", user_insert[0])
        self.assertEqual(user_insert[1][1], "asha@example.test")
        self.assertNotEqual(user_insert[1][2], "a-strong-password")
        self.assertTrue(check_password_hash(user_insert[1][2], "a-strong-password"))
        self.assertIn("INSERT INTO worker_profiles", connection.cursors[0].statements[1][0])
        self.assertEqual(connection.commits, 1)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["user_id"], 41)
            self.assertEqual(browser_session["account_type"], "worker")
            self.assertNotIn("password", browser_session)

    def test_registration_rejects_invalid_data_before_database_access(self):
        csrf = self._csrf_token("/register")
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/register",
                data={
                    "csrf_token": csrf,
                    "name": "Asha",
                    "email": "not-an-email",
                    "password": "short",
                    "account_type": "admin",
                },
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Enter a valid email address.", response.data)
        get_connection.assert_not_called()

    def test_worker_registration_stores_supported_profile_photo_formats(self):
        image_cases = (
            ("JPEG", "worker-photo.jpg", ".jpg"),
            ("JPEG", "worker-photo.jpeg", ".jpg"),
            ("PNG", "worker-photo.png", ".png"),
            ("WEBP", "worker-photo.webp", ".webp"),
        )
        for index, (image_format, filename, saved_extension) in enumerate(image_cases):
            with self.subTest(image_format=image_format, filename=filename):
                client = workconnect.app.test_client()
                client.get("/register")
                with client.session_transaction() as browser_session:
                    csrf = browser_session["_csrf_token"]
                connection = FakeConnection()
                with tempfile.TemporaryDirectory() as upload_dir:
                    with patch.object(
                        workconnect, "PROFILE_PHOTO_UPLOAD_DIR", Path(upload_dir)
                    ), patch.object(
                        workconnect, "get_db_connection", return_value=connection
                    ):
                        response = client.post(
                            "/register",
                            data={
                                "csrf_token": csrf,
                                "name": "Asha Kumar",
                                "email": f"photo{index}@example.test",
                                "password": "a-strong-password",
                                "account_type": "worker",
                                "profile_photo": self._photo_upload(
                                    image_format=image_format, filename=filename
                                ),
                            },
                        )

                    self.assertEqual(response.status_code, 302)
                    profile_insert = connection.cursors[0].statements[1]
                    self.assertIn("profile_photo_path", profile_insert[0])
                    photo_path = profile_insert[1][1]
                    self.assertRegex(
                        photo_path,
                        rf"^worker_profiles/[a-f0-9]{{32}}{saved_extension}$",
                    )
                    stored_photo = Path(upload_dir) / photo_path.split("/", 1)[1]
                    self.assertTrue(stored_photo.is_file())
                    with Image.open(stored_photo) as saved_image:
                        self.assertEqual(saved_image.format, image_format)

    def test_worker_registration_rejects_mismatched_image_extension(self):
        csrf = self._csrf_token("/register")
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/register",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "email": "photo@example.test",
                    "password": "a-strong-password",
                    "account_type": "worker",
                    "profile_photo": self._photo_upload(
                        image_format="JPEG", filename="worker-photo.png"
                    ),
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"file extension does not match", response.data)
        get_connection.assert_not_called()

    def test_worker_registration_rejects_profile_photos_over_five_megabytes(self):
        csrf = self._csrf_token("/register")
        oversized_photo = io.BytesIO(b"x" * (5 * 1024 * 1024 + 1))
        with patch.dict(
            workconnect.app.config, {"MAX_CONTENT_LENGTH": 6 * 1024 * 1024}
        ), patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/register",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "email": "large-photo@example.test",
                    "password": "a-strong-password",
                    "account_type": "worker",
                    "profile_photo": (oversized_photo, "large-photo.jpg"),
                },
            )
            response.request.environ["wsgi.input"].close()

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Profile photos must be 5 MB or smaller.", response.data)
        get_connection.assert_not_called()

    def test_worker_profile_photo_can_be_replaced_by_its_owner(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        previous_photo_path = "worker_profiles/" + ("a" * 32) + ".jpg"
        connection = FakeConnection(
            result={
                "user_id": 21,
                "name": "Asha",
                "location": "Greenfield",
                "skills": "Painting",
                "profile_photo_path": previous_photo_path,
            }
        )
        with tempfile.TemporaryDirectory() as upload_dir:
            previous_photo = Path(upload_dir) / previous_photo_path.split("/", 1)[1]
            previous_photo.write_bytes(b"old photo")
            with patch.object(
                workconnect, "PROFILE_PHOTO_UPLOAD_DIR", Path(upload_dir)
            ), patch.object(
                workconnect, "get_db_connection", return_value=connection
            ):
                profile_page = self.client.get("/worker/profile")
                self.assertEqual(profile_page.status_code, 200)
                self.assertIn(b"/workers/21/photo", profile_page.data)
                with self.client.session_transaction() as browser_session:
                    csrf = browser_session["_csrf_token"]
                response = self.client.post(
                    "/worker/profile",
                    data={
                        "csrf_token": csrf,
                        "name": "Asha Kumar",
                        "location": "Greenfield",
                        "skills": "Painting, Gardening",
                        "profile_photo": self._photo_upload(),
                    },
                )

            self.assertEqual(response.status_code, 302)
            profile_update = connection.cursors[2].statements[1]
            self.assertIn("profile_photo_path", profile_update[0])
            self.assertRegex(
                profile_update[1][4],
                r"^worker_profiles/[a-f0-9]{32}\.jpg$",
            )
            self.assertEqual(profile_update[1][5], 21)
            self.assertFalse(previous_photo.exists())
            self.assertTrue(
                (Path(upload_dir) / profile_update[1][4].split("/", 1)[1]).is_file()
            )

    def test_employers_can_view_worker_photos_and_anonymous_users_cannot(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 31
            browser_session["account_type"] = "employer"
        photo_path = "worker_profiles/" + ("b" * 32) + ".png"
        photo_bytes, _ = self._photo_upload("PNG", "worker-photo.png")
        with tempfile.TemporaryDirectory() as upload_dir:
            stored_photo = Path(upload_dir) / photo_path.split("/", 1)[1]
            stored_photo.write_bytes(photo_bytes.getvalue())
            connection = FakeConnection(result={"profile_photo_path": photo_path})
            with patch.object(
                workconnect, "PROFILE_PHOTO_UPLOAD_DIR", Path(upload_dir)
            ), patch.object(
                workconnect, "get_db_connection", return_value=connection
            ):
                response = self.client.get("/workers/21/photo")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            self.assertIn("no-store", response.headers["Cache-Control"])
            response.close()

            anonymous_client = workconnect.app.test_client()
            anonymous_response = anonymous_client.get("/workers/21/photo")
        self.assertEqual(anonymous_response.status_code, 302)

    def test_worker_profile_photo_falls_back_to_database_when_disk_is_read_only(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        connection = FakeConnection(
            result={
                "user_id": 21,
                "name": "Asha",
                "email": "asha@example.test",
                "location": "Greenfield",
                "skills": "Painting",
                "experience_years": 3,
                "contact_visible": False,
                "profile_photo_path": None,
            }
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect,
            "_store_worker_profile_photo",
            side_effect=OSError("Read-only file system"),
        ):
            csrf = self._csrf_token("/worker/profile")
            response = self.client.post(
                "/worker/profile",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "location": "Greenfield",
                    "skills": "Painting",
                    "profile_photo": self._photo_upload("PNG", "worker-photo.png"),
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        self.assertEqual(connection.commits, 1)
        update_cursor = connection.cursors[3]
        self.assertIn("UPDATE worker_profiles", update_cursor.statements[1][0])
        stored_path = update_cursor.statements[1][1][4]
        self.assertRegex(stored_path, r"^worker_profiles/[a-f0-9]{32}\.png$")
        photo_insert = update_cursor.statements[2]
        self.assertIn("INSERT INTO worker_profile_photos", photo_insert[0])
        self.assertEqual(photo_insert[1][0], 21)
        self.assertEqual(photo_insert[1][1], stored_path)
        self.assertEqual(photo_insert[1][2], "image/png")
        self.assertTrue(bytes(photo_insert[1][3]).startswith(b"\x89PNG"))

    def test_worker_profile_photo_serves_from_database_when_not_on_disk(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        photo_path = "worker_profiles/" + ("e" * 32) + ".webp"
        photo_bytes, _ = self._photo_upload("WEBP", "worker-photo.webp")
        raw_bytes = photo_bytes.getvalue()
        connection = FakeConnection(result={"profile_photo_path": photo_path})
        with tempfile.TemporaryDirectory() as empty_dir:
            with patch.object(
                workconnect, "PROFILE_PHOTO_UPLOAD_DIR", Path(empty_dir)
            ), patch.object(
                workconnect, "get_db_connection", return_value=connection
            ), patch.object(
                workconnect,
                "_load_worker_profile_photo_from_db",
                return_value={"mime_type": "image/webp", "photo_data": raw_bytes},
            ):
                response = self.client.get("/workers/21/photo")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/webp")
            self.assertEqual(response.data, raw_bytes)
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            response.close()

    def test_worker_registration_uses_database_photo_storage_on_vercel(self):
        csrf = self._csrf_token("/register")
        connection = FakeConnection()
        with patch.dict(os.environ, {"VERCEL": "1"}), patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect, "_store_worker_profile_photo"
        ) as store_disk:
            response = self.client.post(
                "/register",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "email": "vercel-photo@example.test",
                    "password": "a-strong-password",
                    "account_type": "worker",
                    "profile_photo": self._photo_upload("JPEG", "worker-photo.jpg"),
                },
            )

        self.assertEqual(response.status_code, 302)
        store_disk.assert_not_called()
        self.assertEqual(connection.commits, 1)
        insert_cursor = connection.cursors[1]
        self.assertIn("INSERT INTO worker_profile_photos", insert_cursor.statements[2][0])
        self.assertEqual(insert_cursor.statements[2][1][2], "image/jpeg")

    def test_employer_cannot_upload_a_worker_profile_photo(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 31
            browser_session["account_type"] = "employer"
        csrf = self._csrf_token("/worker/profile")
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/worker/profile",
                data={
                    "csrf_token": csrf,
                    "name": "Employer",
                    "location": "Greenfield",
                    "skills": "",
                    "profile_photo": self._photo_upload(),
                },
            )
        self.assertEqual(response.status_code, 403)
        get_connection.assert_not_called()

    def test_unknown_and_incorrect_login_use_the_same_error(self):
        password_hash = generate_password_hash("correct-password")
        cases = (
            ("missing@example.test", None),
            (
                "known@example.test",
                {
                    "user_id": 8,
                    "account_type": "worker",
                    "password_hash": password_hash,
                },
            ),
        )
        for email, user in cases:
            client = workconnect.app.test_client()
            client.get("/login")
            with client.session_transaction() as browser_session:
                csrf = browser_session["_csrf_token"]
            with patch.object(
                workconnect,
                "get_db_connection",
                return_value=FakeConnection(result=user),
            ):
                response = client.post(
                    "/login",
                    data={
                        "csrf_token": csrf,
                        "email": email,
                        "password": "wrong-password",
                    },
                )
            self.assertEqual(response.status_code, 400)
            self.assertIn(b"Invalid email or password.", response.data)
            self.assertNotIn(b"Email not found", response.data)
            self.assertNotIn(b"Password incorrect", response.data)

    def test_unknown_login_verifies_against_a_dummy_password_hash(self):
        csrf = self._csrf_token("/login")
        connection = FakeConnection(result=None)
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect, "check_password_hash", return_value=False
        ) as verify_password:
            response = self.client.post(
                "/login",
                data={
                    "csrf_token": csrf,
                    "email": "missing@example.test",
                    "password": "valid-length-password",
                },
            )

        self.assertEqual(response.status_code, 400)
        verify_password.assert_called_once_with(
            workconnect.DUMMY_PASSWORD_HASH, "valid-length-password"
        )

    def test_valid_login_starts_role_session_and_redirects(self):
        csrf = self._csrf_token("/login")
        connection = FakeConnection(
            result={
                "user_id": 8,
                "account_type": "employer",
                "password_hash": generate_password_hash("correct-password"),
            }
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/login",
                data={
                    "csrf_token": csrf,
                    "email": "employer@example.test",
                    "password": "correct-password",
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/employer/dashboard"))
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["user_id"], 8)
            self.assertEqual(browser_session["account_type"], "employer")
            self.assertNotIn("password_hash", browser_session)

    def test_login_ignores_external_next_destination(self):
        response = self.client.get("/login?next=https%3A%2F%2Fexample.com")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'name="next"', response.data)

    def test_worker_login_reads_database_role_and_redirects_to_worker_dashboard(self):
        csrf = self._csrf_token("/login")
        connection = FakeConnection(
            result={
                "user_id": 12,
                "account_type": "worker",
                "password_hash": generate_password_hash("correct-password"),
            }
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/login",
                data={
                    "csrf_token": csrf,
                    "email": "worker@example.test",
                    "password": "correct-password",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["account_type"], "worker")
            self.assertNotIn("password_hash", browser_session)

    def test_database_promoted_admin_login_uses_admin_dashboard(self):
        csrf = self._csrf_token("/login")
        connection = FakeConnection(
            result={
                "user_id": 91,
                "account_type": "employer",
                "is_admin": 1,
                "password_hash": generate_password_hash("correct-password"),
            }
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/login",
                data={
                    "csrf_token": csrf,
                    "email": "admin@example.test",
                    "password": "correct-password",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin/verifications"))
        with self.client.session_transaction() as browser_session:
            self.assertTrue(browser_session["is_admin"])

    def test_role_pages_require_login_and_correct_role(self):
        response = self.client.get("/worker/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/login"))

        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 9
            browser_session["account_type"] = "worker"
        response = self.client.get("/employer/dashboard")
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"Access restricted", response.data)
        self.assertIn(b"permission to access this page", response.data)

        with self.client.session_transaction() as browser_session:
            browser_session["account_type"] = "employer"
        response = self.client.get("/worker/dashboard")
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"Access restricted", response.data)

    def test_worker_navigation_shows_only_worker_features(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"

        response = self.client.get("/")
        navigation = response.data.split(b'<nav class="site-nav"', 1)[1].split(
            b"</nav>", 1
        )[0]
        for label in (
            b"Dashboard",
            b"Find jobs",
            b"Hired jobs",
            b"Earnings",
            b"My profile",
        ):
            self.assertIn(label, navigation)
        for label in (b"Applications", b"Post a job", b"My job posts"):
            self.assertNotIn(label, navigation)

    def test_employer_navigation_shows_only_employer_features(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 31
            browser_session["account_type"] = "employer"

        response = self.client.get("/")
        navigation = response.data.split(b'<nav class="site-nav"', 1)[1].split(
            b"</nav>", 1
        )[0]
        for label in (
            b"Dashboard",
            b"My job posts",
            b"Applications",
            b"Post a job",
            b"My profile",
        ):
            self.assertIn(label, navigation)
        for label in (
            b"Find jobs",
            b"Hired jobs",
            b"Earnings",
        ):
            self.assertNotIn(label, navigation)

    def test_worker_dashboard_renders_for_worker_role(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 12
            browser_session["account_type"] = "worker"
        connection = FakeConnection(
            result={
                "user_id": 12,
                "name": "Asha Kumar",
                "location": "Greenfield",
                "skills": "Painting, Gardening",
                "profile_photo_path": "worker_profiles/" + ("c" * 32) + ".jpg",
                "verification_status": "not_verified",
                "verification_rejection_reason": None,
                "verification_reviewed_at": None,
            },
            rows=[
                {
                    "job_id": job_id,
                    "job_title": title,
                    "employer": "Greenfield Homes",
                    "applied_at": datetime(2026, 12, job_id),
                    "status": "pending",
                }
                for job_id, title in (
                    (1, "Painter"),
                    (2, "Gardener"),
                    (3, "Electrician"),
                    (4, "Cleaner"),
                )
            ],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome, Asha Kumar", response.data)
        self.assertIn(b"Painting", response.data)
        self.assertIn(b"Gardening", response.data)
        self.assertIn(b"Show 1 more application", response.data)
        self.assertIn(b"Cleaner", response.data)
        self.assertIn(b"/workers/12/photo", response.data)
        self.assertIn(b"Identity verification", response.data)
        self.assertIn(b"Identity not verified", response.data)
        self.assertIn(
            "wp.verification_status",
            connection.cursors[0].statements[0][0],
        )

    def test_employer_dashboard_renders_for_employer_role(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 15
            browser_session["account_type"] = "employer"
        connection = FakeConnection(
            result={"name": "Greenfield Homes"},
            rows=[
                {
                    "id": job_id,
                    "title": title,
                    "location": "Greenfield",
                    "daily_wage": 700,
                    "working_hours": "9 AM–5 PM",
                    "deadline": "2026-12-10",
                    "applicant_count": 3,
                }
                for job_id, title in (
                    (6, "Painter"),
                    (7, "Gardener"),
                    (8, "Electrician"),
                    (9, "Cleaner"),
                )
            ],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Greenfield Homes", response.data)
        self.assertIn(b"Painter", response.data)
        self.assertIn(b"Show 1 more active job", response.data)
        self.assertIn(b"Gardener", response.data)
        self.assertIn(b"Cleaner", response.data)
        self.assertIn(b"3", response.data)

    def test_employer_job_form_is_role_protected(self):
        response = self.client.get("/employer/jobs/new")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/login"))
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 12
            browser_session["account_type"] = "worker"
        response = self.client.get("/employer/jobs/new")
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"Access restricted", response.data)

    def test_worker_profile_can_only_be_updated_for_session_user(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        connection = FakeConnection(
            result={
                "user_id": 21,
                "name": "Asha",
                "location": "Old area",
                "skills": "Painting",
                "profile_photo_path": None,
            }
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            csrf = self._csrf_token("/worker/profile")
            response = self.client.post(
                "/worker/profile",
                data={
                    "csrf_token": csrf,
                    "name": "Asha Kumar",
                    "location": "Greenfield",
                    "skills": "Painting, Gardening",
                    "experience_years": "5",
                    "contact_visible": "yes",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        user_update = connection.cursors[2].statements[0]
        profile_update = connection.cursors[2].statements[1]
        self.assertIn("UPDATE users", user_update[0])
        self.assertEqual(user_update[1], ("Asha Kumar", 21))
        self.assertEqual(
            profile_update[1],
            ("Greenfield", "Painting, Gardening", 5, True, None, 21),
        )
        self.assertEqual(connection.commits, 1)

    def test_worker_profile_uses_database_details_and_shows_profile_sections(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        connection = FakeConnection(
            result={
                "user_id": 21,
                "name": "Asha Kumar",
                "email": "asha@example.test",
                "location": "Greenfield",
                "skills": "Painting, Gardening",
                "experience_years": 5,
                "contact_visible": False,
                "profile_photo_path": None,
                "verification_status": "pending",
                "verification_rejection_reason": None,
                "verification_submitted_at": datetime(2026, 12, 4),
                "verification_reviewed_at": None,
            },
            profile_reviews=[
                {
                    "reviewer_name": "Greenfield Homes",
                    "rating": 5,
                    "feedback": "Reliable and careful work.",
                    "job_title": "Painter",
                    "created_at": None,
                    "created_at_label": "Jun 10, 2025",
                }
            ],
            work_history=[
                {
                    "job_id": 9,
                    "title": "Painter",
                    "location": "Greenfield",
                    "work_status": "completed",
                    "work_started_at": None,
                    "work_verified_at": None,
                    "completed_at_label": "Jun 10, 2025",
                }
            ],
            completed_jobs_count=1,
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertIn(b"Asha Kumar", response.data)
        self.assertIn(b"asha@example.test", response.data)
        self.assertIn(b"5 years of experience", response.data)
        self.assertIn(b"Skills &amp; expertise", response.data)
        self.assertIn(b"Painting", response.data)
        self.assertIn(b"Profile completion", response.data)
        self.assertIn(b"80%", response.data)
        self.assertIn(b"Identity verification status", response.data)
        self.assertIn(b"Pending identity review", response.data)
        self.assertIn(b"Work history", response.data)
        self.assertIn(b"Painter", response.data)
        self.assertIn(b"Reliable and careful work.", response.data)
        self.assertIn(b"Upload Profile Photo", response.data)
        self.assertIn(b"Share my email on my public profile", response.data)
        self.assertFalse(response.headers.get("Cache-Control") == "public")
        self.assertIn(
            "wp.experience_years",
            connection.cursors[0].statements[0][0],
        )
        self.assertIn(
            "wp.verification_status",
            connection.cursors[0].statements[0][0],
        )

    def test_worker_profile_rejects_experience_outside_supported_range(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
            browser_session["_csrf_token"] = "valid-token"
        connection = FakeConnection(
            result={
                "user_id": 21,
                "name": "Asha Kumar",
                "email": "asha@example.test",
                "location": "Greenfield",
                "skills": "Painting",
                "experience_years": None,
                "contact_visible": False,
                "profile_photo_path": None,
            }
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/worker/profile",
                data={
                    "csrf_token": "valid-token",
                    "name": "Asha Kumar",
                    "location": "Greenfield",
                    "skills": "Painting",
                    "experience_years": "61",
                },
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Enter years of experience from 0 to 60", response.data)
        self.assertEqual(connection.commits, 0)
        self.assertFalse(
            any(
                statement.startswith("UPDATE")
                for cursor in connection.cursors
                for statement, _ in cursor.statements
            )
        )

    def test_employer_profile_updates_contact_and_organization_fields(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 33
            browser_session["account_type"] = "employer"
        connection = FakeConnection(
            result={
                "contact_name": "Asha",
                "organization_name": "Old company",
                "location": "Old area",
            }
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            csrf = self._csrf_token("/employer/profile")
            response = self.client.post(
                "/employer/profile",
                data={
                    "csrf_token": csrf,
                    "contact_name": "Asha Kumar",
                    "organization_name": "Greenfield Homes",
                    "location": "Greenfield",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/employer/dashboard"))
        self.assertEqual(connection.cursors[2].statements[0][1], ("Asha Kumar", 33))
        self.assertEqual(
            connection.cursors[2].statements[1][1],
            ("Greenfield Homes", "Greenfield", 33),
        )
        self.assertEqual(connection.commits, 1)

    def test_profile_updates_validate_lengths_and_reject_wrong_roles(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 21
            browser_session["account_type"] = "worker"
        connection = FakeConnection(
            result={"name": "Asha", "location": "Greenfield", "skills": ""}
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection) as get_connection:
            csrf = self._csrf_token("/worker/profile")
            response = self.client.post(
                "/worker/profile",
                data={
                    "csrf_token": csrf,
                    "name": "Asha",
                    "location": "L" * 151,
                    "skills": "",
                },
            )
            forbidden = self.client.get("/employer/profile")

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Location must be 150 characters or fewer.", response.data)
        self.assertEqual(connection.commits, 0)
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(get_connection.call_count, 2)

    def test_logout_requires_csrf_and_clears_session(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 9
            browser_session["account_type"] = "employer"
            browser_session["_csrf_token"] = "valid-token"

        response = self.client.post("/logout", data={"csrf_token": "invalid-token"})
        self.assertEqual(response.status_code, 400)

        response = self.client.post("/logout", data={"csrf_token": "valid-token"})
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(dict(browser_session), {})


if __name__ == "__main__":
    unittest.main()

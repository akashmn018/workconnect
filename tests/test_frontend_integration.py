import os
import unittest
from unittest.mock import Mock, patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class FrontendIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = workconnect.app.test_client()

    def test_homepage_renders_with_frontend_assets(self):
        cursor = Mock()
        cursor.fetchone.return_value = {
            "active_job_count": 1,
            "worker_count": 4,
            "employer_count": 2,
        }
        cursor.fetchall.side_effect = [
            [
                {
                    "id": 12,
                    "title": "Electrician",
                    "category": "Electrical",
                    "daily_wage": "1250.00",
                    "working_hours": "9 AM–5 PM",
                    "location": "Bengaluru",
                    "employer": "Local Services",
                }
            ],
            [{"category": "Electrical", "openings": 1}],
        ]
        connection = Mock()
        connection.cursor.return_value = cursor
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/static/css/style.css", response.data)
        self.assertIn(b"/static/js/main.js", response.data)
        self.assertIn(b"Find Your Dream Job", response.data)
        self.assertIn(b"with WorkConnect.", response.data)
        self.assertIn(b"Find local opportunities", response.data)
        self.assertIn(b'name="q"', response.data)
        self.assertIn(b'name="location"', response.data)
        self.assertIn(b"Latest opportunities", response.data)
        self.assertIn(b"Electrician", response.data)
        self.assertIn(b"Local Services", response.data)
        self.assertIn(b"Open jobs", response.data)
        self.assertIn(b"How it works", response.data)
        self.assertIn(b"How WorkConnect works", response.data)
        self.assertIn(b"/jobs?category=Electrical", response.data)
        self.assertIn(b"Create employer account", response.data)
        self.assertNotIn(b"Sample listing", response.data)
        self.assertNotIn(b"Sample local jobs", response.data)
        self.assertIn(b">Log in</a>", response.data)
        self.assertIn(b">Create account</a>", response.data)
        self.assertIn(b"Footer navigation", response.data)
        self.assertIn(b'class="hero-particles"', response.data)

        stylesheet = self.client.get("/static/css/style.css")
        script = self.client.get("/static/js/main.js")

        try:
            self.assertEqual(stylesheet.status_code, 200)
            self.assertEqual(script.status_code, 200)
            self.assertIn(b":root", stylesheet.data)
            self.assertNotIn(b"images.unsplash.com", stylesheet.data)
            self.assertIn(b"--gradient-forest", stylesheet.data)
            self.assertIn(b"@keyframes wc-page-enter", stylesheet.data)
            self.assertIn(b"@media (prefers-reduced-motion: reduce)", stylesheet.data)
        finally:
            stylesheet.close()
            script.close()

    def test_homepage_shows_empty_states_when_no_jobs_are_open(self):
        cursor = Mock()
        cursor.fetchone.return_value = {
            "active_job_count": 0,
            "worker_count": 0,
            "employer_count": 0,
        }
        cursor.fetchall.side_effect = [[], []]
        connection = Mock()
        connection.cursor.return_value = cursor

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No open roles right now", response.data)
        self.assertIn(b"New categories will appear", response.data)
        self.assertNotIn(b"Sample listing", response.data)

    def test_registration_links_preselect_the_account_role(self):
        for account_type in ("worker", "employer"):
            with self.subTest(account_type=account_type):
                response = self.client.get(
                    "/register",
                    query_string={"account_type": account_type},
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn(
                    f'value="{account_type}" selected'.encode(),
                    response.data,
                )

    def test_identity_verification_and_admin_routes_require_authorization(self):
        for method, path in (
            ("POST", "/worker/verification"),
            ("GET", "/admin/verifications"),
            ("GET", "/admin/verifications/12/document"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.open(path, method=method)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login", response.location)

    def test_web_app_manifest_is_available_and_legacy_service_worker_is_removed(self):
        responses = []
        try:
            manifest_response = self.client.get("/static/manifest.webmanifest")
            responses.append(manifest_response)
            self.assertEqual(manifest_response.status_code, 200)
            manifest = manifest_response.get_json()
            self.assertEqual(manifest["display"], "standalone")
            self.assertEqual(manifest["scope"], "/")
            self.assertEqual(
                manifest["icons"][0]["src"],
                "/static/images/workconnect-icon-192.png",
            )

            self.assertEqual(self.client.get("/service-worker.js").status_code, 404)

            icon = self.client.get("/static/images/workconnect-icon-192.png")
            responses.append(icon)
            self.assertEqual(icon.status_code, 200)
        finally:
            for response in responses:
                response.close()

    def test_frontend_disables_existing_push_subscriptions(self):
        response = self.client.get("/static/js/main.js")
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"unregisterLegacyPushWorker", response.data)
            self.assertIn(b"subscription.unsubscribe()", response.data)
            self.assertNotIn(b"Notification.requestPermission", response.data)
            self.assertNotIn(b"PushManager", response.data)
        finally:
            response.close()

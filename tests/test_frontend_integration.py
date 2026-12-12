import os
import unittest

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class FrontendIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = workconnect.app.test_client()

    def test_homepage_renders_with_frontend_assets(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/static/css/style.css", response.data)
        self.assertIn(b"/static/js/main.js", response.data)
        self.assertIn(b"Find Work.", response.data)
        self.assertIn(b"Hire Talent.", response.data)
        self.assertIn(b"Build Your Future.", response.data)
        self.assertIn(b"reliable local services.", response.data)
        self.assertIn(b"Browse local jobs", response.data)
        self.assertIn(b"What brings you to WorkConnect?", response.data)
        self.assertIn(b"Create an employer account", response.data)
        self.assertNotIn(b"Sample listing", response.data)
        self.assertNotIn(b"Sample local jobs", response.data)
        self.assertIn(b">Log in</a>", response.data)
        self.assertIn(b">Create account</a>", response.data)
        self.assertIn(b"class=\"worker-illustration\"", response.data)

        stylesheet = self.client.get("/static/css/style.css")
        script = self.client.get("/static/js/main.js")

        try:
            self.assertEqual(stylesheet.status_code, 200)
            self.assertEqual(script.status_code, 200)
            self.assertIn(b":root", stylesheet.data)
        finally:
            stylesheet.close()
            script.close()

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

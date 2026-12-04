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
        self.assertIn(b"Find Jobs", response.data)
        self.assertIn(b"Hire Workers", response.data)
        self.assertIn(b">Login</a>", response.data)
        self.assertIn(b">Register</a>", response.data)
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

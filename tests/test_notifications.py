import os
import unittest
from unittest.mock import patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class RemovedNotificationRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def test_removed_notification_routes_return_not_found_without_database_access(self):
        routes = (
            "/notifications",
            "/notifications/unread-count",
            "/notifications/61/open",
            "/notifications/push/config",
        )
        with patch.object(workconnect, "get_db_connection") as get_connection:
            for route in routes:
                with self.subTest(route=route):
                    self.assertEqual(self.client.get(route).status_code, 404)

        get_connection.assert_not_called()

    def test_shared_navigation_no_longer_renders_notification_link(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"notification-bell", response.data)
        self.assertNotIn(b"Notifications", response.data)


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import mysql.connector

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class NotificationCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.rowcount = 1
        self.lastrowid = 61

    def execute(self, statement, params=None):
        self.connection.statements.append((statement, params))
        if self.connection.errors:
            raise self.connection.errors.pop(0)
        if self.connection.results:
            self.result = self.connection.results.pop(0)
        if self.connection.rowcounts:
            self.rowcount = self.connection.rowcounts.pop(0)

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result or []

    def close(self):
        pass


class NotificationConnection:
    def __init__(self, results=None, rowcounts=None, errors=None):
        self.results = list(results or [])
        self.rowcounts = list(rowcounts or [])
        self.errors = list(errors or [])
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        return NotificationCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class NotificationRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role="worker", user_id=12):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["account_type"] = role
            browser_session["_csrf_token"] = "test-csrf-token"

    def test_browser_push_endpoints_are_removed(self):
        routes = (
            ("get", "/notifications/push/config"),
            ("post", "/notifications/push/subscribe"),
            ("post", "/notifications/push/unsubscribe"),
        )
        for method, route in routes:
            with self.subTest(route=route):
                response = getattr(self.client, method)(route)
                self.assertEqual(response.status_code, 404)


    def test_notification_history_shows_unread_state_and_open_marks_read(self):
        self._set_session()
        notification = {
            "notification_id": 61,
            "notification_type": "application_status_changed",
            "title": "Application status updated",
            "body": "Your application for Painter is now hired.",
            "created_at": datetime(2026, 12, 12, 8, 0),
            "read_at": None,
        }
        history_connection = NotificationConnection(
            results=[[notification], {"unread_count": 1}]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=history_connection
        ):
            history = self.client.get("/notifications")

        self.assertEqual(history.status_code, 200)
        self.assertIn(b"1 unread", history.data)
        self.assertIn(b"Your application for Painter is now hired.", history.data)
        self.assertIn(b"Unread", history.data)
        self.assertEqual(history.headers["Cache-Control"], "private, no-store")

        open_connection = NotificationConnection(
            results=[
                {
                    "notification_type": "application_status_changed",
                    "job_id": 7,
                    "worker_user_id": 12,
                    "employer_user_id": 20,
                }
            ]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=open_connection
        ):
            opened = self.client.get("/notifications/61/open")

        self.assertEqual(opened.status_code, 302)
        self.assertTrue(opened.headers["Location"].endswith("/jobs/7"))
        self.assertIn("COALESCE(read_at, CURRENT_TIMESTAMP)", open_connection.statements[1][0])
        self.assertEqual(open_connection.statements[1][1], (61, 12))
        self.assertEqual(open_connection.commits, 1)

    def test_notification_history_database_error_logs_only_safe_mysql_metadata(self):
        self._set_session()
        connection = NotificationConnection(
            errors=[
                mysql.connector.ProgrammingError(
                    "private database detail",
                    errno=1142,
                    sqlstate="42000",
                )
            ]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            with self.assertLogs(workconnect.app.logger, level="ERROR") as captured:
                response = self.client.get("/notifications")

        self.assertEqual(response.status_code, 503)
        self.assertIn(
            "WorkConnect is temporarily unavailable",
            response.get_data(as_text=True),
        )
        self.assertIn("mysql_errno=1142", captured.output[0])
        self.assertIn("sqlstate=42000", captured.output[0])
        self.assertNotIn("private database detail", captured.output[0])
        self.assertNotIn("1142", response.get_data(as_text=True))

    def test_notification_open_cannot_access_another_users_notification(self):
        self._set_session(role="worker", user_id=13)
        connection = NotificationConnection(results=[None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/notifications/61/open")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(connection.statements[0][1], (61, 13))

    def test_notification_open_preserves_safe_destination_through_login(self):
        response = self.client.get("/notifications/61/open")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].startswith("/login?"))
        self.assertEqual(
            parse_qs(urlsplit(response.headers["Location"]).query)["next"],
            ["/notifications/61/open"],
        )
        self.assertIsNone(workconnect._safe_local_redirect_url("//example.com"))
        self.assertIsNone(workconnect._safe_local_redirect_url("/\\example.com"))

    def test_unread_count_is_returned_for_the_signed_in_user(self):
        self._set_session(role="employer", user_id=20)
        connection = NotificationConnection(results=[{"unread_count": 3}])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/notifications/unread-count")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"unread_count": 3})
        self.assertEqual(connection.statements[0][1], (20,))
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")

    def test_unread_count_database_error_logs_only_safe_mysql_metadata(self):
        self._set_session()
        connection = NotificationConnection(
            errors=[
                mysql.connector.ProgrammingError(
                    "private database detail",
                    errno=1142,
                    sqlstate="42000",
                )
            ]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            with self.assertLogs(workconnect.app.logger, level="ERROR") as captured:
                response = self.client.get("/notifications/unread-count")

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.get_json(),
            {"error": "Notification count is temporarily unavailable."},
        )
        self.assertIn("mysql_errno=1142", captured.output[0])
        self.assertIn("sqlstate=42000", captured.output[0])
        self.assertNotIn("private database detail", captured.output[0])
        self.assertNotIn("1142", response.get_data(as_text=True))

if __name__ == "__main__":
    unittest.main()

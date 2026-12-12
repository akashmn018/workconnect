import base64
import json
import os
import unittest
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

import mysql.connector
from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException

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


def _b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _vapid_environment():
    vapid = Vapid()
    vapid.generate_keys()
    private_key = vapid.private_key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_key = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return {
        "VAPID_PUBLIC_KEY": _b64url(public_key),
        "VAPID_PRIVATE_KEY": _b64url(private_key),
        "VAPID_SUBJECT": "mailto:notifications@example.com",
    }


def _push_subscription():
    public_key = Vapid()
    public_key.generate_keys()
    browser_key = public_key.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return {
        "endpoint": "https://fcm.googleapis.com/fcm/send/browser-endpoint",
        "keys": {
            "p256dh": _b64url(browser_key),
            "auth": _b64url(b"test-auth-secret"),
        },
    }


def _stored_push_subscription(subscription_id):
    subscription = _push_subscription()
    return {
        "subscription_id": subscription_id,
        "endpoint": subscription["endpoint"],
        "p256dh": subscription["keys"]["p256dh"],
        "auth": subscription["keys"]["auth"],
    }


class NotificationRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role="worker", user_id=12):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["account_type"] = role
            browser_session["_csrf_token"] = "test-csrf-token"

    def test_push_config_reports_missing_keys_without_exposing_private_values(self):
        self._set_session()
        empty_values = {
            "VAPID_PUBLIC_KEY": "",
            "VAPID_PRIVATE_KEY": "",
            "VAPID_SUBJECT": "",
        }
        with patch.dict(os.environ, empty_values):
            response = self.client.get("/notifications/push/config")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["configured"])
        self.assertIn("VAPID_PRIVATE_KEY", response.get_json()["error"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_push_config_exposes_only_the_matching_public_key(self):
        self._set_session()
        settings = _vapid_environment()
        with patch.dict(os.environ, settings):
            response = self.client.get("/notifications/push/config")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["configured"])
        self.assertEqual(response.get_json()["public_key"], settings["VAPID_PUBLIC_KEY"])
        self.assertNotIn(settings["VAPID_PRIVATE_KEY"], response.get_data(as_text=True))

    def test_push_config_rejects_mismatched_vapid_key_pair(self):
        self._set_session()
        settings = _vapid_environment()
        settings["VAPID_PUBLIC_KEY"] = _b64url(b"\x04" + b"\x01" * 64)
        with patch.dict(os.environ, settings):
            response = self.client.get("/notifications/push/config")

        self.assertEqual(response.status_code, 503)
        self.assertIn("does not match", response.get_json()["error"])

    def test_user_can_save_and_remove_only_their_valid_subscription(self):
        self._set_session(role="employer", user_id=20)
        subscription = _push_subscription()
        connection = NotificationConnection()
        with patch.dict(os.environ, _vapid_environment()), patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            saved = self.client.post(
                "/notifications/push/subscribe",
                json=subscription,
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.get_json(), {"saved": True})
        insert, values = connection.statements[0]
        self.assertIn("INSERT INTO push_subscriptions", insert)
        self.assertEqual(values[0], 20)
        self.assertEqual(values[2:], (
            subscription["endpoint"],
            subscription["keys"]["p256dh"],
            subscription["keys"]["auth"],
        ))
        self.assertEqual(connection.commits, 1)

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            removed = self.client.post(
                "/notifications/push/unsubscribe",
                json=subscription,
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(removed.status_code, 200)
        self.assertIn("DELETE FROM push_subscriptions", connection.statements[1][0])
        self.assertEqual(connection.statements[1][1][0], 20)
        self.assertEqual(connection.commits, 2)

    def test_subscriptions_cannot_be_saved_when_vapid_is_unconfigured(self):
        self._set_session()
        empty_values = {
            "VAPID_PUBLIC_KEY": "",
            "VAPID_PRIVATE_KEY": "",
            "VAPID_SUBJECT": "",
        }
        with patch.dict(os.environ, empty_values), patch.object(
            workconnect, "get_db_connection"
        ) as get_connection:
            response = self.client.post(
                "/notifications/push/subscribe",
                json=_push_subscription(),
                headers={"X-CSRF-Token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("VAPID_PUBLIC_KEY", response.get_json()["error"])
        get_connection.assert_not_called()

    def test_subscription_rejects_invalid_endpoint_and_csrf(self):
        self._set_session()
        invalid = _push_subscription()
        invalid["endpoint"] = "https://127.0.0.1/private"
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/notifications/push/subscribe",
                json=invalid,
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 400)
        get_connection.assert_not_called()

        invalid["endpoint"] = "https://fcm.googleapis.com/fcm/send/browser-endpoint"
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/notifications/push/subscribe",
                json=invalid,
                headers={"X-CSRF-Token": "wrong-token"},
            )
        self.assertEqual(response.status_code, 400)
        get_connection.assert_not_called()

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

    def test_push_delivery_removes_expired_subscriptions(self):
        subscription = _stored_push_subscription(4)
        connection = NotificationConnection(results=[[subscription]])
        expired_response = Mock(status_code=410)
        with patch.dict(os.environ, _vapid_environment()), patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect,
            "webpush",
            side_effect=WebPushException("subscription expired", response=expired_response),
        ) as send_push, workconnect.app.test_request_context("/"):
            workconnect._send_push_notification(
                12, 61, "Application status updated", "Your application was hired."
            )

        self.assertEqual(send_push.call_count, 1)
        self.assertEqual(
            send_push.call_args.kwargs["subscription_info"]["endpoint"],
            subscription["endpoint"],
        )
        payload = json.loads(send_push.call_args.kwargs["data"])
        self.assertEqual(payload["title"], "Application status updated")
        self.assertIn("/notifications/61/open", payload["url"])
        self.assertEqual(payload["tag"], "workconnect-notification-61")
        self.assertIn(
            "DELETE FROM push_subscriptions", connection.statements[1][0]
        )
        self.assertEqual(connection.statements[1][1], (4, 12))
        self.assertEqual(connection.commits, 1)

    def test_push_delivery_errors_are_logged_and_subscription_is_retained(self):
        subscription = _stored_push_subscription(5)
        connection = NotificationConnection(results=[[subscription]])
        service_response = Mock(status_code=503)
        with patch.dict(os.environ, _vapid_environment()), patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect,
            "webpush",
            side_effect=WebPushException("temporary service failure", response=service_response),
        ), workconnect.app.test_request_context("/"), self.assertLogs(
            workconnect.app.logger.name, level="WARNING"
        ) as captured:
            workconnect._send_push_notification(
                12, 61, "Application status updated", "Your application was rejected."
            )

        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(connection.commits, 0)
        self.assertIn("HTTP 503", captured.output[0])


if __name__ == "__main__":
    unittest.main()

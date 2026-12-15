import os
import unittest
from datetime import datetime
from decimal import Decimal
from urllib.parse import parse_qs
from unittest.mock import MagicMock, Mock, patch

import mysql.connector

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class ApplicationCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.rowcount = 1
        self.lastrowid = 41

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


class ApplicationConnection:
    def __init__(self, results=None, rowcounts=None, errors=None):
        self.results = list(results or [])
        self.rowcounts = list(rowcounts or [])
        self.errors = list(errors or [])
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        return ApplicationCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class ApplicationRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role, user_id):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["account_type"] = role
            browser_session["_csrf_token"] = "test-csrf-token"

    def test_worker_applies_once_to_an_open_job(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(rowcounts=[1])

        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/jobs/7/apply", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        statement, parameters = connection.statements[0]
        self.assertIn("INSERT INTO applications", statement)
        self.assertIn("j.status = 'active'", statement)
        self.assertIn("j.deadline >= CURRENT_DATE", statement)
        self.assertIn("JOIN worker_profiles", statement)
        self.assertEqual(parameters, (12, 12, 7))
        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(connection.commits, 1)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(
                browser_session["_flashes"],
                [("success", "Your application has been submitted.")],
            )

    def test_worker_job_detail_displays_existing_application_status(self):
        self._set_session("worker", 12)
        job = {
            "id": 7,
            "title": "Painter",
            "category": "Home repair",
            "description": "Paint interior rooms and prepare surfaces.",
            "daily_wage": 700,
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "deadline": "2026-12-10",
            "status": "active",
            "is_open": True,
            "application_id": 31,
            "application_status": "shortlisted",
            "employer": "Greenfield Homes",
        }
        connection = ApplicationConnection(results=[job])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/jobs/7")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"You\xe2\x80\x99ve applied", response.data)
        self.assertIn(b"Shortlisted", response.data)
        self.assertNotIn(b"/jobs/7/apply", response.data)

    def test_worker_job_detail_displays_verified_completion_notification(self):
        self._set_session("worker", 12)
        job = {
            "id": 7,
            "title": "Painter",
            "category": "Home repair",
            "description": "Paint interior rooms and prepare surfaces.",
            "daily_wage": 700,
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "deadline": "2026-12-10",
            "status": "filled",
            "is_open": False,
            "application_id": 31,
            "application_status": "hired",
            "employer": "Greenfield Homes",
            "arrival_status": "arrived",
            "work_status": "completed",
            "work_verified_at": datetime(2026, 12, 4, 9, 0),
            "latest_worker_notification_type": "work_verified",
            "latest_worker_notification_at": datetime(2026, 12, 4, 9, 0),
        }
        connection = ApplicationConnection(results=[job])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/jobs/7")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"Work completion verified on Dec 04, 2026 at 09:00 AM",
            response.data,
        )
        self.assertIn(b"Your employer verified that your work is complete.", response.data)
        self.assertEqual(connection.statements[0][1], (12, 7))

    def test_hired_worker_job_detail_displays_job_arrival_code(self):
        self._set_session("worker", 12)
        job = {
            "id": 7,
            "title": "Painter",
            "category": "Home repair",
            "description": "Paint interior rooms and prepare surfaces.",
            "daily_wage": 700,
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "deadline": "2026-12-10",
            "status": "filled",
            "is_open": False,
            "application_id": 31,
            "application_status": "hired",
            "arrival_status": "not_arrived",
            "arrived_at": None,
            "arrival_verified_at": None,
            "arrival_code_salt": b"arrival-code-test-salt-0000000000",
            "arrival_code_expires_at": datetime(2026, 12, 4, 10, 0),
            "arrival_code_active": True,
            "arrival_code_locked": False,
            "work_status": "not_started",
            "work_started_at": None,
            "completion_requested_at": None,
            "employer": "Greenfield Homes",
        }
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[job]),
        ):
            response = self.client.get("/jobs/7")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Refresh arrival code", response.data)
        self.assertIn(b"/jobs/7/arrival", response.data)
        self.assertIn(b"data:image/png;base64", response.data)
        expected_code = workconnect._arrival_verification_code(
            31, 7, job["arrival_code_salt"]
        )
        self.assertIn(expected_code.encode("ascii"), response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b'name="csrf_token"', response.data)

        arrived_job = dict(
            job,
            arrival_status="arrived",
            arrived_at=datetime(2026, 12, 3, 10, 15),
            arrival_verified_at=datetime(2026, 12, 3, 10, 15),
            arrival_code_active=False,
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[arrived_job]),
        ):
            confirmed = self.client.get("/jobs/7")
        self.assertIn(b"Worker Successfully Verified", confirmed.data)
        self.assertIn(b"Dec 03, 2026 at 10:15 AM", confirmed.data)
        self.assertNotIn(b"/jobs/7/arrival", confirmed.data)
        self.assertIn(b"Start Work", confirmed.data)
        self.assertIn(b"/jobs/7/work/start", confirmed.data)

        in_progress_job = dict(
            arrived_job,
            work_status="in_progress",
            work_started_at=datetime(2026, 12, 3, 10, 20),
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[in_progress_job]),
        ):
            in_progress = self.client.get("/jobs/7")
        self.assertIn(b"Complete Work", in_progress.data)
        self.assertIn(b"/jobs/7/work/complete", in_progress.data)

        pending_job = dict(
            in_progress_job,
            work_status="completion_pending_verification",
            completion_requested_at=datetime(2026, 12, 3, 18, 30),
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[pending_job]),
        ):
            pending = self.client.get("/jobs/7")
        self.assertIn(b"Completion submitted and awaiting employer verification", pending.data)
        self.assertNotIn(b">Complete Work</button>", pending.data)

    def test_worker_refreshes_a_job_specific_code_without_confirming_arrival(self):
        self._set_session("worker", 12)
        application = {"application_id": 31}
        connection = ApplicationConnection(results=[application, None], rowcounts=[1])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/arrival", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/jobs/7"))
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 3)
        select_statement, select_params = connection.statements[0]
        self.assertIn("a.worker_user_id = %s", select_statement)
        self.assertIn("a.status = 'hired'", select_statement)
        self.assertIn("FOR UPDATE", select_statement)
        self.assertEqual(select_params, (7, 12))
        verification_lookup, verification_params = connection.statements[1]
        self.assertIn("FROM job_arrival_verifications", verification_lookup)
        self.assertEqual(verification_params, (31,))
        refresh_statement, refresh_params = connection.statements[2]
        self.assertIn("INSERT INTO job_arrival_verifications", refresh_statement)
        self.assertIn("code_salt = VALUES(code_salt)", refresh_statement)
        self.assertEqual(refresh_params[0], 31)
        self.assertEqual(len(refresh_params[1]), 32)
        self.assertNotIn("UPDATE applications", refresh_statement)
        self.assertNotIn("arrival_notifications", refresh_statement)

    def test_worker_cannot_refresh_a_code_after_arrival_was_verified(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(
            results=[
                {"application_id": 31},
                {"verified_at": datetime(2026, 12, 3, 10, 15)},
            ]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/arrival", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 2)
        self.assertNotIn(
            "INSERT INTO job_arrival_verifications",
            connection.statements[-1][0],
        )

    def test_employer_verifies_only_the_assigned_job_arrival_code(self):
        self._set_session("employer", 20)
        code_salt = b"a" * 32
        code = workconnect._arrival_verification_code(31, 7, code_salt)
        application = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "job_title": "Painter",
            "location": "Greenfield",
            "worker_name": "Asha Kumar",
            "profile_photo_path": "worker_profiles/12.jpg",
        }
        verification = {
            "code_salt": code_salt,
            "code_is_valid": 1,
            "is_locked": 0,
            "verified_at": None,
        }
        connection = ApplicationConnection(
            results=[application, verification],
            rowcounts=[1, 1, 1],
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": code},
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response.headers["Location"].endswith("/employer/jobs/7/applicants")
        )
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 5)
        ownership_query, ownership_params = connection.statements[0]
        self.assertIn("j.employer_user_id = %s", ownership_query)
        self.assertIn("a.status = 'hired'", ownership_query)
        self.assertEqual(ownership_params, (31, 7, 20))
        verification_update, update_params = connection.statements[2]
        self.assertIn("SET verified_at = CURRENT_TIMESTAMP", verification_update)
        self.assertEqual(update_params, (20, 31))
        application_update, application_params = connection.statements[3]
        self.assertIn("arrival_status = 'arrived'", application_update)
        self.assertEqual(application_params, (31,))
        self.assertIn(
            "INSERT INTO arrival_notifications", connection.statements[4][0]
        )
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                (
                    "success",
                    "Job arrival verified: Worker Successfully Verified — "
                    "Asha Kumar · Painter · Greenfield",
                ),
                browser_session["_flashes"],
            )

    def test_arrival_verification_route_requires_employer_role_and_csrf(self):
        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            wrong_role = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": "12345678"},
            )
        self.assertEqual(wrong_role.status_code, 403)
        get_connection.assert_not_called()

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            bad_csrf = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "bad", "code": "12345678"},
            )
        self.assertEqual(bad_csrf.status_code, 400)
        get_connection.assert_not_called()

    def test_employer_rejects_wrong_and_expired_arrival_codes(self):
        self._set_session("employer", 20)
        application = {"application_id": 31}
        wrong_job_code = workconnect._arrival_verification_code(31, 8, b"b" * 32)
        verification = {
            "code_salt": b"b" * 32,
            "code_is_valid": 1,
            "is_locked": 0,
            "verified_at": None,
        }
        wrong_code_connection = ApplicationConnection(
            results=[application, verification],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=wrong_code_connection
        ):
            wrong_code = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": wrong_job_code},
            )

        self.assertEqual(wrong_code.status_code, 302)
        self.assertEqual(wrong_code_connection.commits, 1)
        self.assertEqual(len(wrong_code_connection.statements), 3)
        self.assertIn(
            "failed_attempts = LEAST(failed_attempts + 1",
            wrong_code_connection.statements[2][0],
        )
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("error", "Worker Does Not Match This Job Assignment"),
                browser_session["_flashes"],
            )

        unicode_connection = ApplicationConnection(
            results=[application, verification],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=unicode_connection
        ):
            unicode_code = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": "١٢٣٤٥٦٧٨"},
            )
        self.assertEqual(unicode_code.status_code, 302)
        self.assertIn(
            "failed_attempts = LEAST(failed_attempts + 1",
            unicode_connection.statements[2][0],
        )

        expired_connection = ApplicationConnection(
            results=[
                application,
                {
                    "code_salt": b"b" * 32,
                    "code_is_valid": 0,
                    "is_locked": 0,
                    "verified_at": None,
                },
            ]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=expired_connection
        ):
            expired = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": "12345678"},
            )
        self.assertEqual(expired.status_code, 302)
        self.assertEqual(expired_connection.rollbacks, 1)
        self.assertEqual(len(expired_connection.statements), 2)

    def test_arrival_code_is_locked_after_five_invalid_attempts(self):
        self._set_session("employer", 20)
        application = {"application_id": 31}
        verification = {
            "code_salt": b"c" * 32,
            "code_is_valid": 1,
            "is_locked": 0,
            "verified_at": None,
        }
        wrong_job_code = workconnect._arrival_verification_code(31, 8, b"c" * 32)
        for _ in range(workconnect.ARRIVAL_CODE_MAX_ATTEMPTS):
            connection = ApplicationConnection(
                results=[application, verification],
                rowcounts=[1],
            )
            with patch.object(
                workconnect, "get_db_connection", return_value=connection
            ):
                response = self.client.post(
                    "/employer/jobs/7/applications/31/arrival/verify",
                    data={
                        "csrf_token": "test-csrf-token",
                        "code": wrong_job_code,
                    },
                )
            self.assertEqual(response.status_code, 302)
            self.assertIn(
                "failed_attempts = LEAST(failed_attempts + 1",
                connection.statements[2][0],
            )
            self.assertEqual(
                connection.statements[2][1],
                (
                    workconnect.ARRIVAL_CODE_MAX_ATTEMPTS,
                    workconnect.ARRIVAL_CODE_MAX_ATTEMPTS,
                    workconnect.ARRIVAL_CODE_LOCKOUT_MINUTES,
                    31,
                ),
            )

        locked_connection = ApplicationConnection(
            results=[application, {**verification, "is_locked": 1}]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=locked_connection
        ):
            locked = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": wrong_job_code},
            )
        self.assertEqual(locked.status_code, 302)
        self.assertEqual(len(locked_connection.statements), 2)

    def test_employer_cannot_verify_another_employers_job_or_repeat_checkin(self):
        self._set_session("employer", 20)
        not_owned_connection = ApplicationConnection(results=[None])
        with patch.object(
            workconnect, "get_db_connection", return_value=not_owned_connection
        ):
            not_owned = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": "12345678"},
            )
        self.assertEqual(not_owned.status_code, 404)
        self.assertEqual(not_owned_connection.rollbacks, 1)
        self.assertEqual(len(not_owned_connection.statements), 1)

        repeated_connection = ApplicationConnection(
            results=[
                {"application_id": 31},
                {"verified_at": datetime(2026, 12, 3, 10, 15)},
            ]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=repeated_connection
        ):
            repeated = self.client.post(
                "/employer/jobs/7/applications/31/arrival/verify",
                data={"csrf_token": "test-csrf-token", "code": "12345678"},
            )
        self.assertEqual(repeated.status_code, 302)
        self.assertEqual(repeated_connection.commits, 1)
        self.assertEqual(len(repeated_connection.statements), 2)
        self.assertNotIn(
            "UPDATE applications",
            repeated_connection.statements[-1][0],
        )

    def test_worker_starts_work_only_after_arrival(self):
        self._set_session("worker", 12)
        application = {
            "application_id": 31,
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "arrival_verified_at": datetime(2026, 12, 3, 10, 0),
            "work_status": "not_started",
            "work_started_at": None,
            "completion_requested_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(
            results=[application, {"verified_at": datetime(2026, 12, 3, 10, 0)}],
            rowcounts=[1],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/work/start", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/jobs/7"))
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 3)
        update_statement, parameters = connection.statements[2]
        self.assertIn("work_status = 'in_progress'", update_statement)
        self.assertIn("work_started_at = CURRENT_TIMESTAMP", update_statement)
        self.assertEqual(parameters, (31,))
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("success", "Work started. Your employer can see that it is in progress."),
                browser_session["_flashes"],
            )

    def test_legacy_worker_arrival_does_not_allow_new_work_to_start(self):
        self._set_session("worker", 12)
        legacy_arrival = {
            "application_id": 31,
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "arrival_verified_at": None,
            "work_status": "not_started",
            "work_started_at": None,
            "completion_requested_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(
            results=[legacy_arrival, {"verified_at": None}]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/work/start", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(len(connection.statements), 2)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                (
                    "error",
                    "Your employer must verify your arrival before you can start work.",
                ),
                browser_session["_flashes"],
            )

    def test_worker_cannot_start_work_before_arrival_or_start_twice(self):
        self._set_session("worker", 12)
        not_arrived = {
            "application_id": 31,
            "arrival_status": "not_arrived",
            "arrived_at": None,
            "work_status": "not_started",
            "work_started_at": None,
            "completion_requested_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(results=[not_arrived])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/work/start", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(len(connection.statements), 1)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                (
                    "error",
                    "Your employer must verify your arrival before you can start work.",
                ),
                browser_session["_flashes"],
            )

        already_started = dict(
            not_arrived,
            arrival_status="arrived",
            arrived_at=datetime(2026, 12, 3, 10, 0),
            arrival_verified_at=datetime(2026, 12, 3, 10, 0),
            work_status="in_progress",
            work_started_at=datetime(2026, 12, 3, 10, 5),
        )
        repeat_connection = ApplicationConnection(
            results=[
                already_started,
                {"verified_at": datetime(2026, 12, 3, 10, 0)},
            ]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=repeat_connection
        ):
            repeated = self.client.post(
                "/jobs/7/work/start", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(repeated.status_code, 302)
        self.assertEqual(len(repeat_connection.statements), 2)

    def test_worker_completes_work_with_timestamp_and_employer_notification(self):
        self._set_session("worker", 12)
        application = {
            "application_id": 31,
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "work_status": "in_progress",
            "work_started_at": datetime(2026, 12, 3, 10, 5),
            "completion_requested_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(
            results=[application], rowcounts=[1, 1]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/work/complete", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/jobs/7"))
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 3)
        update_statement, update_params = connection.statements[1]
        self.assertIn(
            "work_status = 'completion_pending_verification'", update_statement
        )
        self.assertIn("completion_requested_at = CURRENT_TIMESTAMP", update_statement)
        self.assertEqual(update_params, (31,))
        notification_statement, notification_params = connection.statements[2]
        self.assertIn("INSERT INTO completion_notifications", notification_statement)
        self.assertEqual(notification_params, (31, 20))
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                (
                    "success",
                    "Completion submitted. Your employer has been notified for verification.",
                ),
                browser_session["_flashes"],
            )

    def test_worker_cannot_complete_before_start_or_submit_completion_twice(self):
        self._set_session("worker", 12)
        not_started = {
            "application_id": 31,
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "work_status": "not_started",
            "work_started_at": None,
            "completion_requested_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(results=[not_started])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/work/complete", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(len(connection.statements), 1)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("error", "Start work before requesting completion."),
                browser_session["_flashes"],
            )

        completion_pending = dict(
            not_started,
            work_status="completion_pending_verification",
            work_started_at=datetime(2026, 12, 3, 10, 5),
            completion_requested_at=datetime(2026, 12, 3, 18, 30),
        )
        repeat_connection = ApplicationConnection(results=[completion_pending])
        with patch.object(
            workconnect, "get_db_connection", return_value=repeat_connection
        ):
            repeated = self.client.post(
                "/jobs/7/work/complete", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(repeated.status_code, 302)
        self.assertEqual(len(repeat_connection.statements), 1)
        self.assertNotIn(
            "INSERT INTO completion_notifications",
            repeat_connection.statements[0][0],
        )

    def test_completion_route_rejects_unauthorized_workers_and_invalid_csrf(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(results=[None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            not_hired = self.client.post(
                "/jobs/7/work/complete",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(not_hired.status_code, 404)
        self.assertEqual(connection.rollbacks, 1)

        with patch.object(workconnect, "get_db_connection") as get_connection:
            bad_csrf = self.client.post(
                "/jobs/7/work/complete", data={"csrf_token": "bad"}
            )
        self.assertEqual(bad_csrf.status_code, 400)
        get_connection.assert_not_called()

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            wrong_role = self.client.post(
                "/jobs/7/work/complete",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(wrong_role.status_code, 403)
        get_connection.assert_not_called()

    def test_employer_verifies_pending_work_and_notifies_worker_once(self):
        self._set_session("employer", 20)
        pending_application = {
            "application_id": 31,
            "worker_user_id": 12,
            "work_status": "completion_pending_verification",
            "work_verified_at": None,
            "employer_user_id": 20,
            "daily_wage": Decimal("700.00"),
        }
        connection = ApplicationConnection(results=[pending_application], rowcounts=[1, 1])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/employer/dashboard"))
        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.rollbacks, 0)
        self.assertIn("j.employer_user_id = %s", connection.statements[0][0])
        update, update_params = connection.statements[1]
        self.assertIn("work_status = 'completed'", update)
        self.assertIn("work_verified_at = CURRENT_TIMESTAMP", update)
        self.assertEqual(update_params, (31,))
        payment_insert, payment_params = connection.statements[2]
        self.assertIn("INSERT INTO work_payments", payment_insert)
        self.assertEqual(payment_params, (31, 20, 12, Decimal("700.00")))
        notification, notification_params = connection.statements[3]
        self.assertIn("INSERT INTO worker_notifications", notification)
        self.assertIn("'work_verified'", notification)
        self.assertEqual(notification_params, (31, 12))

        already_verified = dict(pending_application, work_status="completed")
        repeated_connection = ApplicationConnection(results=[already_verified])
        with patch.object(
            workconnect, "get_db_connection", return_value=repeated_connection
        ):
            repeated = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(repeated.status_code, 302)
        self.assertEqual(len(repeated_connection.statements), 1)
        self.assertEqual(repeated_connection.commits, 1)

    def test_employer_verification_rejects_other_employers_and_invalid_states(self):
        self._set_session("employer", 20)
        unauthorized_connection = ApplicationConnection(results=[None])
        with patch.object(
            workconnect, "get_db_connection", return_value=unauthorized_connection
        ):
            unauthorized = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(unauthorized.status_code, 404)
        self.assertEqual(unauthorized_connection.rollbacks, 1)

        in_progress = {
            "application_id": 31,
            "worker_user_id": 12,
            "work_status": "in_progress",
            "work_verified_at": None,
            "employer_user_id": 20,
        }
        invalid_connection = ApplicationConnection(results=[in_progress])
        with patch.object(
            workconnect, "get_db_connection", return_value=invalid_connection
        ):
            invalid = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(invalid.status_code, 302)
        self.assertEqual(len(invalid_connection.statements), 1)
        self.assertEqual(invalid_connection.rollbacks, 1)

        with patch.object(workconnect, "get_db_connection") as get_connection:
            bad_csrf = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "bad"},
            )
        self.assertEqual(bad_csrf.status_code, 400)
        get_connection.assert_not_called()

        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            wrong_role = self.client.post(
                "/employer/jobs/7/applications/31/verify",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(wrong_role.status_code, 403)
        get_connection.assert_not_called()

    def test_employer_reports_problem_once_and_requires_a_valid_reason(self):
        self._set_session("employer", 20)
        pending_application = {
            "application_id": 31,
            "worker_user_id": 12,
            "work_status": "completion_pending_verification",
            "work_verified_at": None,
            "employer_user_id": 20,
        }
        connection = ApplicationConnection(results=[pending_application, None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={
                    "csrf_token": "test-csrf-token",
                    "details": "Please review the unfinished cabinet doors.",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.commits, 1)
        self.assertEqual(len(connection.statements), 4)
        problem_query = connection.statements[1][0]
        self.assertIn("FROM work_completion_problems", problem_query)
        self.assertIn("FOR UPDATE", problem_query)
        problem_insert, problem_params = connection.statements[2]
        self.assertIn("INSERT INTO work_completion_problems", problem_insert)
        self.assertEqual(
            problem_params,
            (31, 20, "Please review the unfinished cabinet doors."),
        )
        notification_insert, notification_params = connection.statements[3]
        self.assertIn("INSERT INTO worker_notifications", notification_insert)
        self.assertIn("'completion_problem_reported'", notification_insert)
        self.assertEqual(notification_params, (31, 12))

        duplicate_connection = ApplicationConnection(
            results=[pending_application, {"application_id": 31}]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=duplicate_connection
        ):
            duplicate = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={"csrf_token": "test-csrf-token", "details": "Another report"},
            )
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(len(duplicate_connection.statements), 2)
        self.assertEqual(duplicate_connection.commits, 1)

        unauthorized_connection = ApplicationConnection(results=[None])
        with patch.object(
            workconnect, "get_db_connection", return_value=unauthorized_connection
        ):
            unauthorized = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={"csrf_token": "test-csrf-token", "details": "Needs review"},
            )
        self.assertEqual(unauthorized.status_code, 404)
        self.assertEqual(unauthorized_connection.rollbacks, 1)

        invalid_state = dict(pending_application, work_status="in_progress")
        invalid_state_connection = ApplicationConnection(results=[invalid_state])
        with patch.object(
            workconnect, "get_db_connection", return_value=invalid_state_connection
        ):
            invalid = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={"csrf_token": "test-csrf-token", "details": "Needs review"},
            )
        self.assertEqual(invalid.status_code, 302)
        self.assertEqual(len(invalid_state_connection.statements), 1)
        self.assertEqual(invalid_state_connection.rollbacks, 1)

        with patch.object(workconnect, "get_db_connection") as get_connection:
            empty_reason = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={"csrf_token": "test-csrf-token", "details": "   "},
            )
            long_reason = self.client.post(
                "/employer/jobs/7/applications/31/report-problem",
                data={
                    "csrf_token": "test-csrf-token",
                    "details": "x" * (workconnect.MAX_COMPLETION_PROBLEM_LENGTH + 1),
                },
            )
        self.assertEqual(empty_reason.status_code, 302)
        self.assertEqual(long_reason.status_code, 302)
        get_connection.assert_not_called()

    def test_arrival_code_refresh_rejects_non_hired_workers_and_bad_csrf(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(results=[None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            not_hired = self.client.post(
                "/jobs/7/arrival", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(not_hired.status_code, 404)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(len(connection.statements), 1)

        with patch.object(workconnect, "get_db_connection") as get_connection:
            bad_csrf = self.client.post("/jobs/7/arrival", data={"csrf_token": "bad"})
        self.assertEqual(bad_csrf.status_code, 400)
        get_connection.assert_not_called()

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            wrong_role = self.client.post(
                "/jobs/7/arrival", data={"csrf_token": "test-csrf-token"}
            )
        self.assertEqual(wrong_role.status_code, 403)
        get_connection.assert_not_called()

    def test_worker_hired_jobs_displays_hired_records_and_actions(self):
        self._set_session("worker", 12)
        hired_at = datetime(2026, 12, 2, 14, 30)
        hired_job = {
            "application_id": 31,
            "job_id": 7,
            "title": "Painter",
            "daily_wage": 700,
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "hired_at": hired_at,
            "status": "hired",
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "work_status": "completion_pending_verification",
            "work_started_at": datetime(2026, 12, 3, 10, 20),
            "completion_requested_at": datetime(2026, 12, 3, 18, 30),
            "work_verified_at": None,
            "latest_worker_notification_type": "completion_problem_reported",
            "latest_worker_notification_at": datetime(2026, 12, 3, 18, 35),
            "completion_problem_details": "Please review the unfinished cabinet doors.",
            "completion_problem_reported_at": datetime(2026, 12, 3, 18, 35),
            "employer": "Greenfield Homes",
            "employer_email": "employer@example.test",
            "unread_count": 2,
        }
        connection = ApplicationConnection(results=[[hired_job]])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/hired-jobs")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Painter", response.data)
        self.assertIn(b"Greenfield Homes", response.data)
        self.assertIn(b"\xe2\x82\xb9700.00 / day", response.data)
        self.assertIn(b"Dec 02, 2026", response.data)
        self.assertIn(b"9 AM\xe2\x80\x935 PM", response.data)
        self.assertIn(b"Greenfield", response.data)
        self.assertIn(b"Hired", response.data)
        self.assertIn(b"Job arrival check-in:", response.data)
        self.assertIn(b"Legacy arrival (not check-in verified)", response.data)
        self.assertIn(b"Completion Pending Verification", response.data)
        self.assertIn(b"Completion submitted Dec 03, 2026 at 06:30 PM", response.data)
        self.assertIn(b"Your employer reported a problem with your completion request.", response.data)
        self.assertIn(b"Please review the unfinished cabinet doors.", response.data)
        self.assertIn(b"View Details", response.data)
        self.assertIn(b"mailto:employer@example.test", response.data)
        self.assertIn(b"View Map", response.data)
        self.assertIn(b"data-google-navigation", response.data)
        self.assertIn(b"Chat Employer", response.data)
        self.assertIn(b"2 unread", response.data)
        self.assertIn(b"Call Employer", response.data)
        self.assertIn(b"data-employer-contact-url", response.data)
        self.assertNotIn(b"+14155550123", response.data)
        statement, parameters = connection.statements[0]
        self.assertIn("a.status = 'hired'", statement)
        self.assertIn("a.worker_user_id = %s", statement)
        self.assertEqual(parameters, (12,))

        hired_notice = dict(
            hired_job,
            hired_at=hired_at,
            latest_worker_notification_type="hired",
            completion_problem_details=None,
        )
        notification_connection = ApplicationConnection(results=[[hired_notice]])
        with patch.object(
            workconnect, "get_db_connection", return_value=notification_connection
        ):
            notification_response = self.client.get("/worker/hired-jobs")
        self.assertEqual(notification_response.status_code, 200)
        self.assertIn(b"You have been hired for this job.", notification_response.data)

    def test_worker_hired_jobs_shows_empty_state(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(results=[[]])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/hired-jobs")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No hired jobs yet", response.data)
        self.assertIn(b"Explore available jobs", response.data)

    def test_worker_hired_jobs_allows_confirmation_of_marked_cash_payment(self):
        self._set_session("worker", 12)
        hired_job = {
            "application_id": 31,
            "job_id": 7,
            "title": "Painter",
            "daily_wage": Decimal("700.00"),
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "hired_at": datetime(2026, 12, 2, 14, 30),
            "status": "hired",
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 0),
            "work_status": "completed",
            "work_started_at": datetime(2026, 12, 3, 10, 20),
            "completion_requested_at": datetime(2026, 12, 3, 18, 30),
            "work_verified_at": datetime(2026, 12, 3, 19, 0),
            "employer": "Greenfield Homes",
            "employer_email": "employer@example.test",
            "unread_count": 0,
            "payment_id": 88,
            "payment_amount": Decimal("825.50"),
            "payment_method": "cash",
            "payment_status": "awaiting_worker_confirmation",
            "transaction_id": "WC-CASH-88",
            "gateway_order_id": None,
            "paid_at": None,
            "employer_marked_paid_at": datetime(2026, 12, 3, 19, 15),
        }
        connection = ApplicationConnection(results=[[hired_job]])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/hired-jobs")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Awaiting worker confirmation", response.data)
        self.assertIn(b"\xe2\x82\xb9825.50", response.data)
        self.assertIn(b"WC-CASH-88", response.data)
        self.assertIn(b"Confirm Cash Received", response.data)
        self.assertIn(b"/jobs/7/applications/31/payments/cash/confirm", response.data)

    def test_hired_jobs_page_requires_worker_role(self):
        response = self.client.get("/worker/hired-jobs")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/login"))

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            forbidden = self.client.get("/worker/hired-jobs")

        self.assertEqual(forbidden.status_code, 403)
        get_connection.assert_not_called()

    def test_hired_chat_page_is_limited_to_the_hired_worker_or_employer(self):
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        self._set_session("worker", 12)
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[context]),
        ):
            worker_page = self.client.get("/jobs/7/applications/31/chat")
        self.assertEqual(worker_page.status_code, 200)
        self.assertIn(b"Chat with Greenfield Homes", worker_page.data)
        self.assertIn(b"data-chat-room", worker_page.data)

        self._set_session("employer", 20)
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[context]),
        ):
            employer_page = self.client.get("/jobs/7/applications/31/chat")
        self.assertEqual(employer_page.status_code, 200)
        self.assertIn(b"Chat with Asha Kumar", employer_page.data)

        self._set_session("worker", 13)
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[context]),
        ):
            forbidden = self.client.get("/jobs/7/applications/31/chat")
        self.assertEqual(forbidden.status_code, 404)

    def test_only_the_hired_worker_can_get_verified_employer_phone(self):
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        self._set_session("worker", 12)
        connection = ApplicationConnection(
            results=[context, {"phone_number": "+14155550123"}]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get(
                "/jobs/7/applications/31/employer-contact"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"phone_number": "+14155550123", "verified": True},
        )
        self.assertIn("phone_verified_at IS NOT NULL", connection.statements[1][0])
        self.assertEqual(connection.statements[1][1], (20,))
        self.assertEqual(response.headers["Cache-Control"], "no-store")

        self._set_session("worker", 13)
        forbidden_connection = ApplicationConnection(results=[context])
        with patch.object(
            workconnect, "get_db_connection", return_value=forbidden_connection
        ):
            forbidden = self.client.get(
                "/jobs/7/applications/31/employer-contact"
            )
        self.assertEqual(forbidden.status_code, 404)
        self.assertEqual(len(forbidden_connection.statements), 1)

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            employer_response = self.client.get(
                "/jobs/7/applications/31/employer-contact"
            )
        self.assertEqual(employer_response.status_code, 403)
        get_connection.assert_not_called()

    def test_missing_verified_employer_phone_is_reported_without_number(self):
        self._set_session("worker", 12)
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        connection = ApplicationConnection(results=[context, None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get(
                "/jobs/7/applications/31/employer-contact"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(), {"phone_number": None, "verified": False}
        )

    def test_job_location_is_visible_only_to_owner_or_hired_worker(self):
        job = {
            "job_id": 7,
            "employer_user_id": 20,
            "title": "Painter",
            "location": "Greenfield",
            "work_address": "12 Garden Street, Greenfield",
            "latitude": Decimal("12.9716000"),
            "longitude": Decimal("77.5946000"),
        }
        self._set_session("worker", 12)
        worker_connection = ApplicationConnection(
            results=[job, {"application_id": 31}]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=worker_connection
        ):
            location = self.client.get(
                "/jobs/7/location/details?application_id=31"
            )
        self.assertEqual(location.status_code, 200)
        self.assertEqual(
            location.get_json(),
            {
                "available": True,
                "destination": "12.9716000,77.5946000",
                "work_address": "12 Garden Street, Greenfield",
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
        )
        self.assertEqual(location.headers["Cache-Control"], "private, no-store")

        self._set_session("worker", 13)
        unauthorized_connection = ApplicationConnection(
            results=[job, None]
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=unauthorized_connection,
        ):
            unauthorized = self.client.get(
                "/jobs/7/location/details?application_id=31"
            )
        self.assertEqual(unauthorized.status_code, 404)

        self._set_session("employer", 21)
        other_employer_connection = ApplicationConnection(results=[job])
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=other_employer_connection,
        ):
            other_employer = self.client.get("/jobs/7/location/details")
        self.assertEqual(other_employer.status_code, 404)

    def test_job_location_navigation_uses_general_location_as_fallback(self):
        self._set_session("employer", 20)
        job = {
            "job_id": 7,
            "employer_user_id": 20,
            "title": "Painter",
            "location": "Greenfield",
            "work_address": None,
            "latitude": None,
            "longitude": None,
        }
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[job]),
        ):
            page = self.client.get("/jobs/7/location")

        self.assertEqual(page.status_code, 200)
        self.assertIn(b"destination=Greenfield", page.data)
        self.assertIn(b"Showing the general job location", page.data)
        self.assertIn(b"Open Google Maps navigation", page.data)

        job["work_address"] = " 12 Garden Street, Greenfield "
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[job]),
        ):
            page_with_address = self.client.get("/jobs/7/location")

        self.assertEqual(page_with_address.status_code, 200)
        self.assertIn(
            b"destination=12%20Garden%20Street%2C%20Greenfield",
            page_with_address.data,
        )

        job["work_address"] = None
        job["location"] = " "
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=ApplicationConnection(results=[job]),
        ):
            page_without_destination = self.client.get("/jobs/7/location")

        self.assertEqual(page_without_destination.status_code, 200)
        self.assertNotIn(b"Open Google Maps navigation", page_without_destination.data)
        self.assertIn(b"No work location has been added", page_without_destination.data)

    def test_hired_job_location_details_returns_general_location_destination(self):
        self._set_session("worker", 12)
        job = {
            "job_id": 7,
            "employer_user_id": 20,
            "title": "Painter",
            "location": "Greenfield",
            "work_address": None,
            "latitude": None,
            "longitude": None,
        }
        connection = ApplicationConnection(results=[job, {"application_id": 31}])
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.get(
                "/jobs/7/location/details?application_id=31"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "available": True,
                "destination": "Greenfield",
                "work_address": None,
                "latitude": None,
                "longitude": None,
            },
        )

    def test_location_map_page_keeps_google_key_server_side(self):
        self._set_session("employer", 20)
        job = {
            "job_id": 7,
            "employer_user_id": 20,
            "title": "Painter",
            "location": "Greenfield",
            "work_address": "12 Garden Street, Greenfield",
            "latitude": Decimal("12.9716"),
            "longitude": Decimal("77.5946"),
        }
        connection = ApplicationConnection(results=[job])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            page = self.client.get("/jobs/7/location")

        self.assertEqual(page.status_code, 200)
        self.assertIn(b"12 Garden Street, Greenfield", page.data)
        self.assertIn(b"Open Google Maps navigation", page.data)
        self.assertIn(b"data-job-map", page.data)
        self.assertIn(b"data-route-estimate", page.data)
        self.assertNotIn(b"GOOGLE_MAPS_API_KEY", page.data)
        self.assertNotIn(b"test-api-secret", page.data)

        with patch.object(
            workconnect, "get_db_connection", return_value=ApplicationConnection([job])
        ), patch.object(
            workconnect, "_google_maps_api_key", return_value="test-api-secret"
        ), patch.object(
            workconnect, "_google_static_map", return_value=b"map-image-bytes"
        ):
            map_image = self.client.get("/jobs/7/location/map")
        self.assertEqual(map_image.status_code, 200)
        self.assertEqual(map_image.mimetype, "image/png")
        self.assertEqual(map_image.data, b"map-image-bytes")
        self.assertEqual(map_image.headers["Cache-Control"], "private, no-store")

    def test_travel_estimate_uses_validated_device_coordinates(self):
        self._set_session("worker", 12)
        job = {
            "job_id": 7,
            "employer_user_id": 20,
            "title": "Painter",
            "location": "Greenfield",
            "work_address": "12 Garden Street, Greenfield",
            "latitude": Decimal("12.9716"),
            "longitude": Decimal("77.5946"),
        }
        connection = ApplicationConnection(
            results=[job, {"application_id": 31}]
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ), patch.object(
            workconnect, "_google_maps_api_key", return_value="test-api-secret"
        ), patch.object(
            workconnect,
            "_google_route_estimate",
            return_value={"distance": "5.2 km", "travel_time": "18 min"},
        ) as estimate_route:
            response = self.client.post(
                "/jobs/7/location/estimate?application_id=31",
                data={
                    "csrf_token": "test-csrf-token",
                    "origin_latitude": "37.7749",
                    "origin_longitude": "-122.4194",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"distance": "5.2 km", "travel_time": "18 min"},
        )
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        estimate_route.assert_called_once_with(
            "test-api-secret",
            (Decimal("37.7749"), Decimal("-122.4194")),
            (Decimal("12.9716"), Decimal("77.5946")),
        )

    def test_travel_estimate_rejects_bad_coordinates_before_database_access(self):
        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/jobs/7/location/estimate?application_id=31",
                data={
                    "csrf_token": "test-csrf-token",
                    "origin_latitude": "91",
                    "origin_longitude": "20",
                },
            )
        self.assertEqual(response.status_code, 400)
        get_connection.assert_not_called()

    def test_employer_phone_verification_sends_code_after_validation(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "phone_number": None,
                    "phone_verified_at": None,
                    "rate_limited": 0,
                }
            ],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "_twilio_verify_settings", return_value=("AC", "token", "VA")
        ), patch.object(
            workconnect, "_start_phone_verification"
        ) as send_code, patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/profile/phone/send-code",
                data={
                    "csrf_token": "test-csrf-token",
                    "phone_number": "+1 (415) 555-0123",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            connection.statements[1][1], ("+14155550123", 20)
        )
        send_code.assert_called_once_with("+14155550123")
        self.assertEqual(connection.commits, 1)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("success", "A verification code was sent to your phone."),
                browser_session["_flashes"],
            )

    def test_phone_verification_reports_missing_twilio_configuration(self):
        self._set_session("employer", 20)
        requests = (
            (
                "/employer/profile/phone/send-code",
                {"phone_number": "+14155550123"},
            ),
            (
                "/employer/profile/phone/verify",
                {"verification_code": "123456"},
            ),
        )
        for endpoint, form_data in requests:
            with self.subTest(endpoint=endpoint):
                with patch.object(
                    workconnect,
                    "_twilio_verify_settings",
                    side_effect=workconnect.PhoneVerificationConfigurationError(),
                ), patch.object(workconnect, "get_db_connection") as get_connection:
                    response = self.client.post(
                        endpoint,
                        data={"csrf_token": "test-csrf-token", **form_data},
                    )

                self.assertEqual(response.status_code, 302)
                get_connection.assert_not_called()
                with self.client.session_transaction() as browser_session:
                    self.assertIn(
                        (
                            "error",
                            workconnect.PHONE_VERIFICATION_CONFIGURATION_MESSAGE,
                        ),
                        browser_session["_flashes"],
                    )

    def test_twilio_verify_uses_sms_create_and_approval_check_endpoints(self):
        account_sid = "AC" + "a" * 32
        service_sid = "VA" + "b" * 32
        account_token = "test-account-token"

        def response_with(payload):
            response = Mock()
            response.read.return_value = payload
            context_manager = MagicMock()
            context_manager.__enter__.return_value = response
            return context_manager

        with patch.dict(
            os.environ,
            {
                "TWILIO_ACCOUNT_SID": account_sid,
                "TWILIO_AUTH_TOKEN": account_token,
                "TWILIO_VERIFY_SERVICE_SID": service_sid,
            },
        ), patch.object(
            workconnect,
            "urlopen",
            side_effect=[
                response_with(b'{"status":"pending"}'),
                response_with(b'{"status":"approved"}'),
            ],
        ) as send_request:
            workconnect._start_phone_verification("+14155550123")
            self.assertTrue(
                workconnect._check_phone_verification("+14155550123", "123456")
            )

        start_request = send_request.call_args_list[0].args[0]
        check_request = send_request.call_args_list[1].args[0]
        self.assertEqual(
            start_request.full_url,
            f"https://verify.twilio.com/v2/Services/{service_sid}/Verifications",
        )
        self.assertEqual(
            parse_qs(start_request.data.decode("ascii")),
            {"To": ["+14155550123"], "Channel": ["sms"]},
        )
        self.assertEqual(
            check_request.full_url,
            f"https://verify.twilio.com/v2/Services/{service_sid}/VerificationCheck",
        )
        self.assertEqual(
            parse_qs(check_request.data.decode("ascii")),
            {"To": ["+14155550123"], "Code": ["123456"]},
        )

    def test_employer_phone_verification_rejects_bad_number_and_rate_limits(self):
        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            invalid = self.client.post(
                "/employer/profile/phone/send-code",
                data={
                    "csrf_token": "test-csrf-token",
                    "phone_number": "555-0123",
                },
            )
        self.assertEqual(invalid.status_code, 302)
        get_connection.assert_not_called()

        connection = ApplicationConnection(
            results=[
                {
                    "phone_number": None,
                    "phone_verified_at": None,
                    "rate_limited": 1,
                }
            ]
        )
        with patch.object(
            workconnect, "_twilio_verify_settings", return_value=("AC", "token", "VA")
        ), patch.object(
            workconnect, "_start_phone_verification"
        ) as send_code, patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            rate_limited = self.client.post(
                "/employer/profile/phone/send-code",
                data={
                    "csrf_token": "test-csrf-token",
                    "phone_number": "+14155550123",
                },
            )
        self.assertEqual(rate_limited.status_code, 302)
        self.assertEqual(len(connection.statements), 1)
        send_code.assert_not_called()

    def test_employer_phone_is_marked_verified_only_after_approved_code(self):
        self._set_session("employer", 20)
        phone_number = "+14155550123"
        connection = ApplicationConnection(
            results=[{"phone_number": phone_number}], rowcounts=[1]
        )
        with patch.object(
            workconnect, "_twilio_verify_settings", return_value=("AC", "token", "VA")
        ), patch.object(
            workconnect, "_check_phone_verification", return_value=True
        ) as check_code, patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/profile/phone/verify",
                data={
                    "csrf_token": "test-csrf-token",
                    "verification_code": "123456",
                },
            )

        self.assertEqual(response.status_code, 302)
        check_code.assert_called_once_with(phone_number, "123456")
        self.assertIn("SET phone_verified_at = CURRENT_TIMESTAMP", connection.statements[1][0])
        self.assertEqual(connection.statements[1][1], (20, phone_number))
        self.assertEqual(connection.commits, 1)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("success", "Your phone number is verified."),
                browser_session["_flashes"],
            )

        invalid_connection = ApplicationConnection(
            results=[{"phone_number": phone_number}], rowcounts=[1]
        )
        with patch.object(
            workconnect, "_twilio_verify_settings", return_value=("AC", "token", "VA")
        ), patch.object(
            workconnect, "_check_phone_verification", return_value=False
        ), patch.object(
            workconnect, "get_db_connection", return_value=invalid_connection
        ):
            invalid_code = self.client.post(
                "/employer/profile/phone/verify",
                data={
                    "csrf_token": "test-csrf-token",
                    "verification_code": "123456",
                },
            )
        self.assertEqual(invalid_code.status_code, 302)
        self.assertEqual(len(invalid_connection.statements), 1)
        self.assertEqual(invalid_connection.commits, 0)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                ("error", "That verification code is invalid or expired."),
                browser_session["_flashes"],
            )

    def test_chat_api_returns_persisted_messages_and_marks_them_read(self):
        self._set_session("worker", 12)
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        message = {
            "id": "41",
            "sender_id": "20",
            "body": "The job starts tomorrow.",
            "created_at": "Dec 02, 2026 02:30 PM",
        }
        connection = ApplicationConnection(
            results=[context, [message], {"unread_count": 0}]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get(
                "/jobs/7/applications/31/messages?after_id=40"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["messages"], [message])
        self.assertEqual(response.get_json()["unread_count"], 0)
        self.assertEqual(connection.statements[1][1], (31, 40))
        self.assertIn("UPDATE chat_messages", connection.statements[2][0])
        self.assertEqual(connection.statements[2][1], (31, 12))
        self.assertEqual(connection.commits, 1)

    def test_chat_unread_count_is_for_the_authorized_recipient(self):
        self._set_session("employer", 20)
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        connection = ApplicationConnection(
            results=[context, {"unread_count": 3}]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get(
                "/jobs/7/applications/31/unread-count"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"unread_count": 3})
        self.assertEqual(connection.statements[1][1], (31, 20))

    def test_chat_message_send_uses_authorized_recipient_and_csrf(self):
        self._set_session("employer", 20)
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        message = {
            "id": "41",
            "sender_id": "20",
            "body": "Please arrive at 9 AM.",
            "created_at": "Dec 02, 2026 02:30 PM",
        }
        connection = ApplicationConnection(results=[context, message])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/applications/31/messages",
                data={
                    "csrf_token": "test-csrf-token",
                    "body": "  Please arrive at 9 AM.  ",
                },
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["message"], message)
        self.assertIn("FOR UPDATE", connection.statements[0][0])
        self.assertEqual(connection.statements[1][1], (31, 20, 12, "Please arrive at 9 AM."))
        self.assertEqual(connection.commits, 1)

    def test_chat_api_denies_nonparticipants_and_invalid_messages(self):
        context = {
            "application_id": 31,
            "worker_user_id": 12,
            "employer_user_id": 20,
            "title": "Painter",
            "worker_name": "Asha Kumar",
            "employer_name": "Greenfield Homes",
        }
        self._set_session("worker", 13)
        connection = ApplicationConnection(results=[context])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            forbidden = self.client.get("/jobs/7/applications/31/messages")
        self.assertEqual(forbidden.status_code, 404)
        self.assertEqual(len(connection.statements), 1)

        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            invalid_cursor = self.client.get(
                "/jobs/7/applications/31/messages?after_id=invalid"
            )
            bad_csrf = self.client.post(
                "/jobs/7/applications/31/messages",
                data={"csrf_token": "invalid", "body": "Hello"},
            )
            empty_message = self.client.post(
                "/jobs/7/applications/31/messages",
                data={"csrf_token": "test-csrf-token", "body": "   "},
            )
        self.assertEqual(invalid_cursor.status_code, 400)
        self.assertEqual(bad_csrf.status_code, 400)
        self.assertEqual(empty_message.status_code, 400)
        get_connection.assert_not_called()

    def test_duplicate_application_is_reported_without_second_insert(self):
        self._set_session("worker", 12)
        duplicate_error = mysql.connector.IntegrityError(
            errno=1062, msg="Duplicate application"
        )
        connection = ApplicationConnection(errors=[duplicate_error])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/apply", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/worker/dashboard"))
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.commits, 0)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(
                browser_session["_flashes"],
                [("info", "You have already applied for this job.")],
            )

    def test_worker_cannot_apply_when_job_is_closed_or_expired(self):
        self._set_session("worker", 12)
        connection = ApplicationConnection(rowcounts=[0])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/7/apply", data={"csrf_token": "test-csrf-token"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/jobs"))
        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(
                browser_session["_flashes"],
                [("error", "This job is no longer accepting applications.")],
            )

    def test_apply_requires_worker_role_and_csrf(self):
        response = self.client.post("/jobs/7/apply")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/login"))

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            forbidden = self.client.post(
                "/jobs/7/apply", data={"csrf_token": "test-csrf-token"}
            )
            bad_csrf = self.client.post("/jobs/7/apply", data={"csrf_token": "bad"})
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(bad_csrf.status_code, 403)
        get_connection.assert_not_called()

        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            bad_csrf = self.client.post("/jobs/7/apply", data={"csrf_token": "bad"})
        self.assertEqual(bad_csrf.status_code, 400)
        get_connection.assert_not_called()

    def test_employer_can_view_only_owned_job_applicants(self):
        self._set_session("employer", 20)
        applicant = {
            "id": 31,
            "worker_user_id": 12,
            "name": "Asha Kumar",
            "email": "asha@example.test",
            "location": "Greenfield",
            "skills": "Painting, Gardening",
            "profile_photo_path": "worker_profiles/" + ("d" * 32) + ".jpg",
            "verification_status": "verified",
            "applied_at": datetime(2026, 11, 29, 10, 30),
            "status": "pending",
        }
        connection = ApplicationConnection(
            results=[
                {"id": 7, "title": "Painter", "status": "active"},
                [applicant],
            ]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/jobs/7/applicants")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Asha Kumar", response.data)
        self.assertIn(b"asha@example.test", response.data)
        self.assertIn(b"/workers/12/photo", response.data)
        self.assertIn(b"Identity verified", response.data)
        self.assertIn(b"Shortlisted", response.data)
        self.assertIn(b"Save status", response.data)
        self.assertEqual(connection.statements[0][1], (7, 20))
        self.assertIn("employer_user_id = %s", connection.statements[0][0])
        self.assertEqual(connection.statements[1][1], (7, 20))
        self.assertIn("j.employer_user_id = %s", connection.statements[1][0])
        self.assertIn("wp.verification_status", connection.statements[1][0])

        not_owned_connection = ApplicationConnection(results=[None])
        with patch.object(
            workconnect, "get_db_connection", return_value=not_owned_connection
        ):
            not_owned = self.client.get("/employer/jobs/8/applicants")
        self.assertEqual(not_owned.status_code, 404)
        self.assertEqual(not_owned_connection.statements[0][1], (8, 20))

    def test_employer_sees_arrival_status_on_hired_applicant(self):
        self._set_session("employer", 20)
        applicant = {
            "id": 31,
            "name": "Asha Kumar",
            "email": "asha@example.test",
            "location": "Greenfield",
            "skills": "Painting",
            "applied_at": datetime(2026, 11, 29, 10, 30),
            "status": "hired",
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 15),
            "arrival_verified_at": datetime(2026, 12, 3, 10, 15),
            "work_status": "in_progress",
            "work_started_at": datetime(2026, 12, 3, 10, 20),
            "completion_requested_at": None,
            "unread_count": 0,
        }
        connection = ApplicationConnection(
            results=[
                {"id": 7, "title": "Painter", "status": "filled"},
                [applicant],
            ]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/jobs/7/applicants")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b"Job arrival check-in: <strong>Employer-verified check-in</strong>",
            response.data,
        )
        self.assertIn(b"Job attendance history", response.data)
        self.assertIn(b"Dec 03, 2026 at 10:15 AM", response.data)
        self.assertIn(b"Work status: <strong>In Progress</strong>", response.data)
        self.assertIn(b"Started Dec 03, 2026 at 10:20 AM", response.data)

    def test_employer_applicants_show_work_status_and_reported_problem(self):
        self._set_session("employer", 20)
        applicant = {
            "id": 31,
            "application_id": 31,
            "name": "Asha Kumar",
            "email": "asha@example.test",
            "status": "hired",
            "applied_at": datetime(2026, 12, 1, 8, 0),
            "arrival_status": "arrived",
            "arrived_at": datetime(2026, 12, 3, 10, 15),
            "work_status": "completed",
            "work_started_at": datetime(2026, 12, 3, 10, 20),
            "completion_requested_at": datetime(2026, 12, 3, 18, 30),
            "work_verified_at": datetime(2026, 12, 4, 9, 0),
            "verification_status": "verified",
            "completion_problem_details": "Please review the cabinet doors.",
            "completion_problem_reported_at": datetime(2026, 12, 3, 18, 35),
            "unread_count": 0,
        }
        connection = ApplicationConnection(
            results=[{"id": 7, "title": "Painter", "status": "filled"}, [applicant]]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/jobs/7/applicants")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Identity verification", response.data)
        self.assertIn(b"Identity verified", response.data)
        self.assertIn(b"Job arrival check-in:", response.data)
        self.assertIn(b"Not checked in", response.data)
        self.assertIn(b"data-arrival-verification-form", response.data)
        self.assertIn(b"Work status: <strong>Completed</strong>", response.data)
        self.assertIn(
            b"Work completion verified Dec 04, 2026 at 09:00 AM",
            response.data,
        )
        self.assertIn(b"Problem reported", response.data)
        self.assertIn(b"Please review the cabinet doors.", response.data)

    def test_employer_dashboard_shows_persistent_arrival_notifications(self):
        self._set_session("employer", 20)
        arrival_notification = {
            "application_id": 31,
            "created_at": datetime(2026, 12, 3, 10, 15),
            "event_at": datetime(2026, 12, 3, 10, 15),
            "notification_type": "worker_arrived",
            "job_id": 7,
            "job_title": "Painter",
            "worker_name": "Asha Kumar",
        }
        completion_notification = {
            "application_id": 31,
            "created_at": datetime(2026, 12, 3, 18, 30),
            "event_at": datetime(2026, 12, 3, 18, 30),
            "notification_type": "completion_requested",
            "job_id": 7,
            "job_title": "Painter",
            "worker_name": "Asha Kumar",
        }
        pending_verification = {
            "application_id": 32,
            "job_id": 8,
            "job_title": "Gardener",
            "description": "Prepare the garden beds.",
            "daily_wage": Decimal("800.00"),
            "working_hours": "8 AM–4 PM",
            "location": "Greenfield",
            "work_address": "5 Garden Road",
            "worker_name": "Ravi Kumar",
            "completion_requested_at": datetime(2026, 12, 3, 18, 30),
            "problem_details": None,
            "problem_reported_at": None,
        }
        reported_problem = dict(
            pending_verification,
            application_id=33,
            job_id=9,
            job_title="Cleaner",
            worker_name="Nina Patel",
            problem_details="Please recheck the kitchen cleaning.",
            problem_reported_at=datetime(2026, 12, 3, 19, 0),
        )
        completed_history = {
            "application_id": 30,
            "job_id": 6,
            "job_title": "Painter",
            "daily_wage": Decimal("700.00"),
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "worker_name": "Asha Kumar",
            "completion_requested_at": datetime(2026, 12, 2, 17, 0),
            "work_verified_at": datetime(2026, 12, 2, 18, 0),
            "payment_id": 44,
            "payment_amount": Decimal("700.00"),
            "payment_method": None,
            "payment_status": "due",
            "transaction_id": None,
            "gateway_order_id": None,
            "paid_at": None,
            "employer_marked_paid_at": None,
        }
        connection = ApplicationConnection(
            results=[
                {"name": "Greenfield Homes"},
                [],
                [completion_notification, arrival_notification],
                [pending_verification, reported_problem],
                [completed_history],
            ]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Recent notifications", response.data)
        self.assertIn(b"Asha Kumar", response.data)
        self.assertIn(b"has arrived for", response.data)
        self.assertIn(b"requested completion verification for", response.data)
        self.assertIn(b"/employer/jobs/7/applicants", response.data)
        self.assertIn(b"Pending work verification", response.data)
        self.assertIn(b"Ravi Kumar", response.data)
        self.assertIn(b"Gardener", response.data)
        self.assertIn(b"Dec 03, 2026 at 06:30 PM", response.data)
        self.assertIn(b"Verify Work Completed", response.data)
        self.assertIn(b"Report a Problem", response.data)
        self.assertIn(b"Please recheck the kitchen cleaning.", response.data)
        self.assertEqual(response.data.count(b"Report a Problem"), 1)
        self.assertIn(b"Completed work history", response.data)
        self.assertIn(
            b"Work completion verified Dec 02, 2026 at 06:00 PM",
            response.data,
        )
        self.assertIn(b"Mark Cash Paid", response.data)
        self.assertIn(b"Agreed amount (INR)", response.data)
        notification_query, parameters = connection.statements[2]
        self.assertIn("FROM arrival_notifications AS n", notification_query)
        self.assertIn("FROM completion_notifications AS n", notification_query)
        self.assertIn("n.employer_user_id = %s", notification_query)
        self.assertEqual(parameters, (20, 20))
        pending_query, pending_params = connection.statements[3]
        self.assertIn("a.work_status = 'completion_pending_verification'", pending_query)
        self.assertIn("j.employer_user_id = %s", pending_query)
        self.assertEqual(pending_params, (20,))
        history_query, history_params = connection.statements[4]
        self.assertIn("a.work_status = 'completed'", history_query)
        self.assertIn("j.employer_user_id = %s", history_query)
        self.assertIn("LEFT JOIN work_payments", history_query)
        self.assertEqual(history_params, (20, 20))

    def test_employer_updates_only_owned_applications_to_allowed_statuses(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "pending",
                    "work_status": "not_started",
                    "arrival_status": "not_arrived",
                    "job_title": "Painter",
                }
            ],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "shortlisted"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response.headers["Location"].endswith("/employer/jobs/7/applicants")
        )
        statement, parameters = connection.statements[1]
        self.assertIn("JOIN jobs AS j", statement)
        self.assertIn("j.employer_user_id = %s", statement)
        self.assertEqual(
            parameters,
            ("shortlisted", "shortlisted", "shortlisted", 31, 7, 20, "shortlisted"),
        )
        self.assertFalse(
            any(
                "INSERT INTO notifications" in statement
                or "FROM notifications AS" in statement
                for statement, _ in connection.statements
            )
        )
        self.assertEqual(connection.commits, 1)

        with patch.object(workconnect, "get_db_connection") as get_connection:
            invalid_status = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "accepted"},
            )
        self.assertEqual(invalid_status.status_code, 400)
        get_connection.assert_not_called()

    def test_hiring_creates_one_persistent_worker_notification(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "pending",
                    "work_status": "not_started",
                    "arrival_status": "not_arrived",
                    "job_title": "Painter",
                },
                {"worker_user_id": 12, "notification_id": None},
            ],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            hired = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "hired"},
            )

        self.assertEqual(hired.status_code, 302)
        notification_lookup = next(
            statement
            for statement in connection.statements
            if "LEFT JOIN worker_notifications AS n" in statement[0]
        )
        self.assertIn("n.notification_type = 'hired'", notification_lookup[0])
        notification_insert = next(
            statement
            for statement in connection.statements
            if statement[0].lstrip().startswith("INSERT INTO worker_notifications")
        )
        self.assertIn("'hired'", notification_insert[0])
        self.assertEqual(notification_insert[1], (31, 12))
        arrival_code_insert = next(
            statement
            for statement in connection.statements
            if statement[0].lstrip().startswith(
                "INSERT INTO job_arrival_verifications"
            )
        )
        self.assertEqual(arrival_code_insert[1][0], 31)
        self.assertEqual(len(arrival_code_insert[1][1]), 32)
        self.assertEqual(connection.commits, 1)

        duplicate_connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "hired",
                    "work_status": "not_started",
                    "arrival_status": "not_arrived",
                    "job_title": "Painter",
                },
                {"application_id": 31, "work_status": "not_started", "arrival_status": "not_arrived"},
                {"worker_user_id": 12, "notification_id": 87},
            ],
            rowcounts=[0],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=duplicate_connection
        ):
            repeated = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "hired"},
            )

        self.assertEqual(repeated.status_code, 302)
        self.assertFalse(
            any(
                statement.lstrip().startswith("INSERT INTO worker_notifications")
                for statement, _ in duplicate_connection.statements
            )
        )
        self.assertEqual(duplicate_connection.commits, 1)

    def test_rejecting_an_application_does_not_use_notification_storage(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "pending",
                    "work_status": "not_started",
                    "arrival_status": "not_arrived",
                    "job_title": "Painter",
                }
            ],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "rejected"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            any(
                "INSERT INTO notifications" in statement
                or "FROM notifications AS" in statement
                for statement, _ in connection.statements
            )
        )
        self.assertEqual(connection.commits, 1)
    def test_status_update_returns_404_for_another_employers_application(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(results=[None], rowcounts=[0])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "hired"},
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(connection.statements[0][1], (31, 7, 20))
        self.assertEqual(connection.commits, 0)

    def test_employer_cannot_unhire_worker_after_work_has_started(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "hired",
                    "work_status": "in_progress",
                    "arrival_status": "arrived",
                    "job_title": "Painter",
                },
                {"application_id": 31, "work_status": "in_progress", "arrival_status": "arrived"},
            ],
            rowcounts=[0],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "rejected"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.commits, 0)
        with self.client.session_transaction() as browser_session:
            self.assertIn(
                (
                    "error",
                    "This assignment cannot change status after worker arrival has been recorded.",
                ),
                browser_session["_flashes"],
            )

    def test_unchanged_application_status_is_still_a_successful_update(self):
        self._set_session("employer", 20)
        connection = ApplicationConnection(
            results=[
                {
                    "application_id": 31,
                    "worker_user_id": 12,
                    "status": "pending",
                    "work_status": "not_started",
                    "arrival_status": "not_arrived",
                    "job_title": "Painter",
                },
                {"application_id": 31, "work_status": "not_started", "arrival_status": "not_arrived"},
            ],
            rowcounts=[0],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/jobs/7/applicants/31/status",
                data={"csrf_token": "test-csrf-token", "status": "pending"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(connection.statements), 5)
        self.assertEqual(connection.commits, 1)


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from unittest.mock import patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class ReviewCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.statement = ""
        self.lastrowid = 87

    def execute(self, statement, params=None):
        self.statement = statement
        self.connection.statements.append((statement, params))
        if "SELECT a.application_id, a.worker_user_id" in statement:
            self.result = self.connection.application
        elif "SELECT review_id" in statement and "FROM job_reviews" in statement:
            self.result = self.connection.existing_review
        elif "SELECT COUNT(*) AS rating_count" in statement:
            self.result = self.connection.rating_summary
        elif "FROM users AS u" in statement and "worker_profiles AS wp" in statement:
            self.result = self.connection.worker_profile
        elif "FROM users AS u" in statement and "employer_profiles AS ep" in statement:
            self.result = self.connection.employer_profile
        else:
            self.result = None

    def fetchone(self):
        return self.result

    def fetchall(self):
        if "FROM applications AS a" in self.statement and "work_payments AS p" in self.statement:
            return self.connection.opportunities
        if (
            "FROM applications AS a" in self.statement
            and "a.work_status = 'completed'" in self.statement
        ):
            return self.connection.completed_jobs
        if "FROM job_reviews AS r" in self.statement:
            return self.connection.reviews
        return []

    def close(self):
        pass


class ReviewConnection:
    def __init__(
        self,
        application=None,
        existing_review=None,
        rating_summary=None,
        worker_profile=None,
        employer_profile=None,
        reviews=None,
        opportunities=None,
        completed_jobs=None,
    ):
        self.application = application
        self.existing_review = existing_review
        self.rating_summary = rating_summary or {
            "rating_count": 0,
            "average_rating": None,
        }
        self.worker_profile = worker_profile
        self.employer_profile = employer_profile
        self.reviews = reviews or []
        self.opportunities = opportunities or []
        self.completed_jobs = completed_jobs or []
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        return ReviewCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class JobReviewTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role, user_id):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["account_type"] = role
            browser_session["_csrf_token"] = "test-csrf-token"

    def _application(self, **overrides):
        application = {
            "application_id": 41,
            "worker_user_id": 21,
            "employer_user_id": 33,
            "application_status": "hired",
            "work_status": "completed",
            "payment_status": "completed",
        }
        application.update(overrides)
        return application

    def test_worker_can_review_employer_after_paid_completed_work(self):
        self._set_session("worker", 21)
        connection = ReviewConnection(application=self._application())

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/12/applications/41/reviews",
                data={
                    "csrf_token": "test-csrf-token",
                    "rating": "5",
                    "feedback": "Clear instructions and fair payment.",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/employers/33"))
        insert = next(
            statement
            for statement in connection.statements
            if statement[0].lstrip().startswith("INSERT INTO job_reviews")
        )
        self.assertEqual(
            insert[1], (41, 12, 21, 33, "worker", 5, "Clear instructions and fair payment.")
        )
        self.assertEqual(connection.commits, 1)

    def test_employer_can_review_hired_worker(self):
        self._set_session("employer", 33)
        connection = ReviewConnection(application=self._application())

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/12/applications/41/reviews",
                data={
                    "csrf_token": "test-csrf-token",
                    "rating": "4",
                    "feedback": "Reliable and careful work.",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/workers/21"))
        insert = next(
            statement
            for statement in connection.statements
            if statement[0].lstrip().startswith("INSERT INTO job_reviews")
        )
        self.assertEqual(insert[1][2:6], (33, 21, "employer", 4))

    def test_incomplete_or_unpaid_work_cannot_be_reviewed(self):
        self._set_session("worker", 21)
        cases = (
            self._application(work_status="completion_pending_verification"),
            self._application(payment_status="awaiting_worker_confirmation"),
        )
        for application in cases:
            with self.subTest(application=application):
                connection = ReviewConnection(application=application)
                with patch.object(
                    workconnect, "get_db_connection", return_value=connection
                ):
                    response = self.client.post(
                        "/jobs/12/applications/41/reviews",
                        data={
                            "csrf_token": "test-csrf-token",
                            "rating": "5",
                            "feedback": "Not eligible.",
                        },
                    )

                self.assertEqual(response.status_code, 302)
                self.assertFalse(
                    any(
                        statement.lstrip().startswith("INSERT INTO job_reviews")
                        for statement, _ in connection.statements
                    )
                )
                self.assertEqual(connection.commits, 1)

    def test_invalid_rating_and_duplicate_review_are_rejected(self):
        self._set_session("worker", 21)
        invalid_connection = ReviewConnection(application=self._application())
        with patch.object(
            workconnect, "get_db_connection", return_value=invalid_connection
        ):
            invalid = self.client.post(
                "/jobs/12/applications/41/reviews",
                data={
                    "csrf_token": "test-csrf-token",
                    "rating": "6",
                    "feedback": "Out of range.",
                },
            )
        self.assertEqual(invalid.status_code, 302)
        self.assertFalse(
            any(
                statement.lstrip().startswith("INSERT INTO job_reviews")
                for statement, _ in invalid_connection.statements
            )
        )

        duplicate_connection = ReviewConnection(
            application=self._application(), existing_review={"review_id": 9}
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=duplicate_connection
        ):
            duplicate = self.client.post(
                "/jobs/12/applications/41/reviews",
                data={
                    "csrf_token": "test-csrf-token",
                    "rating": "5",
                    "feedback": "A second review.",
                },
            )
        self.assertEqual(duplicate.status_code, 302)
        self.assertFalse(
            any(
                statement.lstrip().startswith("INSERT INTO job_reviews")
                for statement, _ in duplicate_connection.statements
            )
        )

    def test_written_feedback_is_required_and_length_limited(self):
        self._set_session("worker", 21)
        for feedback in ("   ", "x" * 2001):
            with self.subTest(feedback_length=len(feedback)):
                connection = ReviewConnection(application=self._application())
                with patch.object(
                    workconnect, "get_db_connection", return_value=connection
                ):
                    response = self.client.post(
                        "/jobs/12/applications/41/reviews",
                        data={
                            "csrf_token": "test-csrf-token",
                            "rating": "5",
                            "feedback": feedback,
                        },
                    )

                self.assertEqual(response.status_code, 302)
                self.assertFalse(
                    any(
                        statement.lstrip().startswith("INSERT INTO job_reviews")
                        for statement, _ in connection.statements
                    )
                )

    def test_nonparticipant_cannot_review_application(self):
        self._set_session("worker", 88)
        connection = ReviewConnection(application=self._application())

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/jobs/12/applications/41/reviews",
                data={
                    "csrf_token": "test-csrf-token",
                    "rating": "5",
                    "feedback": "Unauthorized.",
                },
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(connection.rollbacks, 1)
        self.assertFalse(
            any(
                statement.lstrip().startswith("INSERT INTO job_reviews")
                for statement, _ in connection.statements
            )
        )

    def test_profile_shows_aggregate_and_reviews_only_to_signed_in_users(self):
        anonymous = self.client.get("/workers/21")
        self.assertEqual(anonymous.status_code, 302)
        self.assertTrue(anonymous.headers["Location"].endswith("/login"))

        self._set_session("employer", 33)
        connection = ReviewConnection(
            worker_profile={
                "user_id": 21,
                "name": "Asha Worker",
                "location": "Greenfield",
                "skills": "Painting, Gardening",
                "experience_years": 5,
                "contact_email": None,
                "verification_status": "verified",
            },
            rating_summary={"rating_count": 2, "average_rating": 4.5},
            reviews=[
                {
                    "reviewer_name": "Greenfield Homes",
                    "rating": 5,
                    "feedback": "Excellent work.",
                    "job_title": "Painter",
                    "created_at": None,
                    "created_at_label": "Jun 10, 2025",
                }
            ],
            opportunities=[
                {
                    "application_id": 41,
                    "job_id": 12,
                    "job_title": "Painter",
                }
            ],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/workers/21")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"4.5 / 5", response.data)
        self.assertIn(b"Excellent work.", response.data)
        self.assertIn(b"Greenfield Homes", response.data)
        self.assertIn(b"Submit review", response.data)
        self.assertIn(b"/jobs/12/applications/41/reviews", response.data)
        self.assertNotIn(b"@example.com", response.data)
        self.assertIn(b"5 years of experience", response.data)
        self.assertIn(b"Contact details are private", response.data)
        self.assertIn(b"Identity verified", response.data)

    def test_worker_public_profile_respects_email_visibility_and_shows_completed_jobs(self):
        self._set_session("employer", 33)
        connection = ReviewConnection(
            worker_profile={
                "user_id": 21,
                "name": "Asha Worker",
                "location": "Greenfield",
                "skills": "Painting",
                "experience_years": 4,
                "contact_email": "asha@example.test",
                "verification_status": "not_verified",
            },
            completed_jobs=[
                {
                    "job_id": 44,
                    "title": "Painter",
                    "location": "Greenfield",
                    "work_status": "completed",
                    "work_started_at": None,
                    "work_verified_at": None,
                }
            ],
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/workers/21")

        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertIn(b"mailto:asha@example.test", response.data)
        self.assertIn(b"4 years of experience", response.data)
        self.assertIn(b"Completed jobs", response.data)
        self.assertIn(b"Painter", response.data)
        public_query = connection.statements[0][0]
        self.assertIn("CASE WHEN wp.contact_visible = TRUE THEN u.email", public_query)
        self.assertIn("a.work_status = 'completed'", connection.statements[-1][0])

import os
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class JobCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.rowcount = 1

    def execute(self, statement, params=None):
        self.connection.statements.append((statement, params))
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


class JobConnection:
    def __init__(self, results=None, rowcounts=None):
        self.results = list(results or [])
        self.rowcounts = list(rowcounts or [])
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        return JobCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class JobRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _employer_session(self):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 27
            browser_session["account_type"] = "employer"

    def _csrf_token(self, path="/employer/jobs/new"):
        self.client.get(path)
        with self.client.session_transaction() as browser_session:
            return browser_session["_csrf_token"]

    def _valid_job_form(self, csrf):
        return {
            "csrf_token": csrf,
            "title": "Community garden helper",
            "category": "Gardening",
            "description": "Help prepare and maintain a neighbourhood garden.",
            "required_skills": "Gardening, teamwork",
            "daily_wage": "850.50",
            "working_hours": "8 AM–4 PM",
            "location": "Greenfield",
            "deadline": (date.today() + timedelta(days=7)).isoformat(),
            "work_address": "12 Garden Street, Greenfield",
            "latitude": "12.9716",
            "longitude": "77.5946",
        }

    def test_public_job_search_uses_filters_and_maps_display_fields(self):
        connection = JobConnection(
            results=[
                {"total": 1},
                [
                    {
                        "id": 8,
                        "title": "Painter",
                        "category": "Home repair",
                        "employer": "Greenfield Homes",
                        "daily_wage": Decimal("700.00"),
                        "working_hours": "9 AM–5 PM",
                        "location": "Greenfield",
                    }
                ],
                [],
            ]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/jobs?q=painter&location=Greenfield")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Painter", response.data)
        self.assertIn(b"700.00 / day", response.data)
        self.assertIn(b"Showing 1\xe2\x80\x931 of 1", response.data)
        statement, parameters = connection.statements[1]
        self.assertIn("j.title LIKE %s OR j.description LIKE %s", statement)
        self.assertIn("j.location LIKE %s", statement)
        self.assertIn("j.status = 'active'", statement)
        self.assertEqual(
            parameters,
            ("%painter%", "%painter%", "%painter%", "%Greenfield%", 8, 0),
        )

    def test_public_job_search_keeps_untrusted_keywords_in_sql_parameters(self):
        search_term = "' OR 1=1 --"
        connection = JobConnection(results=[{"total": 0}, [], []])

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/jobs", query_string={"q": search_term})

        self.assertEqual(response.status_code, 200)
        statement, parameters = connection.statements[1]
        self.assertNotIn(search_term, statement)
        self.assertEqual(parameters, (f"%{search_term}%",) * 3 + (8, 0))

    def test_public_job_search_filters_by_database_category(self):
        connection = JobConnection(
            results=[
                {"total": 1},
                [{
                    "id": 12,
                    "title": "Garden assistant",
                    "category": "Gardening",
                    "employer": "Greenfield Homes",
                    "daily_wage": Decimal("800.00"),
                    "working_hours": "9 AM–5 PM",
                    "location": "Greenfield",
                    "description": "Help care for local gardens.",
                }],
                [{"category": "Construction"}, {"category": "Gardening"}],
            ]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/jobs", query_string={"category": "Gardening"})

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Find Your Next Opportunity", response.data)
        self.assertIn(b"Garden assistant", response.data)
        self.assertIn(b"Greenfield", response.data)
        self.assertIn(b"800.00 / day", response.data)
        self.assertIn(b"Help care for local gardens.", response.data)
        self.assertIn(b'name="category"', response.data)
        self.assertIn(b"Apply Now", response.data)
        self.assertIn(b'href="/jobs/12"', response.data)
        self.assertIn(b'value="Gardening" selected', response.data)
        statement, parameters = connection.statements[1]
        self.assertIn("j.category = %s", statement)
        self.assertEqual(parameters, ("Gardening", 8, 0))
        self.assertIn("SELECT DISTINCT j.category", connection.statements[2][0])

    def test_public_job_search_paginates_and_preserves_filters(self):
        connection = JobConnection(
            results=[
                {"total": 10},
                [{
                    "id": 2,
                    "title": "Garden assistant",
                    "category": "Gardening",
                    "employer": "Greenfield Homes",
                    "daily_wage": Decimal("800.00"),
                    "working_hours": "9 AM–5 PM",
                    "location": "Greenfield",
                }],
                [{"category": "Gardening"}],
            ]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get(
                "/jobs",
                query_string={"q": "garden", "category": "Gardening", "page": 2},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Showing 9\xe2\x80\x9310 of 10", response.data)
        self.assertIn(b"Page 2 of 2", response.data)
        self.assertIn(b'href="/jobs?q=garden&amp;category=Gardening&amp;page=1"', response.data)
        self.assertEqual(
            connection.statements[1][1],
            ("%garden%", "%garden%", "%garden%", "Gardening", 8, 8),
        )

    def test_public_job_search_rejects_invalid_page_numbers(self):
        for page in ("0", "-1", "not-a-number"):
            with self.subTest(page=page):
                with patch.object(workconnect, "get_db_connection") as get_connection:
                    response = self.client.get("/jobs", query_string={"page": page})
                self.assertEqual(response.status_code, 400)
                self.assertIn(b"Page number must be a positive integer", response.data)
                get_connection.assert_not_called()

    def test_job_detail_renders_and_missing_job_returns_404(self):
        job = {
            "id": 8,
            "title": "Painter",
            "category": "Home repair",
            "employer": "Greenfield Homes",
            "daily_wage": Decimal("700.00"),
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "description": "Paint interior rooms and help prepare surfaces.",
            "status": "active",
            "is_open": True,
            "application_id": None,
            "application_status": None,
        }
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=JobConnection(results=[job]),
        ):
            response = self.client.get("/jobs/8")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Paint interior rooms", response.data)
        self.assertIn(b"Log in to apply", response.data)

        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=JobConnection(results=[None]),
        ):
            missing = self.client.get("/jobs/999")
        self.assertEqual(missing.status_code, 404)

    def test_job_creation_validates_before_database_and_inserts_valid_data(self):
        self._employer_session()
        form_page = self.client.get("/employer/jobs/new")
        self.assertEqual(form_page.status_code, 200)
        self.assertIn(b"Find the Right Talent", form_page.data)
        self.assertIn(b"Complete work address", form_page.data)
        self.assertIn(b'name="work_address"', form_page.data)
        self.assertIn(b'id="application-deadline"', form_page.data)
        self.assertNotIn(b"Use My Current Location", form_page.data)
        self.assertNotIn(b"Site settings", form_page.data)
        self.assertNotIn(b"work-address-help", form_page.data)
        csrf = self._csrf_token()

        invalid_forms = (
            ("daily_wage", "0"),
            ("description", "Too short"),
            ("working_hours", "H" * 81),
            ("location", "L" * 151),
            ("work_address", "   "),
            ("deadline", (date.today() - timedelta(days=1)).isoformat()),
            ("latitude", "91"),
            ("longitude", "-181"),
            ("latitude", "12.12345678"),
            ("longitude", ""),
        )
        for field, value in invalid_forms:
            form_data = self._valid_job_form(csrf)
            form_data[field] = value
            with patch.object(workconnect, "get_db_connection") as get_connection:
                invalid = self.client.post("/employer/jobs/new", data=form_data)
            self.assertEqual(invalid.status_code, 400, field)
            get_connection.assert_not_called()

        connection = JobConnection()
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            created = self.client.post(
                "/employer/jobs/new", data=self._valid_job_form(csrf)
            )
        self.assertEqual(created.status_code, 302)
        self.assertTrue(created.headers["Location"].endswith("/employer/dashboard"))
        statement, parameters = connection.statements[0]
        self.assertIn("INSERT INTO jobs", statement)
        self.assertEqual(parameters[0], 27)
        self.assertEqual(parameters[5], Decimal("850.50"))
        self.assertEqual(parameters[8], date.today() + timedelta(days=7))
        self.assertEqual(
            parameters[9:],
            (
                "12 Garden Street, Greenfield",
                Decimal("12.9716"),
                Decimal("77.5946"),
            ),
        )
        self.assertEqual(connection.commits, 1)

    def test_close_and_delete_mutations_are_owner_scoped(self):
        self._employer_session()
        csrf = self._csrf_token()

        close_connection = JobConnection(rowcounts=[1])
        with patch.object(
            workconnect, "get_db_connection", return_value=close_connection
        ):
            closed = self.client.post(
                "/employer/jobs/8/close", data={"csrf_token": csrf}
            )
        self.assertEqual(closed.status_code, 302)
        close_statement, close_parameters = close_connection.statements[0]
        self.assertIn("employer_user_id = %s", close_statement)
        self.assertEqual(close_parameters, (8, 27))
        self.assertEqual(close_connection.commits, 1)

        delete_connection = JobConnection(rowcounts=[1])
        with patch.object(
            workconnect, "get_db_connection", return_value=delete_connection
        ):
            deleted = self.client.post(
                "/employer/jobs/8/delete", data={"csrf_token": csrf}
            )
        self.assertEqual(deleted.status_code, 302)
        delete_statement, delete_parameters = delete_connection.statements[0]
        self.assertIn("employer_user_id = %s", delete_statement)
        self.assertEqual(delete_parameters, (8, 27))
        self.assertEqual(delete_connection.commits, 1)

    def test_edit_is_owner_scoped_and_saves_valid_changes(self):
        self._employer_session()
        csrf = self._csrf_token()
        existing_job = {
            "job_id": 8,
            "title": "Painter",
            "category": "Home repair",
            "description": "Paint interior rooms and prepare surfaces.",
            "required_skills": "Painting",
            "daily_wage": Decimal("700.00"),
            "working_hours": "9 AM–5 PM",
            "location": "Greenfield",
            "deadline": date.today() + timedelta(days=5),
            "work_address": "20 Old Street, Greenfield",
            "latitude": Decimal("12.9716"),
            "longitude": Decimal("77.5946"),
        }
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=JobConnection(results=[existing_job]),
        ):
            edit_form = self.client.get("/employer/jobs/8/edit")
        self.assertEqual(edit_form.status_code, 200)
        self.assertIn(b"Edit job post", edit_form.data)
        self.assertIn(b"Save changes", edit_form.data)

        connection = JobConnection(results=[existing_job, None])
        form_data = self._valid_job_form(csrf)
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post("/employer/jobs/8/edit", data=form_data)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(connection.statements), 2)
        self.assertEqual(connection.statements[0][1], (8, 27))
        self.assertIn("employer_user_id = %s", connection.statements[0][0])
        self.assertEqual(
            connection.statements[1][1][-5:],
            (
                "12 Garden Street, Greenfield",
                Decimal("12.9716"),
                Decimal("77.5946"),
                8,
                27,
            ),
        )
        self.assertIn("employer_user_id = %s", connection.statements[1][0])
        self.assertEqual(connection.commits, 1)

    def test_edit_does_not_expose_another_employers_job(self):
        self._employer_session()
        connection = JobConnection(results=[None])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/employer/jobs/8/edit")
        self.assertEqual(response.status_code, 404)
        statement, parameters = connection.statements[0]
        self.assertIn("employer_user_id = %s", statement)
        self.assertEqual(parameters, (8, 27))
        self.assertEqual(len(connection.statements), 1)

    def test_delete_is_owner_scoped_and_requires_csrf(self):
        self._employer_session()
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=JobConnection(rowcounts=[0]),
        ) as get_connection:
            missing_token = self.client.post("/employer/jobs/8/delete")
        self.assertEqual(missing_token.status_code, 400)
        get_connection.assert_not_called()

        csrf = self._csrf_token()
        connection = JobConnection(rowcounts=[0])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            not_owned = self.client.post(
                "/employer/jobs/8/delete", data={"csrf_token": csrf}
            )
        self.assertEqual(not_owned.status_code, 404)
        statement, parameters = connection.statements[0]
        self.assertIn("employer_user_id = %s", statement)
        self.assertEqual(parameters, (8, 27))
        self.assertEqual(connection.commits, 0)


if __name__ == "__main__":
    unittest.main()

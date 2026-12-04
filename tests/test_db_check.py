import os
import unittest
from unittest.mock import patch

import mysql.connector

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class CheckCursor:
    def __init__(self, connection):
        self.connection = connection
        self.statement = None
        self.parameters = None

    def execute(self, statement, parameters=None):
        self.statement = statement
        self.parameters = parameters
        self.connection.statement = statement
        self.connection.parameters = parameters
        if self.connection.error:
            raise self.connection.error

    def fetchall(self):
        return self.connection.rows

    def close(self):
        self.connection.cursor_closed = True


class CheckConnection:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.cursor_closed = False
        self.statement = None
        self.parameters = None

    def cursor(self, dictionary=False):
        self.dictionary = dictionary
        return CheckCursor(self)


class DatabaseCheckCommandTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.runner = workconnect.app.test_cli_runner()

    def test_check_db_reads_a_few_jobs_with_bound_limit(self):
        connection = CheckConnection(
            rows=[
                {"job_id": 81, "title": "Fictional Sample Job"},
                {"job_id": 82, "title": "Another Fictional Job"},
            ]
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            result = self.runner.invoke(args=["check-db"])

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("MySQL connection succeeded; read 2 job row(s).", result.output)
        self.assertIn("Sample job IDs: 81, 82", result.output)
        self.assertNotIn("Fictional Sample Job", result.output)
        self.assertTrue(connection.dictionary)
        self.assertIn("LIMIT %s", connection.statement)
        self.assertEqual(connection.parameters, (5,))
        self.assertTrue(connection.cursor_closed)

    def test_check_db_reports_query_errors_without_raw_database_details(self):
        connection = CheckConnection(
            error=mysql.connector.ProgrammingError("private connection details")
        )

        with patch.object(workconnect, "get_db_connection", return_value=connection):
            result = self.runner.invoke(args=["check-db"])

        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Could not read sample jobs.", result.output)
        self.assertNotIn("private connection details", result.output)
        self.assertTrue(connection.cursor_closed)


if __name__ == "__main__":
    unittest.main()

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class VerificationCursor:
    def __init__(self, connection, dictionary=False):
        self.connection = connection
        self.dictionary = dictionary
        self.result = None
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        if "SELECT is_admin FROM users" in statement:
            self.result = {"is_admin": self.connection.is_admin}
        elif "SELECT verification_status, verification_document_path" in statement:
            self.result = self.connection.verification
        elif "SELECT mime_type, document_data" in statement:
            self.result = self.connection.document
        elif "SELECT document_path FROM worker_identity_documents" in statement:
            self.result = (
                {"document_path": self.connection.stored_document_path}
                if self.connection.stored_document_path
                == params[1]
                else None
            )
        elif "SELECT verification_status" in statement:
            self.result = self.connection.worker
        elif "wp.verification_status" in statement and "FROM users AS u" in statement:
            self.result = self.connection.worker

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.connection.requests

    def close(self):
        pass


class VerificationConnection:
    def __init__(
        self,
        is_admin=False,
        worker=None,
        verification=None,
        document=None,
        stored_document_path=None,
        requests=None,
    ):
        self.is_admin = is_admin
        self.worker = worker
        self.verification = verification
        self.document = document
        self.stored_document_path = stored_document_path
        self.requests = requests or []
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        cursor = VerificationCursor(self, dictionary)
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class WorkerVerificationTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role, user_id, is_admin=False):
        with self.client.session_transaction() as browser_session:
            browser_session.update(
                user_id=user_id,
                account_type=role,
                is_admin=is_admin,
                _csrf_token="test-csrf-token",
            )

    def _pdf_upload(self):
        return io.BytesIO(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"), "identity.pdf"

    def test_worker_submission_is_pending_and_document_is_private(self):
        self._set_session("worker", 12)
        connection = VerificationConnection(worker={"verification_status": "not_verified"})
        with tempfile.TemporaryDirectory() as upload_dir:
            with patch.object(
                workconnect,
                "VERIFICATION_DOCUMENT_UPLOAD_DIR",
                Path(upload_dir),
            ), patch.object(
                workconnect, "get_db_connection", return_value=connection
            ):
                response = self.client.post(
                    "/worker/verification",
                    data={
                        "csrf_token": "test-csrf-token",
                        "verification_document": self._pdf_upload(),
                    },
                )

            self.assertEqual(response.status_code, 302)
            self.assertTrue(response.location.endswith("#profile-verification"))
            update = connection.cursors[0].statements[1]
            self.assertIn("verification_status = 'pending'", update[0])
            document_path = update[1][0]
            self.assertRegex(
                document_path,
                r"^identity_verifications/[a-f0-9]{32}\.pdf$",
            )
            self.assertTrue(
                (Path(upload_dir) / document_path.split("/", 1)[1]).is_file()
            )
            self.assertEqual(connection.commits, 1)

    def test_worker_submission_uses_database_storage_on_vercel(self):
        self._set_session("worker", 12)
        connection = VerificationConnection(worker={"verification_status": "not_verified"})
        with patch.dict(os.environ, {"VERCEL": "1"}), patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/worker/verification",
                data={
                    "csrf_token": "test-csrf-token",
                    "verification_document": self._pdf_upload(),
                },
            )

        self.assertEqual(response.status_code, 302)
        insert = connection.cursors[0].statements[1]
        self.assertIn("INSERT INTO worker_identity_documents", insert[0])
        self.assertEqual(insert[1][0], 12)
        self.assertRegex(
            insert[1][1],
            r"^identity_verifications/[a-f0-9]{32}\.pdf$",
        )
        self.assertEqual(insert[1][2], "application/pdf")
        self.assertTrue(insert[1][3].startswith(b"%PDF-1.4"))
        self.assertEqual(connection.commits, 1)

    def test_worker_submission_rejects_unrecognized_document_types(self):
        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/worker/verification",
                data={
                    "csrf_token": "test-csrf-token",
                    "verification_document": (io.BytesIO(b"executable"), "id.exe"),
                },
            )
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as browser_session:
            self.assertIn("Choose a PDF", browser_session["_flashes"][0][1])
        get_connection.assert_not_called()

    def test_worker_submission_rejects_malformed_pdf_content(self):
        self._set_session("worker", 12)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.post(
                "/worker/verification",
                data={
                    "csrf_token": "test-csrf-token",
                    "verification_document": (
                        io.BytesIO(b"not a PDF"),
                        "identity.pdf",
                    ),
                },
            )
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as browser_session:
            self.assertIn("Choose a valid PDF", browser_session["_flashes"][0][1])
        get_connection.assert_not_called()

    def test_worker_cannot_submit_another_request_while_pending_or_verified(self):
        self._set_session("worker", 12)
        for status in ("pending", "verified"):
            connection = VerificationConnection(worker={"verification_status": status})
            with patch.object(
                workconnect, "get_db_connection", return_value=connection
            ):
                response = self.client.post(
                    "/worker/verification",
                    data={
                        "csrf_token": "test-csrf-token",
                        "verification_document": self._pdf_upload(),
                    },
                )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(connection.commits, 0)
            self.assertEqual(len(connection.cursors[0].statements), 1)

    def test_worker_dashboard_shows_verification_state_without_document_path(self):
        self._set_session("worker", 12)
        connection = VerificationConnection()
        connection.worker = {
            "verification_status": "not_verified",
            "verification_rejection_reason": "Please upload a clearer document.",
            "name": "Worker",
            "user_id": 12,
            "location": None,
            "skills": None,
            "profile_photo_path": None,
            "verification_reviewed_at": None,
        }
        connection.requests = []
        # The dashboard executes two queries on one cursor; applications are empty.
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Identity verification", response.data)
        self.assertIn(b"Identity not verified", response.data)
        self.assertIn(b"Please upload a clearer document.", response.data)
        self.assertNotIn(b"verification_document_path", response.data)


class AdministratorVerificationTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_admin_session(self):
        with self.client.session_transaction() as browser_session:
            browser_session.update(
                user_id=91,
                account_type="employer",
                is_admin=True,
                _csrf_token="admin-csrf-token",
            )

    def test_admin_review_queue_requires_database_admin_flag(self):
        with self.client.session_transaction() as browser_session:
            browser_session.update(
                user_id=21,
                account_type="employer",
                is_admin=False,
            )
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.get("/admin/verifications")
        self.assertEqual(response.status_code, 403)
        get_connection.assert_not_called()

        self._set_admin_session()
        with patch.object(
            workconnect,
            "get_db_connection",
            return_value=VerificationConnection(is_admin=False),
        ):
            revoked_response = self.client.get("/admin/verifications")
        self.assertEqual(revoked_response.status_code, 403)

    def test_admin_can_review_pending_requests_and_access_no_public_route(self):
        self._set_admin_session()
        admin_check = VerificationConnection(is_admin=True)
        queue = VerificationConnection(
            requests=[
                {
                    "user_id": 12,
                    "name": "Worker Name",
                    "email": "worker@example.test",
                    "verification_submitted_at": "Dec 04, 2026",
                }
            ]
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            side_effect=[admin_check, queue],
        ):
            response = self.client.get("/admin/verifications")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Worker Name", response.data)
        self.assertIn(b"/admin/verifications/12/document", response.data)
        self.assertIn("private", response.headers["Cache-Control"])

    def test_admin_document_download_is_private_and_attachment_only(self):
        self._set_admin_session()
        document_path = "identity_verifications/" + ("a" * 32) + ".pdf"
        document_bytes = b"%PDF-1.4\nprivate identity data\n%%EOF\n"
        with tempfile.TemporaryDirectory() as upload_dir:
            (Path(upload_dir) / document_path.split("/", 1)[1]).write_bytes(
                document_bytes
            )
            with patch.object(
                workconnect,
                "VERIFICATION_DOCUMENT_UPLOAD_DIR",
                Path(upload_dir),
            ), patch.object(
                workconnect,
                "get_db_connection",
                side_effect=[
                    VerificationConnection(is_admin=True),
                    VerificationConnection(
                        verification={
                            "verification_status": "pending",
                            "verification_document_path": document_path,
                        }
                    ),
                ],
            ):
                response = self.client.get("/admin/verifications/12/document")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "application/pdf")
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertEqual(response.data, document_bytes)
            response.close()

    def test_admin_can_download_document_from_database_storage(self):
        self._set_admin_session()
        document_path = "identity_verifications/" + ("d" * 32) + ".pdf"
        document_bytes = b"%PDF-1.4\nprivate database document\n%%EOF\n"
        with patch.object(
            workconnect,
            "get_db_connection",
            side_effect=[
                VerificationConnection(is_admin=True),
                VerificationConnection(
                    verification={
                        "verification_status": "pending",
                        "verification_document_path": document_path,
                    }
                ),
                VerificationConnection(
                    document={
                        "mime_type": "application/pdf",
                        "document_data": document_bytes,
                    }
                ),
            ],
        ):
            response = self.client.get("/admin/verifications/12/document")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(response.data, document_bytes)
        response.close()

    def test_admin_review_deletes_database_stored_document(self):
        self._set_admin_session()
        document_path = "identity_verifications/" + ("e" * 32) + ".pdf"
        review = VerificationConnection(
            verification={
                "verification_status": "pending",
                "verification_document_path": document_path,
            },
            stored_document_path=document_path,
        )
        with patch.object(
            workconnect,
            "get_db_connection",
            side_effect=[
                VerificationConnection(is_admin=True),
                review,
            ],
        ):
            response = self.client.post(
                "/admin/verifications/12",
                data={
                    "csrf_token": "admin-csrf-token",
                    "decision": "approve",
                },
            )

        self.assertEqual(response.status_code, 302)
        statements = [statement for statement, _ in review.cursors[0].statements]
        self.assertTrue(
            any("DELETE FROM worker_identity_documents" in statement for statement in statements)
        )
        self.assertEqual(review.commits, 1)

    def test_admin_rejection_persists_reason_and_deletes_document(self):
        self._set_admin_session()
        document_path = "identity_verifications/" + ("b" * 32) + ".pdf"
        with tempfile.TemporaryDirectory() as upload_dir:
            document_file = Path(upload_dir) / document_path.split("/", 1)[1]
            document_file.write_bytes(b"private document")
            admin_check = VerificationConnection(is_admin=True)
            review = VerificationConnection(
                verification={
                    "verification_status": "pending",
                    "verification_document_path": document_path,
                }
            )
            with patch.object(
                workconnect,
                "VERIFICATION_DOCUMENT_UPLOAD_DIR",
                Path(upload_dir),
            ), patch.object(
                workconnect,
                "get_db_connection",
                side_effect=[admin_check, review],
            ):
                response = self.client.post(
                    "/admin/verifications/12",
                    data={
                        "csrf_token": "admin-csrf-token",
                        "decision": "reject",
                        "rejection_reason": "Please submit a clearer scan.",
                    },
                )

            self.assertEqual(response.status_code, 302)
            update = review.cursors[0].statements[1]
            self.assertEqual(
                update[1],
                (
                    "not_verified",
                    "Please submit a clearer scan.",
                    91,
                    12,
                ),
            )
            self.assertFalse(document_file.exists())
            self.assertEqual(review.commits, 1)

    def test_admin_approval_sets_verified_status_and_deletes_document(self):
        self._set_admin_session()
        document_path = "identity_verifications/" + ("c" * 32) + ".pdf"
        with tempfile.TemporaryDirectory() as upload_dir:
            document_file = Path(upload_dir) / document_path.split("/", 1)[1]
            document_file.write_bytes(b"private document")
            review = VerificationConnection(
                verification={
                    "verification_status": "pending",
                    "verification_document_path": document_path,
                }
            )
            with patch.object(
                workconnect,
                "VERIFICATION_DOCUMENT_UPLOAD_DIR",
                Path(upload_dir),
            ), patch.object(
                workconnect,
                "get_db_connection",
                side_effect=[
                    VerificationConnection(is_admin=True),
                    review,
                ],
            ):
                response = self.client.post(
                    "/admin/verifications/12",
                    data={
                        "csrf_token": "admin-csrf-token",
                        "decision": "approve",
                    },
                )

            self.assertEqual(response.status_code, 302)
            update = review.cursors[0].statements[1]
            self.assertEqual(update[1], ("verified", None, 91, 12))
            self.assertFalse(document_file.exists())
            self.assertEqual(review.commits, 1)

    def test_employers_cannot_download_identity_documents(self):
        with self.client.session_transaction() as browser_session:
            browser_session.update(
                user_id=21,
                account_type="employer",
                is_admin=False,
            )
        with patch.object(workconnect, "get_db_connection") as get_connection:
            response = self.client.get("/admin/verifications/12/document")
        self.assertEqual(response.status_code, 403)
        get_connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()

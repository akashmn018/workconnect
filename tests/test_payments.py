import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

os.environ["FLASK_SECRET_KEY"] = "test-only-session-secret-0123456789"

from backend import app as workconnect


class PaymentCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.rowcount = 1

    def execute(self, statement, params=None):
        self.connection.statements.append((statement, params))
        if self.connection.results:
            self.result = self.connection.results.pop(0)
        else:
            self.result = None
        if self.connection.rowcounts:
            self.rowcount = self.connection.rowcounts.pop(0)

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result or []

    def close(self):
        pass


class PaymentConnection:
    def __init__(self, results=None, rowcounts=None):
        self.results = list(results or [])
        self.rowcounts = list(rowcounts or [])
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=False):
        return PaymentCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class PaymentRouteTests(unittest.TestCase):
    def setUp(self):
        workconnect.app.config.update(TESTING=True)
        self.client = workconnect.app.test_client()

    def _set_session(self, role, user_id):
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user_id
            browser_session["account_type"] = role
            browser_session["_csrf_token"] = "test-csrf-token"

    @staticmethod
    def _employer_due_payment():
        return {
            "payment_id": 88,
            "application_id": 31,
            "employer_user_id": 20,
            "worker_user_id": 12,
            "amount": Decimal("700.00"),
            "payment_method": None,
            "status": "due",
            "gateway_order_id": None,
            "transaction_id": None,
            "paid_at": None,
            "work_status": "completed",
            "job_title": "Painter",
        }

    def test_cash_payment_stays_pending_until_hired_worker_confirms(self):
        self._set_session("employer", 20)
        connection = PaymentConnection(
            results=[self._employer_due_payment()], rowcounts=[1]
        )
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.post(
                "/employer/jobs/7/applications/31/payments/cash",
                data={
                    "csrf_token": "test-csrf-token",
                    "amount": "825.50",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertIn("j.employer_user_id = %s", connection.statements[0][0])
        self.assertIn("a.work_status = 'completed'", connection.statements[0][0])
        update, params = connection.statements[1]
        self.assertIn("status = 'awaiting_worker_confirmation'", update)
        self.assertIn("CONCAT('WC-CASH-', payment_id)", update)
        self.assertNotIn("status = 'completed'", update)
        self.assertEqual(params, (Decimal("825.50"), 88))
        self.assertEqual(connection.commits, 1)

        self._set_session("worker", 12)
        worker_connection = PaymentConnection(
            results=[
                {
                    "payment_id": 88,
                    "payment_method": "cash",
                    "status": "awaiting_worker_confirmation",
                    "transaction_id": "WC-CASH-88",
                }
            ],
            rowcounts=[1],
        )
        with patch.object(
            workconnect, "get_db_connection", return_value=worker_connection
        ):
            confirmation = self.client.post(
                "/jobs/7/applications/31/payments/cash/confirm",
                data={"csrf_token": "test-csrf-token"},
            )

        self.assertEqual(confirmation.status_code, 302)
        update, params = worker_connection.statements[1]
        self.assertIn("status = 'completed'", update)
        self.assertIn("worker_confirmed_at = CURRENT_TIMESTAMP", update)
        self.assertIn("paid_at = CURRENT_TIMESTAMP", update)
        self.assertEqual(params, (88,))
        self.assertEqual(worker_connection.commits, 1)

        self._set_session("employer", 20)
        already_paid = dict(
            self._employer_due_payment(),
            payment_method="cash",
            status="completed",
            transaction_id="WC-CASH-88",
        )
        duplicate_connection = PaymentConnection(results=[already_paid])
        with patch.object(
            workconnect, "get_db_connection", return_value=duplicate_connection
        ):
            duplicate = self.client.post(
                "/employer/jobs/7/applications/31/payments/cash",
                data={
                    "csrf_token": "test-csrf-token",
                    "amount": "999.99",
                },
            )
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(len(duplicate_connection.statements), 1)
        self.assertEqual(duplicate_connection.commits, 1)

    def test_cash_routes_reject_invalid_amounts_and_unauthorized_workers(self):
        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            invalid = self.client.post(
                "/employer/jobs/7/applications/31/payments/cash",
                data={"csrf_token": "test-csrf-token", "amount": "0"},
            )
        self.assertEqual(invalid.status_code, 302)
        get_connection.assert_not_called()

        self._set_session("worker", 13)
        unauthorized_connection = PaymentConnection(results=[None])
        with patch.object(
            workconnect, "get_db_connection", return_value=unauthorized_connection
        ):
            unauthorized = self.client.post(
                "/jobs/7/applications/31/payments/cash/confirm",
                data={"csrf_token": "test-csrf-token"},
            )
        self.assertEqual(unauthorized.status_code, 404)
        self.assertIn("a.worker_user_id = %s", unauthorized_connection.statements[0][0])
        self.assertEqual(unauthorized_connection.rollbacks, 1)

    def test_order_creation_uses_test_mode_and_prevents_duplicate_orders(self):
        self._set_session("employer", 20)
        pending_order = dict(
            self._employer_due_payment(),
            payment_method="razorpay",
            status="pending",
            gateway_order_id="order_test88",
        )
        connection = PaymentConnection(results=[self._employer_due_payment()], rowcounts=[1, 1])
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": "test-secret",
            },
        ), patch.object(
            workconnect,
            "_create_razorpay_order",
            return_value={
                "id": "order_test88",
                "amount": 82550,
                "currency": "INR",
                "status": "created",
            },
        ) as create_order, patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/order",
                data={"csrf_token": "test-csrf-token", "amount": "825.50"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["order_id"], "order_test88")
        self.assertEqual(response.json["amount"], 82550)
        self.assertNotIn("test-secret", response.get_data(as_text=True))
        create_order.assert_called_once_with(88, 31, Decimal("825.50"))
        self.assertIn("status = 'initializing'", connection.statements[1][0])
        self.assertIn("status = 'pending'", connection.statements[2][0])

        existing_connection = PaymentConnection(results=[pending_order])
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": "test-secret",
            },
        ), patch.object(
            workconnect, "_create_razorpay_order"
        ) as create_again, patch.object(
            workconnect, "get_db_connection", return_value=existing_connection
        ):
            repeated = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/order",
                data={"csrf_token": "test-csrf-token", "amount": "825.50"},
            )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json["order_id"], "order_test88")
        create_again.assert_not_called()

    def test_order_creation_rejects_live_keys_and_recovers_failed_order_start(self):
        self._set_session("employer", 20)
        connection = PaymentConnection(results=[self._employer_due_payment()])
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_live_must-not-work",
                "RAZORPAY_KEY_SECRET": "live-secret",
            },
        ), patch.object(workconnect, "get_db_connection", return_value=connection):
            live_key_response = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/order",
                data={"csrf_token": "test-csrf-token", "amount": "700"},
            )
        self.assertEqual(live_key_response.status_code, 503)
        self.assertEqual(connection.statements, [])

        recovery_connection = PaymentConnection(
            results=[self._employer_due_payment()], rowcounts=[1, 1]
        )
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": "test-secret",
            },
        ), patch.object(
            workconnect,
            "_create_razorpay_order",
            side_effect=workconnect.RazorpayServiceError("network detail"),
        ), patch.object(
            workconnect, "get_db_connection", return_value=recovery_connection
        ):
            failed = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/order",
                data={"csrf_token": "test-csrf-token", "amount": "700"},
            )
        self.assertEqual(failed.status_code, 502)
        self.assertIn("No payment was completed", failed.json["error"])
        self.assertIn("status = 'due'", recovery_connection.statements[2][0])

    def test_checkout_signature_and_provider_capture_are_both_required(self):
        self._set_session("employer", 20)
        order_id = "order_test88"
        payment_id = "pay_test88"
        secret = "test-secret"
        signature = hmac.new(
            secret.encode(),
            f"{order_id}|{payment_id}".encode(),
            hashlib.sha256,
        ).hexdigest()
        payment_record = {
            "payment_id": 88,
            "amount": Decimal("825.50"),
            "status": "pending",
            "payment_method": "razorpay",
            "gateway_order_id": order_id,
        }
        data = {
            "csrf_token": "test-csrf-token",
            "razorpay_order_id": order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": signature,
        }
        captured = {
            "id": payment_id,
            "order_id": order_id,
            "amount": 82550,
            "currency": "INR",
            "status": "captured",
            "captured": True,
        }
        connection = PaymentConnection(results=[payment_record])
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": secret,
            },
        ), patch.object(
            workconnect, "_fetch_razorpay_payment", return_value=captured
        ), patch.object(
            workconnect, "_complete_captured_razorpay_payment", return_value=True
        ) as complete_payment, patch.object(
            workconnect, "get_db_connection", return_value=connection
        ):
            response = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/verify",
                data=data,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "completed")
        complete_payment.assert_called_once_with(order_id, payment_id, 82550)

        authorized = dict(captured, status="authorized", captured=False)
        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": secret,
            },
        ), patch.object(
            workconnect, "_fetch_razorpay_payment", return_value=authorized
        ), patch.object(
            workconnect, "_complete_captured_razorpay_payment"
        ) as complete_pending, patch.object(
            workconnect,
            "get_db_connection",
            return_value=PaymentConnection(results=[payment_record]),
        ):
            pending = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/verify",
                data=data,
            )
        self.assertEqual(pending.status_code, 202)
        self.assertEqual(pending.json["status"], "pending")
        complete_pending.assert_not_called()

        with patch.dict(
            os.environ,
            {
                "RAZORPAY_KEY_ID": "rzp_test_public",
                "RAZORPAY_KEY_SECRET": secret,
            },
        ), patch.object(
            workconnect, "_fetch_razorpay_payment"
        ) as fetch_payment, patch.object(
            workconnect, "get_db_connection"
        ) as get_connection:
            invalid_signature = dict(data, razorpay_signature="0" * 64)
            rejected = self.client.post(
                "/employer/jobs/7/applications/31/payments/razorpay/verify",
                data=invalid_signature,
            )
        self.assertEqual(rejected.status_code, 400)
        fetch_payment.assert_not_called()
        get_connection.assert_not_called()

    def test_signed_webhook_completes_only_matching_captured_payment(self):
        body = json.dumps(
            {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_test88",
                            "order_id": "order_test88",
                            "amount": 82550,
                            "currency": "INR",
                            "status": "captured",
                            "captured": True,
                        }
                    }
                },
            },
            separators=(",", ":"),
        ).encode()
        signature = hmac.new(
            b"webhook-secret", body, hashlib.sha256
        ).hexdigest()
        with patch.dict(
            os.environ, {"RAZORPAY_WEBHOOK_SECRET": "webhook-secret"}
        ), patch.object(
            workconnect, "_complete_captured_razorpay_payment", return_value=True
        ) as complete_payment:
            response = self.client.post(
                "/payments/razorpay/webhook",
                data=body,
                headers={"Content-Type": "application/json", "X-Razorpay-Signature": signature},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "completed")
        complete_payment.assert_called_once_with("order_test88", "pay_test88", 82550)

        with patch.dict(
            os.environ, {"RAZORPAY_WEBHOOK_SECRET": "webhook-secret"}
        ), patch.object(
            workconnect, "_complete_captured_razorpay_payment"
        ) as complete_invalid:
            invalid = self.client.post(
                "/payments/razorpay/webhook",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": "0" * 64,
                },
            )
        self.assertEqual(invalid.status_code, 400)
        complete_invalid.assert_not_called()

        uncaptured_event = json.loads(body.decode("utf-8"))
        uncaptured_event["payload"]["payment"]["entity"]["captured"] = False
        uncaptured_body = json.dumps(uncaptured_event, separators=(",", ":")).encode()
        uncaptured_signature = hmac.new(
            b"webhook-secret", uncaptured_body, hashlib.sha256
        ).hexdigest()
        with patch.dict(
            os.environ, {"RAZORPAY_WEBHOOK_SECRET": "webhook-secret"}
        ), patch.object(
            workconnect, "_complete_captured_razorpay_payment"
        ) as complete_uncaptured:
            uncaptured = self.client.post(
                "/payments/razorpay/webhook",
                data=uncaptured_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": uncaptured_signature,
                },
            )
        self.assertEqual(uncaptured.status_code, 400)
        complete_uncaptured.assert_not_called()

    def test_worker_earnings_summarizes_inr_and_requires_worker_role(self):
        self._set_session("worker", 12)
        totals = {
            "total_amount": Decimal("1250.50"),
            "completed_amount": Decimal("825.50"),
            "pending_amount": Decimal("425.00"),
        }
        history = [
            {
                "payment_id": 88,
                "application_id": 31,
                "amount": Decimal("825.50"),
                "currency": "INR",
                "payment_method": "cash",
                "status": "completed",
                "transaction_id": "WC-CASH-88",
                "gateway_order_id": None,
                "created_at": datetime(2026, 12, 3, 10, 0),
                "paid_at": datetime(2026, 12, 3, 18, 0),
                "employer_marked_paid_at": datetime(2026, 12, 3, 17, 0),
                "worker_confirmed_at": datetime(2026, 12, 3, 18, 0),
                "job_id": 7,
                "job_title": "Painter",
                "employer_name": "Greenfield Homes",
            }
        ]
        connection = PaymentConnection(results=[totals, history])
        with patch.object(workconnect, "get_db_connection", return_value=connection):
            response = self.client.get("/worker/earnings")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b"Total earnings", response.data)
        self.assertIn(b"\xe2\x82\xb91,250.50", response.data)
        self.assertIn(b"\xe2\x82\xb9425.00", response.data)
        self.assertIn(b"WC-CASH-88", response.data)
        self.assertIn(b"Greenfield Homes", response.data)
        self.assertIn("p.worker_user_id = %s", connection.statements[1][0])

        self._set_session("employer", 20)
        with patch.object(workconnect, "get_db_connection") as get_connection:
            forbidden = self.client.get("/worker/earnings")
        self.assertEqual(forbidden.status_code, 403)
        get_connection.assert_not_called()


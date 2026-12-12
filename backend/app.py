from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import base64
import binascii
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import warnings
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import click
import mysql.connector
import qrcode
from cryptography.hazmat.primitives import serialization
from flask import (
    Flask,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    Response,
    send_file,
    session,
    url_for,
)
from PIL import Image, ImageOps, UnidentifiedImageError
from py_vapid import Vapid, VapidException
from pywebpush import WebPushException, webpush
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from dotenv import load_dotenv

from .database import (
    DatabaseConfigurationError,
    DatabaseConnectionError,
    get_db_connection,
    init_app as init_database,
)

EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
LOGIN_ERROR = "Invalid email or password."
JOB_FORM_FIELDS = (
    "title",
    "category",
    "description",
    "required_skills",
    "daily_wage",
    "working_hours",
    "location",
    "deadline",
    "work_address",
    "latitude",
    "longitude",
)
MAX_DAILY_WAGE = Decimal("99999999.99")
MAX_CHAT_MESSAGE_LENGTH = 4000
MAX_COMPLETION_PROBLEM_LENGTH = 2000
MAX_PAYMENT_AMOUNT = Decimal("99999999.99")
MAX_REVIEW_FEEDBACK_LENGTH = 2000
MAX_PROFILE_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PROFILE_PHOTO_PIXELS = 40_000_000
MAX_VERIFICATION_DOCUMENT_BYTES = 10 * 1024 * 1024
ARRIVAL_CODE_LIFETIME_HOURS = 24
ARRIVAL_CODE_LENGTH = 8
ARRIVAL_CODE_MAX_ATTEMPTS = 5
ARRIVAL_CODE_LOCKOUT_MINUTES = 15
PROFILE_PHOTO_UPLOAD_DIR = Path(__file__).resolve().parent / "uploads" / "worker_profiles"
PROFILE_PHOTO_STORAGE_KEY = "worker_profiles"
PROFILE_PHOTO_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
PROFILE_PHOTO_MIMETYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
VERIFICATION_DOCUMENT_UPLOAD_DIR = (
    Path(__file__).resolve().parent / "uploads" / "identity_verifications"
)
VERIFICATION_DOCUMENT_STORAGE_KEY = "identity_verifications"
VERIFICATION_DOCUMENT_EXTENSIONS = {".pdf", *PROFILE_PHOTO_FORMATS}
PHONE_E164_PATTERN = re.compile(r"\+[1-9]\d{7,14}")
PHONE_VERIFICATION_CODE_PATTERN = re.compile(r"\d{4,10}")
PHONE_VERIFICATION_CONFIGURATION_MESSAGE = (
    "Phone verification is not configured correctly. Set valid Twilio Verify "
    "values for TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and "
    "TWILIO_VERIFY_SERVICE_SID in the server environment, then restart WorkConnect."
)
PUSH_ENDPOINT_HOSTS = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)
APPLICATION_STATUSES = ("pending", "shortlisted", "rejected", "hired")
APPLICATION_STATUS_LABELS = {
    "pending": "Pending",
    "reviewing": "Under review",
    "shortlisted": "Shortlisted",
    "accepted": "Accepted",
    "hired": "Hired",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
WORK_STATUS_LABELS = {
    "not_started": "Not Started",
    "in_progress": "In Progress",
    "completion_pending_verification": "Completion Pending Verification",
    "completed": "Completed",
}
WORKER_NOTIFICATION_MESSAGES = {
    "hired": "You have been hired for this job.",
    "work_verified": "Your employer verified that your work is complete.",
    "completion_problem_reported": "Your employer reported a problem with your completion request.",
}
PAYMENT_STATUS_LABELS = {
    "due": "Payment due",
    "initializing": "Preparing online payment",
    "pending": "Online payment pending",
    "awaiting_worker_confirmation": "Awaiting worker confirmation",
    "completed": "Paid",
}
PAYMENT_METHOD_LABELS = {
    None: "Not selected",
    "cash": "Cash",
    "razorpay": "Razorpay",
}

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

secret_key = os.environ.get("FLASK_SECRET_KEY")
if not secret_key or len(secret_key) < 32:
    raise RuntimeError("Set FLASK_SECRET_KEY to a value of at least 32 characters.")

app = Flask(
    __name__,
    template_folder=PROJECT_ROOT / "templates",
    static_folder=PROJECT_ROOT / "static",
)
app.config.update(
    SECRET_KEY=secret_key,
    MAX_CONTENT_LENGTH=MAX_VERIFICATION_DOCUMENT_BYTES + 128 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
)
init_database(app)
DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(32))


def csrf_token() -> str:
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def _valid_csrf_token() -> bool:
    expected = session.get("_csrf_token")
    submitted = request.form.get("csrf_token") or request.headers.get(
        "X-CSRF-Token", ""
    )
    return (
        isinstance(expected, str)
        and bool(submitted)
        and hmac.compare_digest(expected, submitted)
    )


app.jinja_env.globals["csrf_token"] = csrf_token


class PhoneVerificationConfigurationError(RuntimeError):
    """Raised when Twilio Verify environment settings are missing or invalid."""


class PhoneVerificationServiceError(RuntimeError):
    """Raised when Twilio Verify cannot start or confirm a verification."""


class GoogleMapsConfigurationError(RuntimeError):
    """Raised when a server-side Google Maps API key is unavailable."""


class GoogleMapsServiceError(RuntimeError):
    """Raised when a Google Maps API request fails."""


class RazorpayConfigurationError(RuntimeError):
    """Raised when Razorpay test-mode settings are missing or unsafe."""


class RazorpayServiceError(RuntimeError):
    """Raised when Razorpay cannot verify or create a payment."""


class WebPushConfigurationError(RuntimeError):
    """Raised when Web Push VAPID settings are incomplete or invalid."""


def _razorpay_settings():
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    if not key_id.startswith("rzp_test_") or not key_secret:
        raise RazorpayConfigurationError(
            "Configure a Razorpay test key ID and secret."
        )
    return key_id, key_secret


def _web_push_settings():
    public_key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    private_key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    subject = os.environ.get("VAPID_SUBJECT", "").strip()
    values = (public_key, private_key, subject)
    if not any(values):
        return None
    if not all(values):
        raise WebPushConfigurationError(
            "Set VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, and VAPID_SUBJECT."
        )
    if not re.fullmatch(r"mailto:[^\s@]+@[^\s@]+\.[^\s@]+", subject):
        raise WebPushConfigurationError(
            "VAPID_SUBJECT must be a mailto: address monitored by your team."
        )
    try:
        vapid = Vapid.from_string(private_key)
        derived_public_key = base64.urlsafe_b64encode(
            vapid.public_key.public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
        ).rstrip(b"=").decode("ascii")
    except (VapidException, ValueError, TypeError, binascii.Error):
        raise WebPushConfigurationError(
            "VAPID_PRIVATE_KEY is not a valid Web Push private key."
        ) from None
    if not hmac.compare_digest(public_key, derived_public_key):
        raise WebPushConfigurationError(
            "VAPID_PUBLIC_KEY does not match VAPID_PRIVATE_KEY."
        )
    return public_key, private_key, subject


def _validated_push_subscription(data):
    if not isinstance(data, dict):
        return None
    endpoint = data.get("endpoint")
    keys = data.get("keys")
    if (
        not isinstance(endpoint, str)
        or len(endpoint) > 2048
        or not isinstance(keys, dict)
    ):
        return None
    try:
        parsed_endpoint = urlsplit(endpoint)
        port = parsed_endpoint.port
    except ValueError:
        return None
    hostname = (parsed_endpoint.hostname or "").lower()
    if (
        parsed_endpoint.scheme != "https"
        or parsed_endpoint.username is not None
        or parsed_endpoint.password is not None
        or port not in {None, 443}
        or not any(
            hostname == allowed_host or hostname.endswith("." + allowed_host)
            for allowed_host in PUSH_ENDPOINT_HOSTS
        )
    ):
        return None

    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    if (
        not isinstance(p256dh, str)
        or not isinstance(auth, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", p256dh)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", auth)
    ):
        return None
    try:
        public_key_bytes = base64.urlsafe_b64decode(
            p256dh + "=" * (-len(p256dh) % 4)
        )
        auth_bytes = base64.urlsafe_b64decode(auth + "=" * (-len(auth) % 4))
    except (ValueError, binascii.Error):
        return None
    if len(public_key_bytes) != 65 or public_key_bytes[0] != 4 or len(auth_bytes) != 16:
        return None
    return endpoint, p256dh, auth


def _insert_application_notification(
    cursor,
    user_id: int,
    application_id: int,
    notification_type: str,
    title: str,
    body: str,
) -> int:
    cursor.execute(
        """
        INSERT INTO notifications (
            user_id, application_id, notification_type, title, body
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (user_id, application_id, notification_type, title, body),
    )
    return cursor.lastrowid


def _send_push_notification(
    user_id: int,
    notification_id: int,
    title: str,
    body: str,
) -> None:
    try:
        settings = _web_push_settings()
    except WebPushConfigurationError:
        current_app.logger.error(
            "Web Push was not delivered because VAPID settings are invalid."
        )
        return
    if settings is None:
        current_app.logger.warning(
            "Web Push was not delivered because VAPID settings are missing."
        )
        return

    _, private_key, subject = settings
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT subscription_id, endpoint, p256dh, auth
            FROM push_subscriptions
            WHERE user_id = %s
            """,
            (user_id,),
        )
        subscriptions = cursor.fetchall()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Web Push subscriptions could not be loaded.")
        return
    finally:
        _close_cursor(cursor)

    payload = json.dumps(
        {
            "title": title,
            "body": body,
            "url": url_for("open_notification", notification_id=notification_id),
            "tag": f"workconnect-notification-{notification_id}",
        }
    )
    expired_ids = []
    for subscription in subscriptions:
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription["endpoint"],
                    "keys": {
                        "p256dh": subscription["p256dh"],
                        "auth": subscription["auth"],
                    },
                },
                data=payload,
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                ttl=3600,
                timeout=5,
            )
        except WebPushException as error:
            status_code = getattr(
                getattr(error, "response", None), "status_code", None
            )
            if status_code in {404, 410}:
                expired_ids.append(subscription["subscription_id"])
                current_app.logger.info(
                    "Removed expired Web Push subscription %s for user %s.",
                    subscription["subscription_id"],
                    user_id,
                )
            else:
                current_app.logger.warning(
                    "Web Push delivery failed for subscription %s (HTTP %s).",
                    subscription["subscription_id"],
                    status_code or "unknown",
                )
        except OSError:
            current_app.logger.warning(
                "Web Push delivery failed for subscription %s due to a network error.",
                subscription["subscription_id"],
            )

    if not expired_ids:
        return

    cursor = connection.cursor()
    try:
        for subscription_id in expired_ids:
            cursor.execute(
                """
                DELETE FROM push_subscriptions
                WHERE subscription_id = %s AND user_id = %s
                """,
                (subscription_id, user_id),
            )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Expired Web Push subscriptions could not be removed.")
    finally:
        _close_cursor(cursor)


def _razorpay_webhook_secret():
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise RazorpayConfigurationError(
            "Configure the Razorpay webhook secret."
        )
    return secret


def _razorpay_configured() -> bool:
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    return key_id.startswith("rzp_test_") and bool(key_secret)


def _razorpay_api_request(method: str, path: str, payload=None):
    key_id, key_secret = _razorpay_settings()
    authorization = base64.b64encode(
        f"{key_id}:{key_secret}".encode("utf-8")
    ).decode("ascii")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    gateway_request = Request(
        f"https://api.razorpay.com/v1/{path}",
        data=body,
        headers={
            "Authorization": f"Basic {authorization}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method=method,
    )
    try:
        with urlopen(gateway_request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        raise RazorpayServiceError(
            "Razorpay is temporarily unavailable. No payment was marked complete."
        ) from None
    if not isinstance(result, dict):
        raise RazorpayServiceError("Razorpay returned an invalid response.")
    return result


def _create_razorpay_order(payment_id: int, application_id: int, amount: Decimal):
    return _razorpay_api_request(
        "POST",
        "orders",
        {
            "amount": int(amount * 100),
            "currency": "INR",
            "receipt": f"wc-{application_id}-{payment_id}",
            "notes": {
                "application_id": str(application_id),
                "workconnect_payment_id": str(payment_id),
            },
        },
    )


def _fetch_razorpay_payment(payment_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", payment_id):
        raise RazorpayServiceError("Razorpay returned an invalid payment ID.")
    return _razorpay_api_request("GET", f"payments/{payment_id}")


def _parse_payment_amount(amount_text: str):
    try:
        amount = Decimal(amount_text)
    except (InvalidOperation, TypeError):
        return None
    if (
        not amount.is_finite()
        or amount <= 0
        or amount > MAX_PAYMENT_AMOUNT
        or amount.as_tuple().exponent < -2
    ):
        return None
    return amount


def _twilio_verify_settings():
    account_sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
    service_sid = os.environ.get("TWILIO_VERIFY_SERVICE_SID", "").strip()
    if (
        not re.fullmatch(r"AC[0-9a-fA-F]{32}", account_sid)
        or not auth_token
        or not re.fullmatch(r"VA[0-9a-fA-F]{32}", service_sid)
    ):
        raise PhoneVerificationConfigurationError(
            "Configure valid Twilio Verify environment settings."
        )
    return account_sid, auth_token, service_sid


def _twilio_verify_request(action: str, values):
    account_sid, auth_token, service_sid = _twilio_verify_settings()
    authorization = base64.b64encode(
        f"{account_sid}:{auth_token}".encode("ascii")
    ).decode("ascii")
    request = Request(
        f"https://verify.twilio.com/v2/Services/{service_sid}/{action}",
        data=urlencode(values).encode("ascii"),
        headers={
            "Authorization": f"Basic {authorization}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        raise PhoneVerificationServiceError(
            "The phone verification service is unavailable."
        ) from None
    if not isinstance(payload, dict):
        raise PhoneVerificationServiceError(
            "The phone verification service returned an invalid response."
        )
    return payload


def _start_phone_verification(phone_number: str) -> None:
    response = _twilio_verify_request(
        "Verifications", {"To": phone_number, "Channel": "sms"}
    )
    if response.get("status") != "pending":
        raise PhoneVerificationServiceError(
            "The phone verification request was not accepted."
        )


def _check_phone_verification(phone_number: str, code: str) -> bool:
    response = _twilio_verify_request(
        "VerificationCheck", {"To": phone_number, "Code": code}
    )
    return response.get("status") == "approved"


def _google_maps_api_key() -> str:
    api_key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if not api_key:
        raise GoogleMapsConfigurationError("Set GOOGLE_MAPS_API_KEY.")
    return api_key


def _get_authorized_job_location(cursor, job_id: int, application_id=None):
    cursor.execute(
        """
        SELECT job_id, employer_user_id, title, location, work_address,
               latitude, longitude
        FROM jobs
        WHERE job_id = %s
        """,
        (job_id,),
    )
    job = cursor.fetchone()
    if job is None:
        abort(404)

    if session.get("account_type") == "employer":
        if job["employer_user_id"] != session.get("user_id"):
            abort(404)
    elif session.get("account_type") == "worker":
        if application_id is None:
            abort(404)
        cursor.execute(
            """
            SELECT application_id
            FROM applications
            WHERE application_id = %s AND job_id = %s
              AND worker_user_id = %s AND status = 'hired'
            """,
            (application_id, job_id, session["user_id"]),
        )
        if cursor.fetchone() is None:
            abort(404)
    else:
        abort(403)

    if job["latitude"] is not None and job["longitude"] is not None:
        job["destination"] = f"{job['latitude']},{job['longitude']}"
    else:
        job["destination"] = job["work_address"] or ""
    return job


def _google_static_map(job, api_key: str) -> bytes:
    destination = job["destination"]
    if not destination:
        raise GoogleMapsServiceError("No exact work location is available.")
    parameters = urlencode(
        {
            "center": destination,
            "zoom": "15",
            "size": "640x360",
            "scale": "2",
            "format": "png",
            "maptype": "roadmap",
            "markers": f"color:red|{destination}",
            "key": api_key,
        }
    )
    map_request = Request(
        f"https://maps.googleapis.com/maps/api/staticmap?{parameters}",
        headers={"Accept": "image/png"},
    )
    try:
        with urlopen(map_request, timeout=10) as response:
            content_type = response.headers.get("Content-Type", "")
            image = response.read()
    except (HTTPError, URLError, TimeoutError, OSError):
        raise GoogleMapsServiceError("Google Maps could not load this location.") from None
    if not content_type.startswith("image/") or not image:
        raise GoogleMapsServiceError("Google Maps returned an invalid map image.")
    return image


def _google_route_estimate(api_key: str, origin, destination):
    request_body = {
        "origin": {
            "location": {
                "latLng": {
                    "latitude": float(origin[0]),
                    "longitude": float(origin[1]),
                }
            }
        },
        "destination": {
            "location": {
                "latLng": {
                    "latitude": float(destination[0]),
                    "longitude": float(destination[1]),
                }
            }
        },
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE",
    }
    route_request = Request(
        "https://routes.googleapis.com/directions/v2:computeRoutes",
        data=json.dumps(request_body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "routes.distanceMeters,routes.duration",
        },
        method="POST",
    )
    try:
        with urlopen(route_request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ):
        raise GoogleMapsServiceError("Google Maps could not estimate this route.") from None

    if not isinstance(result, dict):
        raise GoogleMapsServiceError("Google Maps returned an invalid route response.")
    routes = result.get("routes", [])
    if not routes:
        return None

    route = routes[0]
    duration = route.get("duration", "")
    distance_meters = route.get("distanceMeters")
    duration_match = re.fullmatch(r"(\d+(?:\.\d+)?)s", duration)
    if not duration_match or not isinstance(distance_meters, (int, float)):
        raise GoogleMapsServiceError("Google Maps returned incomplete route data.")

    minutes = max(1, int(float(duration_match.group(1)) / 60 + 0.5))
    hours, remaining_minutes = divmod(minutes, 60)
    travel_time = (
        f"{hours} hr {remaining_minutes} min"
        if hours
        else f"{remaining_minutes} min"
    )
    return {
        "distance": f"{Decimal(str(distance_meters)) / 1000:.1f} km",
        "travel_time": travel_time,
    }


def _dashboard_url(account_type: str, is_admin: bool = False) -> str:
    if is_admin:
        return url_for("admin_verifications")
    if account_type == "worker":
        return url_for("worker_dashboard")
    return url_for("employer_dashboard")


def role_required(required_role: str) -> Callable:
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                return redirect(url_for("login"))
            if session.get("account_type") != required_role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def admin_required(view: Callable) -> Callable:
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        if not session.get("is_admin"):
            abort(403)

        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                "SELECT is_admin FROM users WHERE user_id = %s",
                (session["user_id"],),
            )
            account = cursor.fetchone()
        finally:
            _close_cursor(cursor)

        if not account or not bool(account["is_admin"]):
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def _close_cursor(cursor) -> None:
    try:
        cursor.close()
    except mysql.connector.Error:
        current_app.logger.error("Could not close a WorkConnect database cursor.")


def _read_raster_image_upload(
    upload,
    max_bytes: int,
    size_label: str,
    file_label: str,
):
    if upload is None or not upload.filename:
        return None, None

    extension = Path(upload.filename).suffix.lower()
    expected_format = PROFILE_PHOTO_FORMATS.get(extension)
    if expected_format is None:
        return None, "Choose a JPG, JPEG, PNG, or WEBP image."

    try:
        image_bytes = upload.stream.read(max_bytes + 1)
    except OSError:
        return None, f"The selected {file_label.lower()} could not be read."
    size_limit_mb = max_bytes // (1024 * 1024)
    if len(image_bytes) > max_bytes:
        return None, f"{size_label} must be {size_limit_mb} MB or smaller."
    if not image_bytes:
        return None, "Choose a valid image file."

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as source:
                detected_format = source.format
                source.verify()
            if detected_format != expected_format:
                return None, "The file extension does not match the image format."

            with Image.open(io.BytesIO(image_bytes)) as source:
                width, height = source.size
                if width * height > MAX_PROFILE_PHOTO_PIXELS:
                    return None, "Choose an image with dimensions under 40 megapixels."
                source.load()
                image = ImageOps.exif_transpose(source)
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                image = image.convert(
                    "RGB" if expected_format == "JPEG" or not has_alpha else "RGBA"
                )

        output = io.BytesIO()
        if expected_format == "JPEG":
            image.save(output, format="JPEG", quality=88, optimize=True)
            saved_extension = ".jpg"
        elif expected_format == "PNG":
            image.save(output, format="PNG", optimize=True)
            saved_extension = ".png"
        else:
            image.save(output, format="WEBP", quality=88, method=5)
            saved_extension = ".webp"
        encoded_image = output.getvalue()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ):
        return None, "Choose a valid JPG, JPEG, PNG, or WEBP image."

    if len(encoded_image) > max_bytes:
        return None, (
            f"The processed {file_label.lower()} exceeds the "
            f"{size_limit_mb} MB limit."
        )
    return (encoded_image, saved_extension), None


def _read_worker_profile_photo(upload):
    return _read_raster_image_upload(
        upload,
        MAX_PROFILE_PHOTO_BYTES,
        "Profile photos",
        "Profile photo",
    )


def _read_verification_document(upload):
    if upload is None or not upload.filename:
        return None, None

    extension = Path(upload.filename).suffix.lower()
    if extension not in VERIFICATION_DOCUMENT_EXTENSIONS:
        return None, "Choose a PDF, JPG, JPEG, PNG, or WEBP document."
    if extension != ".pdf":
        return _read_raster_image_upload(
            upload,
            MAX_VERIFICATION_DOCUMENT_BYTES,
            "Identity documents",
            "Identity document",
        )

    try:
        document_bytes = upload.stream.read(MAX_VERIFICATION_DOCUMENT_BYTES + 1)
    except OSError:
        return None, "The selected identity document could not be read."
    if len(document_bytes) > MAX_VERIFICATION_DOCUMENT_BYTES:
        return None, "Identity documents must be 10 MB or smaller."
    if not document_bytes:
        return None, "Choose a valid PDF document."
    if (
        not re.match(rb"%PDF-\d\.\d", document_bytes)
        or b"%%EOF" not in document_bytes[-2048:]
    ):
        return None, "Choose a valid PDF document."
    return (document_bytes, ".pdf"), None


def _store_private_upload(
    image_bytes: bytes,
    extension: str,
    upload_dir: Path,
    storage_key: str,
) -> str:
    upload_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{secrets.token_hex(16)}{extension}"
    destination = upload_dir / filename
    created = False
    try:
        with destination.open("xb") as photo_file:
            created = True
            photo_file.write(image_bytes)
    except OSError:
        if created:
            try:
                destination.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                current_app.logger.error("Could not remove a partial private file upload.")
        raise
    return f"{storage_key}/{filename}"


def _new_worker_profile_photo_path(extension: str) -> str:
    return f"{PROFILE_PHOTO_STORAGE_KEY}/{secrets.token_hex(16)}{extension}"


def _store_worker_profile_photo(photo_data) -> str:
    image_bytes, extension = photo_data
    return _store_private_upload(
        image_bytes,
        extension,
        PROFILE_PHOTO_UPLOAD_DIR,
        PROFILE_PHOTO_STORAGE_KEY,
    )


def _prepare_worker_profile_photo_storage(photo_data):
    """Store photo on local disk when writable, or queue MySQL storage."""
    if not os.environ.get("VERCEL"):
        try:
            return _store_worker_profile_photo(photo_data), False
        except OSError:
            current_app.logger.warning(
                "Local worker profile photo directory is unavailable; using database storage."
            )
    _image_bytes, extension = photo_data
    return _new_worker_profile_photo_path(extension), True


def _ensure_worker_profile_photos_table(cursor) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_profile_photos (
          user_id BIGINT UNSIGNED NOT NULL,
          photo_path VARCHAR(255) NOT NULL,
          mime_type VARCHAR(32) NOT NULL,
          photo_data MEDIUMBLOB NOT NULL,
          updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (user_id),
          CONSTRAINT fk_worker_profile_photos_worker
            FOREIGN KEY (user_id) REFERENCES worker_profiles (user_id)
            ON DELETE CASCADE
        ) ENGINE=InnoDB
        """
    )


def _prepare_worker_profile_photos_table(connection) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT 1 FROM worker_profile_photos LIMIT 1")
        cursor.fetchone()
    except mysql.connector.ProgrammingError as error:
        if getattr(error, "errno", None) != 1146:
            raise
        _ensure_worker_profile_photos_table(cursor)
    finally:
        _close_cursor(cursor)


def _save_worker_profile_photo_in_db(
    cursor, user_id: int, photo_path: str, photo_data
) -> None:
    image_bytes, extension = photo_data
    mime_type = PROFILE_PHOTO_MIMETYPES[extension]
    cursor.execute(
        """
        INSERT INTO worker_profile_photos (
            user_id, photo_path, mime_type, photo_data
        )
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            photo_path = VALUES(photo_path),
            mime_type = VALUES(mime_type),
            photo_data = VALUES(photo_data)
        """,
        (user_id, photo_path, mime_type, image_bytes),
    )


def _load_worker_profile_photo_from_db(user_id: int, photo_path: str):
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT mime_type, photo_data
            FROM worker_profile_photos
            WHERE user_id = %s AND photo_path = %s
            """,
            (user_id, photo_path),
        )
        row = cursor.fetchone()
    except mysql.connector.ProgrammingError as error:
        if getattr(error, "errno", None) == 1146:
            return None
        raise
    finally:
        _close_cursor(cursor)

    if (
        not row
        or row.get("mime_type") not in PROFILE_PHOTO_MIMETYPES.values()
        or not row.get("photo_data")
    ):
        return None
    return row


def _worker_profile_photo_file(photo_path):
    if (
        not isinstance(photo_path, str)
        or photo_path.count("/") != 1
        or not photo_path.startswith(f"{PROFILE_PHOTO_STORAGE_KEY}/")
    ):
        return None

    filename = photo_path.split("/", 1)[1]
    if not re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", filename):
        return None
    return PROFILE_PHOTO_UPLOAD_DIR / filename


def _delete_worker_profile_photo(photo_path) -> None:
    photo_file = _worker_profile_photo_file(photo_path)
    if photo_file is None:
        return
    try:
        photo_file.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        current_app.logger.error("Could not remove an outdated worker profile photo.")


def _identity_document_file(document_path):
    if (
        not isinstance(document_path, str)
        or document_path.count("/") != 1
        or not document_path.startswith(f"{VERIFICATION_DOCUMENT_STORAGE_KEY}/")
    ):
        return None

    filename = document_path.split("/", 1)[1]
    if not re.fullmatch(r"[a-f0-9]{32}\.(?:pdf|jpg|png|webp)", filename):
        return None
    return VERIFICATION_DOCUMENT_UPLOAD_DIR / filename


def _delete_identity_document(document_path) -> None:
    document_file = _identity_document_file(document_path)
    if document_file is None:
        return
    try:
        document_file.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        current_app.logger.error("Could not remove a reviewed identity document.")


def _rollback(connection) -> None:
    try:
        connection.rollback()
    except mysql.connector.Error:
        current_app.logger.error("Could not roll back a WorkConnect database transaction.")


def _profile_review_data(cursor, user_id: int, profile_role: str):
    reviewer_role = "employer" if profile_role == "worker" else "worker"
    cursor.execute(
        """
        SELECT COUNT(*) AS rating_count, AVG(rating) AS average_rating
        FROM job_reviews
        WHERE reviewee_user_id = %s AND reviewer_role = %s
        """,
        (user_id, reviewer_role),
    )
    summary = cursor.fetchone()
    average_rating = summary["average_rating"]
    summary["average_rating_label"] = (
        f"{Decimal(str(average_rating)):.1f}" if average_rating is not None else None
    )

    cursor.execute(
        """
        SELECT r.rating, r.feedback, r.created_at, j.title AS job_title,
               reviewer.name AS reviewer_name
        FROM job_reviews AS r
        JOIN users AS reviewer ON reviewer.user_id = r.reviewer_user_id
        JOIN jobs AS j ON j.job_id = r.job_id
        WHERE r.reviewee_user_id = %s AND r.reviewer_role = %s
        ORDER BY r.created_at DESC, r.review_id DESC
        LIMIT 50
        """,
        (user_id, reviewer_role),
    )
    reviews = cursor.fetchall()
    for review in reviews:
        review["created_at_label"] = _format_timestamp(review["created_at"])
    return summary, reviews


def _profile_review_opportunities(cursor, profile_user_id: int, profile_role: str):
    current_user_id = session.get("user_id")
    current_role = session.get("account_type")
    if current_role == "employer" and profile_role == "worker":
        cursor.execute(
            """
            SELECT a.application_id, j.job_id, j.title AS job_title
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN work_payments AS p ON p.application_id = a.application_id
            WHERE a.worker_user_id = %s AND j.employer_user_id = %s
              AND a.status = 'hired' AND a.work_status = 'completed'
              AND p.status = 'completed'
              AND NOT EXISTS (
                  SELECT 1
                  FROM job_reviews AS r
                  WHERE r.application_id = a.application_id
                    AND r.reviewer_user_id = %s
              )
            ORDER BY p.paid_at DESC, a.application_id DESC
            LIMIT 50
            """,
            (profile_user_id, current_user_id, current_user_id),
        )
    elif current_role == "worker" and profile_role == "employer":
        cursor.execute(
            """
            SELECT a.application_id, j.job_id, j.title AS job_title
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN work_payments AS p ON p.application_id = a.application_id
            WHERE j.employer_user_id = %s AND a.worker_user_id = %s
              AND a.status = 'hired' AND a.work_status = 'completed'
              AND p.status = 'completed'
              AND NOT EXISTS (
                  SELECT 1
                  FROM job_reviews AS r
                  WHERE r.application_id = a.application_id
                    AND r.reviewer_user_id = %s
              )
            ORDER BY p.paid_at DESC, a.application_id DESC
            LIMIT 50
            """,
            (profile_user_id, current_user_id, current_user_id),
        )
    else:
        return []
    return cursor.fetchall()


def _get_hired_chat_context(cursor, job_id: int, application_id: int, lock=False):
    query = """
        SELECT a.application_id, a.worker_user_id, j.employer_user_id, j.title,
               worker.name AS worker_name,
               COALESCE(NULLIF(ep.organization_name, ''), employer.name)
                 AS employer_name
        FROM applications AS a
        JOIN jobs AS j ON j.job_id = a.job_id
        JOIN users AS worker ON worker.user_id = a.worker_user_id
        JOIN users AS employer ON employer.user_id = j.employer_user_id
        LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
        WHERE a.application_id = %s AND a.job_id = %s AND a.status = 'hired'
    """
    if lock:
        query += " FOR UPDATE"
    cursor.execute(query, (application_id, job_id))
    context = cursor.fetchone()
    if context is None:
        abort(404)

    user_id = session.get("user_id")
    if session.get("account_type") == "worker":
        if context["worker_user_id"] != user_id:
            abort(404)
        context["chat_partner"] = context["employer_name"]
    elif session.get("account_type") == "employer":
        if context["employer_user_id"] != user_id:
            abort(404)
        context["chat_partner"] = context["worker_name"]
    else:
        abort(403)
    return context


def _chat_api_session_error():
    if not session.get("user_id"):
        return jsonify(error="Sign in to access this conversation."), 401
    if session.get("account_type") not in {"worker", "employer"}:
        return jsonify(error="You are not authorized to access chat."), 403
    return None


def _create_session(
    user_id: int, account_type: str, is_admin: bool = False
) -> None:
    session.clear()
    session["user_id"] = user_id
    session["account_type"] = account_type
    session["is_admin"] = bool(is_admin)


def _read_job_form():
    return {
        field: request.form.get(field, "").strip()
        for field in JOB_FORM_FIELDS
    }


def _parse_coordinate_pair(latitude_text: str, longitude_text: str):
    if bool(latitude_text) != bool(longitude_text):
        return None, None, "Enter both latitude and longitude, or leave both blank."
    if not latitude_text:
        return None, None, None
    coordinate_pattern = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
    if (
        len(latitude_text) > 32
        or len(longitude_text) > 32
        or not re.fullmatch(coordinate_pattern, latitude_text)
        or not re.fullmatch(coordinate_pattern, longitude_text)
    ):
        return None, None, "Enter valid numeric coordinates."
    try:
        latitude = Decimal(latitude_text)
        longitude = Decimal(longitude_text)
    except InvalidOperation:
        return None, None, "Enter valid numeric coordinates."
    if (
        latitude < -90
        or latitude > 90
        or longitude < -180
        or longitude > 180
        or latitude.normalize().as_tuple().exponent < -7
        or longitude.normalize().as_tuple().exponent < -7
    ):
        return None, None, "Coordinates must be within latitude/longitude ranges and use at most seven decimal places."
    return latitude, longitude, None


def _validate_job_form(form_data):
    title = form_data["title"]
    description = form_data["description"]
    required_skills = form_data["required_skills"]
    working_hours = form_data["working_hours"]
    location = form_data["location"]
    work_address = form_data["work_address"]
    category = form_data["category"]

    if not title or len(title) > 100:
        return None, "Enter a job title between 1 and 100 characters."
    if len(description) < 20 or len(description) > 3000:
        return None, "Description must be between 20 and 3000 characters."
    if not required_skills or len(required_skills) > 250:
        return None, "Enter required skills in 1 to 250 characters."
    if len(working_hours) < 1 or len(working_hours) > 80:
        return None, "Working hours must be between 1 and 80 characters."
    if len(location) < 1 or len(location) > 150:
        return None, "Location must be between 1 and 150 characters."
    if len(work_address) > 255:
        return None, "Work address must be 255 characters or fewer."
    if len(category) > 80:
        return None, "Category must be 80 characters or fewer."

    latitude, longitude, coordinate_error = _parse_coordinate_pair(
        form_data["latitude"], form_data["longitude"]
    )
    if coordinate_error:
        return None, coordinate_error

    wage_text = form_data["daily_wage"]
    if not re.fullmatch(r"(?:\d+(?:\.\d{1,2})?|\.\d{1,2})", wage_text):
        return None, "Enter a valid daily wage."
    try:
        daily_wage = Decimal(wage_text)
    except InvalidOperation:
        return None, "Enter a valid daily wage."
    if (
        not daily_wage.is_finite()
        or daily_wage < 1
        or daily_wage > MAX_DAILY_WAGE
        or daily_wage.as_tuple().exponent < -2
    ):
        return None, "Daily wage must be between 1 and 99,999,999.99, with at most two decimal places."

    try:
        deadline = date.fromisoformat(form_data["deadline"])
    except ValueError:
        return None, "Enter a valid application deadline."
    if deadline < date.today():
        return None, "Application deadline cannot be in the past."

    return {
        "title": title,
        "category": category or None,
        "description": description,
        "required_skills": required_skills,
        "daily_wage": daily_wage,
        "working_hours": working_hours,
        "location": location,
        "deadline": deadline,
        "work_address": work_address or None,
        "latitude": latitude,
        "longitude": longitude,
    }, None


def _format_public_job(job):
    amount = Decimal(str(job["daily_wage"]))
    job["category"] = job["category"] or "Local opportunity"
    job["wage"] = f"₹{amount:,.2f} / day"
    job["hours"] = job["working_hours"]
    return job


def _format_timestamp(value):
    return value.strftime("%b %d, %Y at %I:%M %p") if value else None


def _arrival_verification_code(application_id: int, job_id: int, code_salt) -> str:
    if not isinstance(code_salt, bytes):
        code_salt = bytes(code_salt)
    message = (
        f"workconnect-arrival-v1:{job_id}:{application_id}:".encode("ascii")
        + code_salt
    )
    digest = hmac.new(
        app.config["SECRET_KEY"].encode("utf-8"),
        message,
        hashlib.sha256,
    ).digest()
    code_number = int.from_bytes(digest[:8], "big") % (
        10 ** ARRIVAL_CODE_LENGTH
    )
    return f"{code_number:08d}"


def _arrival_qr_data_url(code: str) -> str:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=5,
        border=4,
    )
    qr.add_data(code)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    image_data = io.BytesIO()
    image.save(image_data, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(image_data.getvalue()).decode('ascii')}"


def _prepare_arrival_code_display(record, job_id: int, application_id: int):
    if not record.get("arrival_code_active") or not record.get("arrival_code_salt"):
        return
    code = _arrival_verification_code(
        application_id,
        job_id,
        record["arrival_code_salt"],
    )
    record["arrival_code"] = code
    record["arrival_qr_data_url"] = _arrival_qr_data_url(code)
    record["arrival_code_expires_at_label"] = _format_timestamp(
        record.get("arrival_code_expires_at")
    )


def _create_arrival_verification_if_missing(cursor, application_id: int):
    cursor.execute(
        """
        INSERT INTO job_arrival_verifications (
            application_id, code_salt, code_expires_at
        )
        VALUES (
            %s, %s, TIMESTAMPADD(HOUR, %s, CURRENT_TIMESTAMP)
        )
        ON DUPLICATE KEY UPDATE application_id = VALUES(application_id)
        """,
        (
            application_id,
            secrets.token_bytes(32),
            ARRIVAL_CODE_LIFETIME_HOURS,
        ),
    )


def _worker_notification_message(notification_type):
    return WORKER_NOTIFICATION_MESSAGES.get(notification_type)


@app.errorhandler(DatabaseConfigurationError)
@app.errorhandler(DatabaseConnectionError)
@app.errorhandler(mysql.connector.Error)
def handle_database_error(_error):
    current_app.logger.error(
        "A WorkConnect database operation failed.",
        exc_info=(_error.__class__, _error, _error.__traceback__)
    )
    return "WorkConnect is temporarily unavailable. Please try again later.", 503


@app.errorhandler(403)
def handle_forbidden_access(_error):
    return render_template("403.html"), 403


@app.errorhandler(RequestEntityTooLarge)
def handle_request_entity_too_large(_error):
    return (
        "Request is too large. Profile photos are limited to 5 MB and "
        "identity documents to 10 MB.",
        413,
    )


@app.route("/")
def home():
    return render_template("index.html")


@app.get("/jobs")
def jobs():
    search_query = request.args.get("q", "").strip()
    category_query = request.args.get("category", "").strip()
    location_query = request.args.get("location", "").strip()
    if (
        len(search_query) > 100
        or len(category_query) > 80
        or len(location_query) > 150
    ):
        return render_template(
            "jobs.html",
            jobs=[],
            categories=[],
            search_query=search_query[:100],
            category_query=category_query[:80],
            location_query=location_query[:150],
            error="Job search must be 100 characters or fewer, category 80 characters or fewer, and location 150 characters or fewer.",
        ), 400

    conditions = ["j.status = 'active'", "j.deadline >= CURRENT_DATE"]
    parameters = []
    if search_query:
        conditions.append(
            "(j.title LIKE %s OR j.description LIKE %s OR j.required_skills LIKE %s)"
        )
        keyword = f"%{search_query}%"
        parameters.extend((keyword, keyword, keyword))
    if category_query:
        conditions.append("j.category = %s")
        parameters.append(category_query)
    if location_query:
        conditions.append("j.location LIKE %s")
        parameters.append(f"%{location_query}%")

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            f"""
            SELECT j.job_id AS id, j.title, j.category, j.description,
                   j.required_skills, j.daily_wage, j.working_hours,
                   j.location, j.deadline,
                   COALESCE(NULLIF(ep.organization_name, ''), employer.name) AS employer
            FROM jobs AS j
            JOIN users AS employer ON employer.user_id = j.employer_user_id
            LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
            WHERE {" AND ".join(conditions)}
            ORDER BY j.created_at DESC
            """,
            tuple(parameters),
        )
        job_rows = cursor.fetchall()
        cursor.execute(
            """
            SELECT DISTINCT j.category
            FROM jobs AS j
            WHERE j.status = 'active'
              AND j.deadline >= CURRENT_DATE
              AND j.category IS NOT NULL
              AND TRIM(j.category) <> ''
            ORDER BY j.category
            """
        )
        categories = [row["category"] for row in cursor.fetchall()]
    finally:
        _close_cursor(cursor)

    return render_template(
        "jobs.html",
        jobs=[_format_public_job(job) for job in job_rows],
        categories=categories,
        search_query=search_query,
        category_query=category_query,
        location_query=location_query,
    )


@app.get("/jobs/<int:job_id>")
def job_detail(job_id: int):
    worker_user_id = (
        session.get("user_id")
        if session.get("account_type") == "worker"
        else None
    )
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT j.job_id AS id, j.title, j.category, j.description,
                   j.required_skills, j.daily_wage, j.working_hours,
                   j.location, j.deadline, j.status,
                   j.employer_user_id,
                   (j.status = 'active' AND j.deadline >= CURRENT_DATE) AS is_open,
                   worker_application.application_id,
                   worker_application.status AS application_status,
                   worker_application.arrival_status,
                   worker_application.arrived_at,
                   arrival_verification.verified_at AS arrival_verified_at,
                   arrival_verification.code_salt AS arrival_code_salt,
                   arrival_verification.code_expires_at
                     AS arrival_code_expires_at,
                   (
                       arrival_verification.verified_at IS NULL
                       AND arrival_verification.code_expires_at > CURRENT_TIMESTAMP
                       AND (
                           arrival_verification.locked_until IS NULL
                           OR arrival_verification.locked_until <= CURRENT_TIMESTAMP
                       )
                   ) AS arrival_code_active,
                   (
                       arrival_verification.locked_until > CURRENT_TIMESTAMP
                   ) AS arrival_code_locked,
                   arrival_verification.locked_until
                     AS arrival_code_locked_until,
                   worker_application.work_status,
                   worker_application.work_started_at,
                   worker_application.completion_requested_at,
                   worker_application.work_verified_at,
                   (
                       SELECT wn.notification_type
                       FROM worker_notifications AS wn
                       WHERE wn.application_id = worker_application.application_id
                         AND wn.worker_user_id = worker_application.worker_user_id
                       ORDER BY wn.created_at DESC, wn.notification_id DESC
                       LIMIT 1
                   ) AS latest_worker_notification_type,
                   (
                       SELECT wn.created_at
                       FROM worker_notifications AS wn
                       WHERE wn.application_id = worker_application.application_id
                         AND wn.worker_user_id = worker_application.worker_user_id
                       ORDER BY wn.created_at DESC, wn.notification_id DESC
                       LIMIT 1
                   ) AS latest_worker_notification_at,
                   completion_problem.details AS completion_problem_details,
                   completion_problem.reported_at AS completion_problem_reported_at,
                   COALESCE(NULLIF(ep.organization_name, ''), employer.name) AS employer
            FROM jobs AS j
            JOIN users AS employer ON employer.user_id = j.employer_user_id
            LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
            LEFT JOIN applications AS worker_application
              ON worker_application.job_id = j.job_id
             AND worker_application.worker_user_id = %s
            LEFT JOIN job_arrival_verifications AS arrival_verification
              ON arrival_verification.application_id =
                   worker_application.application_id
            LEFT JOIN work_completion_problems AS completion_problem
              ON completion_problem.application_id =
                   worker_application.application_id
            WHERE j.job_id = %s
              AND (
                  (j.status = 'active' AND j.deadline >= CURRENT_DATE)
                  OR worker_application.application_id IS NOT NULL
              )
            """,
            (worker_user_id, job_id),
        )
        job = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    if job is None:
        abort(404)
    if job["application_status"]:
        job["application_status_label"] = APPLICATION_STATUS_LABELS.get(
            job["application_status"], job["application_status"].title()
        )
    job["arrival_verified_at_label"] = _format_timestamp(
        job.get("arrival_verified_at")
    )
    job["arrival_code_locked_until_label"] = _format_timestamp(
        job.get("arrival_code_locked_until")
    )
    if (
        job.get("application_id")
        and job.get("work_status") == "not_started"
        and job.get("arrival_verified_at") is None
    ):
        _prepare_arrival_code_display(job, job_id, job["application_id"])
    job["work_status_label"] = WORK_STATUS_LABELS.get(
        job.get("work_status"), "Not Started"
    )
    job["work_started_at_label"] = _format_timestamp(job.get("work_started_at"))
    job["completion_requested_at_label"] = _format_timestamp(
        job.get("completion_requested_at")
    )
    job["work_verified_at_label"] = _format_timestamp(
        job.get("work_verified_at")
    )
    job["latest_worker_notification_message"] = _worker_notification_message(
        job.get("latest_worker_notification_type")
    )
    job["latest_worker_notification_at_label"] = _format_timestamp(
        job.get("latest_worker_notification_at")
    )
    job["completion_problem_reported_at_label"] = _format_timestamp(
        job.get("completion_problem_reported_at")
    )
    response = current_app.make_response(
        render_template("job_detail.html", job=_format_public_job(job))
    )
    if job.get("application_status") == "hired":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/jobs/<int:job_id>/arrival")
@role_required("worker")
def refresh_worker_arrival_code(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT a.application_id
            FROM applications AS a
            WHERE a.job_id = %s AND a.worker_user_id = %s
              AND a.status = 'hired'
            FOR UPDATE
            """,
            (job_id, session["user_id"]),
        )
        application = cursor.fetchone()
        if application is None:
            connection.rollback()
            abort(404)

        cursor.execute(
            """
            SELECT verified_at, locked_until,
                   (locked_until > CURRENT_TIMESTAMP) AS is_locked
            FROM job_arrival_verifications
            WHERE application_id = %s
            FOR UPDATE
            """,
            (application["application_id"],),
        )
        verification = cursor.fetchone()
        if verification and verification.get("verified_at") is not None:
            connection.commit()
            flash("Your employer has already verified your arrival.", "info")
            return redirect(url_for("job_detail", job_id=job_id))
        if verification and verification.get("is_locked"):
            connection.commit()
            flash(
                "Arrival-code attempts are temporarily locked. Try again after "
                f"{_format_timestamp(verification.get('locked_until'))}.",
                "error",
            )
            return redirect(url_for("job_detail", job_id=job_id))

        cursor.execute(
            """
            INSERT INTO job_arrival_verifications (
                application_id, code_salt, code_expires_at,
                failed_attempts, locked_until, verified_at, verified_by
            )
            VALUES (
                %s, %s,
                TIMESTAMPADD(HOUR, %s, CURRENT_TIMESTAMP),
                0, NULL, NULL, NULL
            )
            ON DUPLICATE KEY UPDATE
                code_salt = VALUES(code_salt),
                code_expires_at = VALUES(code_expires_at),
                locked_until = NULL,
                verified_at = NULL,
                verified_by = NULL
            """,
            (
                application["application_id"],
                secrets.token_bytes(32),
                ARRIVAL_CODE_LIFETIME_HOURS,
            ),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Worker arrival code refresh failed.")
        raise DatabaseConnectionError(
            "Unable to refresh your arrival code."
        ) from None
    finally:
        _close_cursor(cursor)

    flash(
        "A fresh arrival code is ready. Show it to your employer at the job site.",
        "success",
    )
    return redirect(url_for("job_detail", job_id=job_id))


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/arrival/verify"
)
@role_required("employer")
def verify_worker_arrival(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    submitted_code = request.form.get("code", "").strip()
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT a.application_id, j.title AS job_title, j.location,
                   u.name AS worker_name
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS u ON u.user_id = a.worker_user_id
            WHERE a.application_id = %s AND a.job_id = %s
              AND a.status = 'hired'
              AND j.employer_user_id = %s
            FOR UPDATE
            """,
            (application_id, job_id, session["user_id"]),
        )
        application = cursor.fetchone()
        if application is None:
            connection.rollback()
            abort(404)

        cursor.execute(
            """
            SELECT code_salt, code_expires_at, failed_attempts,
                   locked_until, verified_at,
                   (code_expires_at > CURRENT_TIMESTAMP) AS code_is_valid,
                   (locked_until > CURRENT_TIMESTAMP) AS is_locked
            FROM job_arrival_verifications
            WHERE application_id = %s
            FOR UPDATE
            """,
            (application_id,),
        )
        verification = cursor.fetchone()
        if verification and verification.get("verified_at") is not None:
            connection.commit()
            flash("This worker's arrival was already verified.", "info")
            return redirect(url_for("job_applicants", job_id=job_id))
        if verification is None or verification.get("is_locked"):
            connection.rollback()
            flash(
                "Worker Does Not Match This Job Assignment",
                "error",
            )
            return redirect(url_for("job_applicants", job_id=job_id))
        if not verification.get("code_is_valid"):
            connection.rollback()
            flash(
                "This arrival code has expired. Ask the worker to refresh it.",
                "error",
            )
            return redirect(url_for("job_applicants", job_id=job_id))

        expected_code = _arrival_verification_code(
            application_id,
            job_id,
            verification["code_salt"],
        )
        if (
            re.fullmatch(
                rf"[0-9]{{{ARRIVAL_CODE_LENGTH}}}",
                submitted_code,
            ) is None
            or not hmac.compare_digest(submitted_code, expected_code)
        ):
            cursor.execute(
                """
                UPDATE job_arrival_verifications
                SET failed_attempts = LEAST(failed_attempts + 1, %s),
                    locked_until = CASE
                        WHEN failed_attempts + 1 >= %s
                        THEN TIMESTAMPADD(MINUTE, %s, CURRENT_TIMESTAMP)
                        ELSE locked_until
                    END
                WHERE application_id = %s AND verified_at IS NULL
                """,
                (
                    ARRIVAL_CODE_MAX_ATTEMPTS,
                    ARRIVAL_CODE_MAX_ATTEMPTS,
                    ARRIVAL_CODE_LOCKOUT_MINUTES,
                    application_id,
                ),
            )
            connection.commit()
            flash("Worker Does Not Match This Job Assignment", "error")
            return redirect(url_for("job_applicants", job_id=job_id))

        cursor.execute(
            """
            UPDATE job_arrival_verifications
            SET verified_at = CURRENT_TIMESTAMP, verified_by = %s
            WHERE application_id = %s AND verified_at IS NULL
              AND code_expires_at > CURRENT_TIMESTAMP
              AND (locked_until IS NULL OR locked_until <= CURRENT_TIMESTAMP)
            """,
            (session["user_id"], application_id),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash(
                "The arrival code is no longer valid. Ask the worker to refresh it.",
                "error",
            )
            return redirect(url_for("job_applicants", job_id=job_id))

        cursor.execute(
            """
            UPDATE applications
            SET arrival_status = 'arrived', arrived_at = CURRENT_TIMESTAMP
            WHERE application_id = %s AND status = 'hired'
            """,
            (application_id,),
        )
        cursor.execute(
            """
            INSERT INTO arrival_notifications (
                application_id, employer_user_id
            )
            VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE
                employer_user_id = VALUES(employer_user_id),
                created_at = CURRENT_TIMESTAMP
            """,
            (application_id, session["user_id"]),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Employer arrival verification failed.")
        raise DatabaseConnectionError(
            "Unable to verify worker arrival."
        ) from None
    finally:
        _close_cursor(cursor)

    flash(
        f"Job arrival verified: Worker Successfully Verified — "
        f"{application['worker_name']} · "
        f"{application['job_title']} · {application['location']}",
        "success",
    )
    return redirect(url_for("job_applicants", job_id=job_id))


def _lock_hired_work_application(cursor, job_id: int):
    cursor.execute(
        """
        SELECT a.application_id, a.arrival_status, a.arrived_at,
               a.work_status, a.work_started_at, a.completion_requested_at,
               j.employer_user_id
        FROM applications AS a
        JOIN jobs AS j ON j.job_id = a.job_id
        WHERE a.job_id = %s AND a.worker_user_id = %s
          AND a.status = 'hired'
        FOR UPDATE
        """,
        (job_id, session["user_id"]),
    )
    return cursor.fetchone()


@app.post("/jobs/<int:job_id>/work/start")
@role_required("worker")
def start_worker_work(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        application = _lock_hired_work_application(cursor, job_id)
        if application is None:
            connection.rollback()
            abort(404)
        if (
            application["arrival_status"] != "arrived"
            or application["arrived_at"] is None
        ):
            connection.rollback()
            flash(
                "Your employer must verify your arrival before you can start work.",
                "error",
            )
            return redirect(url_for("job_detail", job_id=job_id))
        cursor.execute(
            """
            SELECT verified_at
            FROM job_arrival_verifications
            WHERE application_id = %s
            FOR UPDATE
            """,
            (application["application_id"],),
        )
        arrival_verification = cursor.fetchone()
        if (
            arrival_verification is None
            or arrival_verification.get("verified_at") is None
        ):
            connection.rollback()
            flash(
                "Your employer must verify your arrival before you can start work.",
                "error",
            )
            return redirect(url_for("job_detail", job_id=job_id))
        if application["work_status"] != "not_started":
            connection.rollback()
            flash("Work can only be started once after arrival.", "error")
            return redirect(url_for("job_detail", job_id=job_id))

        cursor.execute(
            """
            UPDATE applications
            SET work_status = 'in_progress',
                work_started_at = CURRENT_TIMESTAMP
            WHERE application_id = %s AND status = 'hired'
              AND arrival_status = 'arrived'
              AND work_status = 'not_started'
              AND work_started_at IS NULL
              AND completion_requested_at IS NULL
              AND EXISTS (
                  SELECT 1
                  FROM job_arrival_verifications AS av
                  WHERE av.application_id = applications.application_id
                    AND av.verified_at IS NOT NULL
              )
            """,
            (application["application_id"],),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("Your work status changed. Reload and try again.", "error")
            return redirect(url_for("job_detail", job_id=job_id))
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Worker work start update failed.")
        raise DatabaseConnectionError(
            "Unable to start work."
        ) from None
    finally:
        _close_cursor(cursor)

    flash("Work started. Your employer can see that it is in progress.", "success")
    return redirect(url_for("job_detail", job_id=job_id))


@app.post("/jobs/<int:job_id>/work/complete")
@role_required("worker")
def request_worker_work_completion(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        application = _lock_hired_work_application(cursor, job_id)
        if application is None:
            connection.rollback()
            abort(404)
        if (
            application["arrival_status"] != "arrived"
            or application["arrived_at"] is None
        ):
            connection.rollback()
            flash("Confirm your arrival before requesting completion.", "error")
            return redirect(url_for("job_detail", job_id=job_id))
        if application["work_status"] != "in_progress":
            connection.rollback()
            if application["work_status"] == "completion_pending_verification":
                flash(
                    "Your completion request is already awaiting verification.",
                    "info",
                )
            else:
                flash("Start work before requesting completion.", "error")
            return redirect(url_for("job_detail", job_id=job_id))

        cursor.execute(
            """
            UPDATE applications
            SET work_status = 'completion_pending_verification',
                completion_requested_at = CURRENT_TIMESTAMP
            WHERE application_id = %s AND status = 'hired'
              AND arrival_status = 'arrived'
              AND work_status = 'in_progress'
              AND work_started_at IS NOT NULL
              AND completion_requested_at IS NULL
            """,
            (application["application_id"],),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("Your work status changed. Reload and try again.", "error")
            return redirect(url_for("job_detail", job_id=job_id))

        cursor.execute(
            """
            INSERT INTO completion_notifications (
                application_id, employer_user_id
            )
            VALUES (%s, %s)
            """,
            (application["application_id"], application["employer_user_id"]),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Worker completion request failed.")
        raise DatabaseConnectionError(
            "Unable to submit work completion."
        ) from None
    finally:
        _close_cursor(cursor)

    flash(
        "Completion submitted. Your employer has been notified for verification.",
        "success",
    )
    return redirect(url_for("job_detail", job_id=job_id))


@app.post("/jobs/<int:job_id>/apply")
@role_required("worker")
def apply_to_job(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    user_id = session["user_id"]
    connection = get_db_connection()
    cursor = connection.cursor()
    push_notification = None
    try:
        cursor.execute(
            """
            INSERT INTO applications (job_id, worker_user_id)
            SELECT j.job_id, %s
            FROM jobs AS j
            JOIN worker_profiles AS wp ON wp.user_id = %s
            WHERE j.job_id = %s AND j.status = 'active'
              AND j.deadline >= CURRENT_DATE
            """,
            (user_id, user_id, job_id),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("This job is no longer accepting applications.", "error")
            return redirect(url_for("jobs"))
        application_id = cursor.lastrowid
        cursor.execute(
            """
            SELECT a.application_id, j.employer_user_id, j.title AS job_title,
                   worker.name AS worker_name
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS worker ON worker.user_id = a.worker_user_id
            WHERE a.application_id = %s AND a.worker_user_id = %s
            """,
            (application_id, user_id),
        )
        application = cursor.fetchone()
        if application is None:
            connection.rollback()
            current_app.logger.error(
                "WorkConnect could not find the new application notification context."
            )
            raise DatabaseConnectionError(
                "Unable to complete the job application."
            )
        title = "New job application"
        body = f"{application['worker_name']} applied for {application['job_title']}."
        notification_id = _insert_application_notification(
            cursor,
            application["employer_user_id"],
            application["application_id"],
            "application_received",
            title,
            body,
        )
        connection.commit()
        push_notification = (
            application["employer_user_id"],
            notification_id,
            title,
            body,
        )
    except mysql.connector.IntegrityError as error:
        _rollback(connection)
        if error.errno == 1062:
            flash("You have already applied for this job.", "info")
            return redirect(url_for("worker_dashboard"))
        current_app.logger.error("WorkConnect application submission failed.")
        raise DatabaseConnectionError(
            "Unable to submit the job application."
        ) from None
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect application submission failed.")
        raise DatabaseConnectionError(
            "Unable to submit the job application."
        ) from None
    finally:
        _close_cursor(cursor)

    if push_notification is not None:
        _send_push_notification(*push_notification)
    flash("Your application has been submitted.", "success")
    return redirect(url_for("worker_dashboard"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(
            _dashboard_url(session["account_type"], session.get("is_admin", False))
        )

    if request.method == "GET":
        requested_account_type = request.args.get("account_type", "")
        account_type = (
            requested_account_type
            if requested_account_type in {"worker", "employer"}
            else ""
        )
        return render_template("register.html", account_type=account_type)

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    account_type = request.form.get("account_type", "")

    form_data = {"name": name, "email": email, "account_type": account_type}
    if not _valid_csrf_token():
        return render_template(
            "register.html",
            **form_data,
            error="Your form session expired. Reload the page and try again.",
        ), 400
    if not name or len(name) > 120:
        error = "Enter a name between 1 and 120 characters."
    elif len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        error = "Enter a valid email address."
    elif len(password) < 8 or len(password) > 128:
        error = "Your password must be between 8 and 128 characters."
    elif account_type not in {"worker", "employer"}:
        error = "Choose whether you are registering as a worker or employer."
    else:
        error = None

    if error:
        return render_template("register.html", **form_data, error=error), 400

    photo_upload = request.files.get("profile_photo")
    profile_photo = None
    if account_type == "worker":
        profile_photo, error = _read_worker_profile_photo(photo_upload)
    elif photo_upload is not None and photo_upload.filename:
        error = "Profile photos are only available for worker accounts."
    if error:
        return render_template("register.html", **form_data, error=error), 400

    connection = get_db_connection()
    profile_photo_path = None
    store_photo_in_db = False
    stored_on_disk = False
    cursor = None
    try:
        if account_type == "worker" and profile_photo is not None:
            profile_photo_path, store_photo_in_db = (
                _prepare_worker_profile_photo_storage(profile_photo)
            )
            stored_on_disk = not store_photo_in_db
            if store_photo_in_db:
                _prepare_worker_profile_photos_table(connection)

        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, account_type)
            VALUES (%s, %s, %s, %s)
            """,
            (name, email, generate_password_hash(password), account_type),
        )
        user_id = cursor.lastrowid
        if account_type == "worker":
            cursor.execute(
                """
                INSERT INTO worker_profiles (user_id, profile_photo_path)
                VALUES (%s, %s)
                """,
                (user_id, profile_photo_path),
            )
            if store_photo_in_db:
                _save_worker_profile_photo_in_db(
                    cursor, user_id, profile_photo_path, profile_photo
                )
        else:
            cursor.execute(
                "INSERT INTO employer_profiles (user_id) VALUES (%s)", (user_id,)
            )
        connection.commit()
    except OSError:
        _rollback(connection)
        if stored_on_disk:
            _delete_worker_profile_photo(profile_photo_path)
        current_app.logger.error("WorkConnect could not store a registration profile photo.")
        return render_template(
            "register.html",
            **form_data,
            error="The profile photo could not be saved. Please try again.",
        ), 503
    except mysql.connector.IntegrityError:
        _rollback(connection)
        if stored_on_disk:
            _delete_worker_profile_photo(profile_photo_path)
        current_app.logger.info("WorkConnect registration rejected by a database constraint.")
        return render_template(
            "register.html",
            **form_data,
            error="Unable to create an account with those details. Please check the form and try again.",
        ), 400
    except mysql.connector.Error:
        _rollback(connection)
        if stored_on_disk:
            _delete_worker_profile_photo(profile_photo_path)
        current_app.logger.error("WorkConnect registration database operation failed.")
        raise DatabaseConnectionError(
            "Unable to complete WorkConnect registration."
        ) from None
    finally:
        if cursor is not None:
            _close_cursor(cursor)

    _create_session(user_id, account_type)
    return redirect(_dashboard_url(account_type))


def _safe_local_redirect_url(target: str) -> str | None:
    if (
        not isinstance(target, str)
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or any(ord(character) < 32 or ord(character) == 127 for character in target)
    ):
        return None
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return None
    return target


@app.route("/login", methods=["GET", "POST"])
def login():
    next_url = _safe_local_redirect_url(request.values.get("next", ""))
    if session.get("user_id"):
        return redirect(
            next_url
            or _dashboard_url(session["account_type"], session.get("is_admin", False))
        )

    if request.method == "GET":
        return render_template("login.html", next_url=next_url)

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not _valid_csrf_token():
        return render_template(
            "login.html",
            email=email,
            next_url=next_url,
            error="Your form session expired. Reload the page and try again.",
        ), 400
    if (
        len(email) > 254
        or not EMAIL_PATTERN.fullmatch(email)
        or not password
        or len(password) > 128
    ):
        return render_template(
            "login.html", email=email, next_url=next_url, error=LOGIN_ERROR
        ), 400

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT user_id, account_type, password_hash, is_admin
            FROM users
            WHERE email = %s
            """,
            (email,),
        )
        user = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    password_hash = (
        user["password_hash"] if user is not None else DUMMY_PASSWORD_HASH
    )
    try:
        password_matches = check_password_hash(password_hash, password)
    except (TypeError, ValueError):
        current_app.logger.error("A stored WorkConnect password hash is invalid.")
        password_matches = False

    if user is None or not password_matches:
        return render_template(
            "login.html", email=email, next_url=next_url, error=LOGIN_ERROR
        ), 400

    is_admin = bool(user.get("is_admin", False))
    _create_session(user["user_id"], user["account_type"], is_admin)
    return redirect(
        next_url or _dashboard_url(user["account_type"], is_admin)
    )


@app.post("/logout")
def logout():
    if not _valid_csrf_token():
        abort(400)
    session.clear()
    return redirect(url_for("home"))


def _notification_api_auth_error():
    if not session.get("user_id"):
        return jsonify(error="Sign in to manage notifications."), 401
    if session.get("account_type") not in {"worker", "employer"}:
        return jsonify(error="You are not authorized to manage notifications."), 403
    return None


@app.get("/notifications/push/config")
def push_notification_config():
    auth_error = _notification_api_auth_error()
    if auth_error is not None:
        return auth_error

    try:
        settings = _web_push_settings()
    except WebPushConfigurationError as error:
        current_app.logger.error("Web Push configuration is invalid.")
        response = jsonify(configured=False, error=str(error))
        response.status_code = 503
    else:
        if settings is None:
            response = jsonify(
                configured=False,
                error=(
                    "Browser push is not configured. Set VAPID_PUBLIC_KEY, "
                    "VAPID_PRIVATE_KEY, and VAPID_SUBJECT on the server."
                ),
            )
        else:
            response = jsonify(configured=True, public_key=settings[0])
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/notifications/push/subscribe")
def save_push_subscription():
    auth_error = _notification_api_auth_error()
    if auth_error is not None:
        return auth_error
    if not _valid_csrf_token():
        return jsonify(error="Your form session expired. Reload and try again."), 400
    subscription = _validated_push_subscription(request.get_json(silent=True))
    if subscription is None:
        return jsonify(error="The browser returned an invalid push subscription."), 400
    try:
        settings = _web_push_settings()
    except WebPushConfigurationError as error:
        current_app.logger.error("Web Push configuration is invalid.")
        return jsonify(error=str(error)), 503
    if settings is None:
        return jsonify(
            error=(
                "Browser push is not configured. Set VAPID_PUBLIC_KEY, "
                "VAPID_PRIVATE_KEY, and VAPID_SUBJECT on the server."
            )
        ), 503

    endpoint, p256dh, auth = subscription
    endpoint_hash = hashlib.sha256(endpoint.encode("utf-8")).digest()
    connection = get_db_connection()
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO push_subscriptions (
                user_id, endpoint_hash, endpoint, p256dh, auth
            )
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                user_id = VALUES(user_id),
                endpoint = VALUES(endpoint),
                p256dh = VALUES(p256dh),
                auth = VALUES(auth),
                updated_at = CURRENT_TIMESTAMP
            """,
            (session["user_id"], endpoint_hash, endpoint, p256dh, auth),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect could not save a push subscription.")
        return jsonify(error="WorkConnect could not save this device subscription."), 500
    finally:
        _close_cursor(cursor)

    return jsonify(saved=True)


@app.post("/notifications/push/unsubscribe")
def delete_push_subscription():
    auth_error = _notification_api_auth_error()
    if auth_error is not None:
        return auth_error
    if not _valid_csrf_token():
        return jsonify(error="Your form session expired. Reload and try again."), 400

    data = request.get_json(silent=True)
    endpoint = data.get("endpoint") if isinstance(data, dict) else None
    if (
        not isinstance(endpoint, str)
        or len(endpoint) > 2048
        or _validated_push_subscription(data) is None
    ):
        return jsonify(error="The browser returned an invalid push subscription."), 400

    endpoint_hash = hashlib.sha256(endpoint.encode("utf-8")).digest()
    connection = get_db_connection()
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            DELETE FROM push_subscriptions
            WHERE user_id = %s AND endpoint_hash = %s
            """,
            (session["user_id"], endpoint_hash),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect could not remove a push subscription.")
        return jsonify(error="WorkConnect could not remove this device subscription."), 500
    finally:
        _close_cursor(cursor)

    return jsonify(removed=True)


@app.get("/notifications/unread-count")
def unread_notification_count():
    auth_error = _notification_api_auth_error()
    if auth_error is not None:
        return auth_error

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT COUNT(*) AS unread_count
            FROM notifications
            WHERE user_id = %s AND read_at IS NULL
            """,
            (session["user_id"],),
        )
        result = cursor.fetchone()
    except mysql.connector.Error as error:
        current_app.logger.error(
            "WorkConnect could not load unread notifications "
            "(mysql_errno=%s, sqlstate=%s).",
            getattr(error, "errno", None),
            getattr(error, "sqlstate", None),
        )
        return jsonify(error="Notification count is temporarily unavailable."), 500
    finally:
        _close_cursor(cursor)

    response = jsonify(unread_count=int(result["unread_count"]))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/notifications")
def notification_history():
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT notification_id, notification_type, title, body,
                   created_at, read_at
            FROM notifications
            WHERE user_id = %s
            ORDER BY created_at DESC, notification_id DESC
            LIMIT 100
            """,
            (session["user_id"],),
        )
        notifications = cursor.fetchall()
        cursor.execute(
            """
            SELECT COUNT(*) AS unread_count
            FROM notifications
            WHERE user_id = %s AND read_at IS NULL
            """,
            (session["user_id"],),
        )
        unread_count = int(cursor.fetchone()["unread_count"])
    except mysql.connector.Error as error:
        current_app.logger.error(
            "WorkConnect could not load notification history "
            "(mysql_errno=%s, sqlstate=%s).",
            getattr(error, "errno", None),
            getattr(error, "sqlstate", None),
        )
        raise DatabaseConnectionError(
            "Unable to load notification history."
        ) from None
    finally:
        _close_cursor(cursor)

    response = current_app.make_response(
        render_template(
            "notifications.html",
            notifications=notifications,
            unread_count=unread_count,
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/notifications/<int:notification_id>/open")
def open_notification(notification_id: int):
    if not session.get("user_id"):
        return redirect(
            url_for(
                "login",
                next=url_for(
                    "open_notification", notification_id=notification_id
                ),
            )
        )
    account_type = session.get("account_type")
    if account_type not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT n.notification_type, a.job_id, a.worker_user_id,
                   j.employer_user_id
            FROM notifications AS n
            JOIN applications AS a ON a.application_id = n.application_id
            JOIN jobs AS j ON j.job_id = a.job_id
            WHERE n.notification_id = %s AND n.user_id = %s
            """,
            (notification_id, session["user_id"]),
        )
        notification = cursor.fetchone()
        if notification is None:
            abort(404)
        if (
            notification["notification_type"] == "application_received"
            and account_type == "employer"
            and notification["employer_user_id"] == session["user_id"]
        ):
            target = url_for("job_applicants", job_id=notification["job_id"])
        elif (
            notification["notification_type"] == "application_status_changed"
            and account_type == "worker"
            and notification["worker_user_id"] == session["user_id"]
        ):
            target = url_for("job_detail", job_id=notification["job_id"])
        else:
            abort(404)

        cursor.execute(
            """
            UPDATE notifications
            SET read_at = COALESCE(read_at, CURRENT_TIMESTAMP)
            WHERE notification_id = %s AND user_id = %s
            """,
            (notification_id, session["user_id"]),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect could not mark a notification as read.")
        raise DatabaseConnectionError(
            "Unable to open this notification."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(target)


@app.get("/service-worker.js")
def service_worker():
    response = current_app.make_response(
        send_file(
            PROJECT_ROOT / "static" / "service-worker.js",
            mimetype="application/javascript",
        )
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/worker/dashboard")
@role_required("worker")
def worker_dashboard():
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.user_id, u.name, wp.location, wp.skills,
                   wp.profile_photo_path, wp.verification_status,
                   wp.verification_rejection_reason,
                   wp.verification_reviewed_at
            FROM users AS u
            JOIN worker_profiles AS wp ON wp.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'worker'
            """,
            (session["user_id"],),
        )
        worker = cursor.fetchone()
        if worker is None:
            abort(404)

        worker["skills"] = [
            skill.strip()
            for skill in (worker["skills"] or "").split(",")
            if skill.strip()
        ]

        cursor.execute(
            """
            SELECT a.job_id, j.title AS job_title,
                   COALESCE(NULLIF(ep.organization_name, ''), employer.name) AS employer,
                   a.applied_at, a.status
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS employer ON employer.user_id = j.employer_user_id
            LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
            WHERE a.worker_user_id = %s
            ORDER BY a.applied_at DESC
            """,
            (session["user_id"],),
        )
        applications = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    for application in applications:
        application["status"] = APPLICATION_STATUS_LABELS.get(
            application["status"], application["status"]
        )
        application["applied_at"] = application["applied_at"].strftime("%b %d, %Y")

    return render_template(
        "worker_dashboard.html", worker=worker, applications=applications
    )


@app.post("/worker/verification")
@role_required("worker")
def submit_worker_verification():
    if not _valid_csrf_token():
        abort(400)

    document_data, error = _read_verification_document(
        request.files.get("verification_document")
    )
    if error:
        flash(error, "error")
        return redirect(url_for("worker_dashboard") + "#profile-verification")
    if document_data is None:
        flash("Choose an identity document to submit.", "error")
        return redirect(url_for("worker_dashboard") + "#profile-verification")

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    document_path = None
    try:
        cursor.execute(
            """
            SELECT verification_status
            FROM worker_profiles
            WHERE user_id = %s
            FOR UPDATE
            """,
            (session["user_id"],),
        )
        worker = cursor.fetchone()
        if worker is None:
            _rollback(connection)
            abort(404)
        if worker["verification_status"] == "pending":
            _rollback(connection)
            flash("Your verification request is already being reviewed.", "error")
            return redirect(url_for("worker_dashboard") + "#profile-verification")
        if worker["verification_status"] == "verified":
            _rollback(connection)
            flash("Your profile is already verified.", "error")
            return redirect(url_for("worker_dashboard") + "#profile-verification")

        document_bytes, extension = document_data
        document_path = _store_private_upload(
            document_bytes,
            extension,
            VERIFICATION_DOCUMENT_UPLOAD_DIR,
            VERIFICATION_DOCUMENT_STORAGE_KEY,
        )
        cursor.execute(
            """
            UPDATE worker_profiles
            SET verification_status = 'pending',
                verification_document_path = %s,
                verification_rejection_reason = NULL,
                verification_submitted_at = CURRENT_TIMESTAMP,
                verification_reviewed_by = NULL,
                verification_reviewed_at = NULL
            WHERE user_id = %s
            """,
            (document_path, session["user_id"]),
        )
        connection.commit()
    except OSError:
        _rollback(connection)
        _delete_identity_document(document_path)
        current_app.logger.error("WorkConnect could not store an identity document.")
        flash("The identity document could not be saved. Please try again.", "error")
        return redirect(url_for("worker_dashboard") + "#profile-verification")
    except mysql.connector.Error:
        _rollback(connection)
        _delete_identity_document(document_path)
        current_app.logger.error("WorkConnect identity verification submission failed.")
        raise DatabaseConnectionError(
            "Unable to submit the verification request."
        ) from None
    finally:
        _close_cursor(cursor)

    flash("Your identity document was submitted for review.", "success")
    return redirect(url_for("worker_dashboard") + "#profile-verification")


@app.get("/admin/verifications")
@admin_required
def admin_verifications():
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.user_id, u.name, u.email, wp.verification_submitted_at
            FROM worker_profiles AS wp
            JOIN users AS u ON u.user_id = wp.user_id
            WHERE wp.verification_status = 'pending'
            ORDER BY wp.verification_submitted_at ASC
            """
        )
        verification_requests = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    response = current_app.make_response(
        render_template(
            "admin_verifications.html",
            verification_requests=verification_requests,
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/admin/verifications/<int:worker_user_id>/document")
@admin_required
def admin_verification_document(worker_user_id: int):
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT verification_status, verification_document_path
            FROM worker_profiles
            WHERE user_id = %s
            """,
            (worker_user_id,),
        )
        verification = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    if not verification or verification["verification_status"] != "pending":
        abort(404)
    document_path = verification["verification_document_path"]
    document_file = _identity_document_file(document_path)
    if document_file is None or not document_file.is_file():
        abort(404)

    mimetype = (
        "application/pdf"
        if document_file.suffix == ".pdf"
        else {
            ".jpg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }[document_file.suffix]
    )
    response = send_file(
        document_file,
        mimetype=mimetype,
        as_attachment=True,
        download_name=f"worker-{worker_user_id}-verification{document_file.suffix}",
        conditional=False,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@app.post("/admin/verifications/<int:worker_user_id>")
@admin_required
def review_worker_verification(worker_user_id: int):
    if not _valid_csrf_token():
        abort(400)

    decision = request.form.get("decision", "")
    reason = request.form.get("rejection_reason", "").strip()
    if decision not in {"approve", "reject"}:
        flash("Choose whether to approve or reject this request.", "error")
        return redirect(url_for("admin_verifications"))
    if decision == "reject" and (not reason or len(reason) > 1000):
        flash("Enter a rejection reason of 1 to 1000 characters.", "error")
        return redirect(url_for("admin_verifications"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    document_path = None
    try:
        cursor.execute(
            """
            SELECT verification_status, verification_document_path
            FROM worker_profiles
            WHERE user_id = %s
            FOR UPDATE
            """,
            (worker_user_id,),
        )
        verification = cursor.fetchone()
        if verification is None:
            _rollback(connection)
            abort(404)
        if verification["verification_status"] != "pending":
            _rollback(connection)
            flash("This verification request is no longer pending.", "error")
            return redirect(url_for("admin_verifications"))

        document_path = verification["verification_document_path"]
        document_file = _identity_document_file(document_path)
        if document_file is None or not document_file.is_file():
            _rollback(connection)
            flash("The submitted identity document is unavailable.", "error")
            return redirect(url_for("admin_verifications"))
        status = "verified" if decision == "approve" else "not_verified"
        rejection_reason = None if decision == "approve" else reason
        cursor.execute(
            """
            UPDATE worker_profiles
            SET verification_status = %s,
                verification_document_path = NULL,
                verification_rejection_reason = %s,
                verification_reviewed_by = %s,
                verification_reviewed_at = CURRENT_TIMESTAMP
            WHERE user_id = %s AND verification_status = 'pending'
            """,
            (
                status,
                rejection_reason,
                session["user_id"],
                worker_user_id,
            ),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect verification review failed.")
        raise DatabaseConnectionError(
            "Unable to save the verification decision."
        ) from None
    finally:
        _close_cursor(cursor)

    _delete_identity_document(document_path)
    flash(
        "Worker verification approved."
        if decision == "approve"
        else "Worker verification rejected.",
        "success",
    )
    return redirect(url_for("admin_verifications"))


@app.get("/worker/hired-jobs")
@role_required("worker")
def worker_hired_jobs():
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT a.application_id, j.job_id, j.employer_user_id,
                   j.title, j.daily_wage,
                   j.working_hours, j.location, a.updated_at AS hired_at, a.status,
                   a.arrival_status, a.arrived_at, a.work_status,
                   arrival_verification.verified_at AS arrival_verified_at,
                   a.work_started_at, a.completion_requested_at,
                   a.work_verified_at,
                   (
                       SELECT wn.notification_type
                       FROM worker_notifications AS wn
                       WHERE wn.application_id = a.application_id
                         AND wn.worker_user_id = a.worker_user_id
                       ORDER BY wn.created_at DESC, wn.notification_id DESC
                       LIMIT 1
                   ) AS latest_worker_notification_type,
                   (
                       SELECT wn.created_at
                       FROM worker_notifications AS wn
                       WHERE wn.application_id = a.application_id
                         AND wn.worker_user_id = a.worker_user_id
                       ORDER BY wn.created_at DESC, wn.notification_id DESC
                       LIMIT 1
                   ) AS latest_worker_notification_at,
                   completion_problem.details AS completion_problem_details,
                   completion_problem.reported_at AS completion_problem_reported_at,
                   COALESCE(NULLIF(ep.organization_name, ''), employer.name)
                     AS employer,
                   employer.email AS employer_email,
                   p.payment_id, p.amount AS payment_amount,
                   p.payment_method, p.status AS payment_status,
                   p.transaction_id, p.gateway_order_id, p.paid_at,
                   p.employer_marked_paid_at,
                   (
                       SELECT COUNT(*)
                       FROM chat_messages AS cm
                       WHERE cm.application_id = a.application_id
                         AND cm.recipient_user_id = a.worker_user_id
                         AND cm.read_at IS NULL
                   ) AS unread_count
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS employer ON employer.user_id = j.employer_user_id
            LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
            LEFT JOIN job_arrival_verifications AS arrival_verification
              ON arrival_verification.application_id = a.application_id
            LEFT JOIN work_completion_problems AS completion_problem
              ON completion_problem.application_id = a.application_id
            LEFT JOIN work_payments AS p
              ON p.application_id = a.application_id
            WHERE a.worker_user_id = %s AND a.status = 'hired'
            ORDER BY a.updated_at DESC, a.application_id DESC
            """,
            (session["user_id"],),
        )
        hired_jobs = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    for hired_job in hired_jobs:
        hired_job["salary"] = f"₹{Decimal(str(hired_job['daily_wage'])):,.2f} / day"
        hired_job["hired_at"] = hired_job["hired_at"].strftime("%b %d, %Y")
        hired_job["status_label"] = APPLICATION_STATUS_LABELS.get(
            hired_job["status"], hired_job["status"].title()
        )
        hired_job["arrival_status_label"] = (
            "Employer-verified check-in"
            if hired_job.get("arrival_verified_at") is not None
            else (
                "Legacy arrival (not check-in verified)"
                if hired_job.get("work_status") != "not_started"
                else "Awaiting employer check-in"
            )
        )
        hired_job["arrived_at_label"] = _format_timestamp(
            hired_job.get("arrival_verified_at")
        )
        hired_job["work_status_label"] = WORK_STATUS_LABELS.get(
            hired_job.get("work_status"), "Not Started"
        )
        hired_job["work_started_at_label"] = _format_timestamp(
            hired_job.get("work_started_at")
        )
        hired_job["completion_requested_at_label"] = _format_timestamp(
            hired_job.get("completion_requested_at")
        )
        hired_job["work_verified_at_label"] = _format_timestamp(
            hired_job.get("work_verified_at")
        )
        hired_job["latest_worker_notification_message"] = (
            _worker_notification_message(
                hired_job.get("latest_worker_notification_type")
            )
        )
        hired_job["latest_worker_notification_at_label"] = _format_timestamp(
            hired_job.get("latest_worker_notification_at")
        )
        hired_job["completion_problem_reported_at_label"] = _format_timestamp(
            hired_job.get("completion_problem_reported_at")
        )
        hired_job["payment_amount_label"] = (
            f"₹{Decimal(str(hired_job['payment_amount'])):,.2f}"
            if hired_job.get("payment_amount") is not None
            else None
        )
        hired_job["payment_status_label"] = PAYMENT_STATUS_LABELS.get(
            hired_job.get("payment_status")
        )
        hired_job["payment_method_label"] = PAYMENT_METHOD_LABELS.get(
            hired_job.get("payment_method")
        )
        hired_job["payment_paid_at_label"] = _format_timestamp(
            hired_job.get("paid_at")
        )
        hired_job["payment_marked_paid_at_label"] = _format_timestamp(
            hired_job.get("employer_marked_paid_at")
        )

    response = current_app.make_response(
        render_template("worker_hired_jobs.html", hired_jobs=hired_jobs)
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/employer/dashboard")
@role_required("employer")
def employer_dashboard():
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT COALESCE(NULLIF(ep.organization_name, ''), u.name) AS name
            FROM users AS u
            JOIN employer_profiles AS ep ON ep.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'employer'
            """,
            (session["user_id"],),
        )
        employer = cursor.fetchone()
        if employer is None:
            abort(404)

        cursor.execute(
            """
            SELECT j.job_id AS id, j.title, j.location, j.daily_wage,
                   j.working_hours, j.deadline, COUNT(a.application_id) AS applicant_count
            FROM jobs AS j
            LEFT JOIN applications AS a ON a.job_id = j.job_id
            WHERE j.employer_user_id = %s AND j.status = 'active'
            GROUP BY j.job_id, j.title, j.location, j.daily_wage,
                     j.working_hours, j.deadline
            ORDER BY j.created_at DESC
            """,
            (session["user_id"],),
        )
        active_jobs = cursor.fetchall()

        cursor.execute(
            """
            SELECT notifications.application_id,
                   notifications.notification_type,
                   notifications.created_at, notifications.event_at,
                   notifications.job_id, notifications.job_title,
                   notifications.worker_name
            FROM (
                SELECT n.application_id, 'worker_arrived' AS notification_type,
                       n.created_at, a.arrived_at AS event_at,
                       j.job_id, j.title AS job_title, u.name AS worker_name
                FROM arrival_notifications AS n
                JOIN applications AS a ON a.application_id = n.application_id
                JOIN job_arrival_verifications AS av
                  ON av.application_id = a.application_id
                 AND av.verified_at IS NOT NULL
                JOIN jobs AS j ON j.job_id = a.job_id
                JOIN users AS u ON u.user_id = a.worker_user_id
                WHERE n.employer_user_id = %s
                UNION ALL
                SELECT n.application_id, 'completion_requested' AS notification_type,
                       n.created_at, a.completion_requested_at AS event_at,
                       j.job_id, j.title AS job_title, u.name AS worker_name
                FROM completion_notifications AS n
                JOIN applications AS a ON a.application_id = n.application_id
                JOIN jobs AS j ON j.job_id = a.job_id
                JOIN users AS u ON u.user_id = a.worker_user_id
                WHERE n.employer_user_id = %s
            ) AS notifications
            ORDER BY notifications.created_at DESC,
                     notifications.application_id DESC
            LIMIT 20
            """,
            (session["user_id"], session["user_id"]),
        )
        employer_notifications = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.application_id, a.job_id, a.completion_requested_at,
                   j.title AS job_title, j.description, j.daily_wage,
                   j.working_hours, j.location, j.work_address,
                   u.name AS worker_name,
                   completion_problem.details AS problem_details,
                   completion_problem.reported_at AS problem_reported_at
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS u ON u.user_id = a.worker_user_id
            LEFT JOIN work_completion_problems AS completion_problem
              ON completion_problem.application_id = a.application_id
            WHERE j.employer_user_id = %s
              AND a.status = 'hired'
              AND a.work_status = 'completion_pending_verification'
            ORDER BY a.completion_requested_at ASC, a.application_id ASC
            """,
            (session["user_id"],),
        )
        pending_work_verifications = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.application_id, a.job_id, a.completion_requested_at,
                   a.work_verified_at, j.title AS job_title, j.daily_wage,
                   j.working_hours, j.location, u.name AS worker_name,
                   p.payment_id, p.amount AS payment_amount,
                   p.payment_method, p.status AS payment_status,
                   p.transaction_id, p.gateway_order_id, p.paid_at,
                   p.employer_marked_paid_at, p.updated_at AS payment_updated_at
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS u ON u.user_id = a.worker_user_id
            LEFT JOIN work_payments AS p
              ON p.application_id = a.application_id
            LEFT JOIN (
              SELECT payment_id
              FROM work_payments
              WHERE employer_user_id = %s AND status = 'completed'
              ORDER BY paid_at DESC, payment_id DESC
              LIMIT 20
            ) AS recent_completed_payment
              ON recent_completed_payment.payment_id = p.payment_id
            WHERE j.employer_user_id = %s
              AND a.status = 'hired'
              AND a.work_status = 'completed'
              AND (
                p.status IS NULL
                OR p.status <> 'completed'
                OR recent_completed_payment.payment_id IS NOT NULL
              )
            ORDER BY CASE WHEN p.status = 'completed' THEN 1 ELSE 0 END,
                     COALESCE(p.updated_at, a.work_verified_at) DESC,
                     a.application_id DESC
            """,
            (session["user_id"], session["user_id"]),
        )
        completed_work_history = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    for notification in employer_notifications:
        notification["event_at_label"] = _format_timestamp(
            notification.get("event_at")
        )
    for pending_work in pending_work_verifications:
        pending_work["completion_requested_at_label"] = _format_timestamp(
            pending_work.get("completion_requested_at")
        )
        pending_work["problem_reported_at_label"] = _format_timestamp(
            pending_work.get("problem_reported_at")
        )
        pending_work["daily_wage_label"] = (
            f"₹{Decimal(str(pending_work['daily_wage'])):,.2f} / day"
        )
    for completed_work in completed_work_history:
        completed_work["completion_requested_at_label"] = _format_timestamp(
            completed_work.get("completion_requested_at")
        )
        completed_work["work_verified_at_label"] = _format_timestamp(
            completed_work.get("work_verified_at")
        )
        completed_work["daily_wage_label"] = (
            f"₹{Decimal(str(completed_work['daily_wage'])):,.2f} / day"
        )
        completed_work["payment_amount_label"] = (
            f"₹{Decimal(str(completed_work['payment_amount'])):,.2f}"
            if completed_work.get("payment_amount") is not None
            else "Payment record unavailable"
        )
        completed_work["payment_status_label"] = PAYMENT_STATUS_LABELS.get(
            completed_work.get("payment_status"), "Payment record unavailable"
        )
        completed_work["payment_method_label"] = PAYMENT_METHOD_LABELS.get(
            completed_work.get("payment_method"), "Payment method unavailable"
        )
        completed_work["payment_paid_at_label"] = _format_timestamp(
            completed_work.get("paid_at")
        )
        completed_work["payment_marked_paid_at_label"] = _format_timestamp(
            completed_work.get("employer_marked_paid_at")
        )
        completed_work["payment_updated_at_label"] = _format_timestamp(
            completed_work.get("payment_updated_at")
        )

    response = current_app.make_response(
        render_template(
            "employer_dashboard.html",
            employer=employer,
            active_jobs=active_jobs,
            employer_notifications=employer_notifications,
            pending_work_verifications=pending_work_verifications,
            completed_work_history=completed_work_history,
            razorpay_enabled=_razorpay_configured(),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/employer/jobs/<int:job_id>/applicants")
@role_required("employer")
def job_applicants(job_id: int):
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT job_id AS id, title, location, status
            FROM jobs
            WHERE job_id = %s AND employer_user_id = %s
            """,
            (job_id, session["user_id"]),
        )
        job = cursor.fetchone()
        if job is None:
            abort(404)

        cursor.execute(
            """
            SELECT a.application_id AS id, u.user_id AS worker_user_id,
                   u.name, u.email, wp.location, wp.skills,
                   wp.profile_photo_path, wp.verification_status,
                   a.applied_at, a.status,
                   a.arrival_status, a.arrived_at, a.work_status,
                   arrival_verification.verified_at AS arrival_verified_at,
                   a.work_started_at, a.completion_requested_at,
                   a.work_verified_at,
                   completion_problem.details AS completion_problem_details,
                   completion_problem.reported_at AS completion_problem_reported_at,
                   (
                       SELECT COUNT(*)
                       FROM chat_messages AS cm
                       WHERE cm.application_id = a.application_id
                         AND cm.recipient_user_id = j.employer_user_id
                         AND cm.read_at IS NULL
                   ) AS unread_count
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS u ON u.user_id = a.worker_user_id
            JOIN worker_profiles AS wp ON wp.user_id = u.user_id
            LEFT JOIN job_arrival_verifications AS arrival_verification
              ON arrival_verification.application_id = a.application_id
            LEFT JOIN work_completion_problems AS completion_problem
              ON completion_problem.application_id = a.application_id
            WHERE a.job_id = %s AND j.employer_user_id = %s
            ORDER BY a.applied_at DESC
            """,
            (job_id, session["user_id"]),
        )
        applicants = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    for applicant in applicants:
        applicant["status_label"] = APPLICATION_STATUS_LABELS.get(
            applicant["status"], applicant["status"].title()
        )
        applicant["applied_at"] = applicant["applied_at"].strftime("%b %d, %Y")
        applicant["arrival_status_label"] = (
            "Employer-verified check-in"
            if applicant.get("arrival_verified_at") is not None
            else "Not checked in"
        )
        applicant["arrived_at_label"] = _format_timestamp(
            applicant.get("arrival_verified_at")
        )
        applicant["work_status_label"] = WORK_STATUS_LABELS.get(
            applicant.get("work_status"), "Not Started"
        )
        applicant["work_started_at_label"] = _format_timestamp(
            applicant.get("work_started_at")
        )
        applicant["completion_requested_at_label"] = _format_timestamp(
            applicant.get("completion_requested_at")
        )
        applicant["work_verified_at_label"] = _format_timestamp(
            applicant.get("work_verified_at")
        )
        applicant["completion_problem_reported_at_label"] = _format_timestamp(
            applicant.get("completion_problem_reported_at")
        )
    attendance_history = sorted(
        (
            applicant
            for applicant in applicants
            if applicant.get("arrival_verified_at") is not None
        ),
        key=lambda applicant: applicant["arrival_verified_at"],
        reverse=True,
    )

    return render_template(
        "employer_applicants.html",
        job=job,
        applicants=applicants,
        attendance_history=attendance_history,
        application_statuses=APPLICATION_STATUSES,
        application_status_labels=APPLICATION_STATUS_LABELS,
    )


@app.post(
    "/employer/jobs/<int:job_id>/applicants/<int:application_id>/status"
)
@role_required("employer")
def update_application_status(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    new_status = request.form.get("status", "").strip()
    if new_status not in APPLICATION_STATUSES:
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    push_notification = None
    try:
        cursor.execute(
            """
            SELECT a.application_id, a.worker_user_id, a.status,
                   a.work_status, a.arrival_status, j.title AS job_title
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            WHERE a.application_id = %s AND a.job_id = %s
              AND j.employer_user_id = %s
            FOR UPDATE
            """,
            (application_id, job_id, session["user_id"]),
        )
        previous_application = cursor.fetchone()
        if previous_application is None:
            connection.rollback()
            abort(404)

        cursor.execute(
            """
            UPDATE applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            SET a.status = %s,
                a.arrival_status = IF(%s = 'hired', a.arrival_status, 'not_arrived'),
                a.arrived_at = IF(%s = 'hired', a.arrived_at, NULL)
            WHERE a.application_id = %s AND a.job_id = %s
              AND j.employer_user_id = %s
              AND (
                  %s = 'hired'
                  OR (
                      a.work_status = 'not_started'
                      AND a.arrival_status = 'not_arrived'
                  )
              )
            """,
            (
                new_status,
                new_status,
                new_status,
                application_id,
                job_id,
                session["user_id"],
                new_status,
            ),
        )
        status_changed = (
            previous_application["status"] != new_status and cursor.rowcount != 0
        )
        if cursor.rowcount == 0:
            cursor.execute(
                """
                SELECT a.application_id, a.work_status, a.arrival_status
                FROM applications AS a
                JOIN jobs AS j ON j.job_id = a.job_id
                WHERE a.application_id = %s AND a.job_id = %s
                  AND j.employer_user_id = %s
                """,
                (application_id, job_id, session["user_id"]),
            )
            application = cursor.fetchone()
            if application is None:
                connection.rollback()
                abort(404)
            if (
                new_status != "hired"
                and (
                    application.get("work_status", "not_started") != "not_started"
                    or application.get("arrival_status") == "arrived"
                )
            ):
                connection.rollback()
                flash(
                    "This assignment cannot change status after worker arrival has been recorded.",
                    "error",
                )
                return redirect(url_for("job_applicants", job_id=job_id))
        if new_status != "hired":
            cursor.execute(
                "DELETE FROM job_arrival_verifications WHERE application_id = %s",
                (application_id,),
            )
            cursor.execute(
                "DELETE FROM arrival_notifications WHERE application_id = %s",
                (application_id,),
            )
        if new_status == "hired":
            cursor.execute(
                """
                SELECT a.worker_user_id, a.work_status, n.notification_id
                FROM applications AS a
                LEFT JOIN worker_notifications AS n
                  ON n.application_id = a.application_id
                 AND n.notification_type = 'hired'
                WHERE a.application_id = %s AND a.job_id = %s
                  AND a.status = 'hired'
                FOR UPDATE
                """,
                (application_id, job_id),
            )
            hired_application = cursor.fetchone()
            if (
                hired_application is not None
                and hired_application.get("work_status", "not_started")
                == "not_started"
            ):
                _create_arrival_verification_if_missing(
                    cursor,
                    application_id,
                )
            if (
                hired_application is not None
                and hired_application["notification_id"] is None
            ):
                cursor.execute(
                    """
                    INSERT INTO worker_notifications (
                        application_id, worker_user_id, notification_type
                    )
                    VALUES (%s, %s, 'hired')
                    """,
                    (application_id, hired_application["worker_user_id"]),
                )
        if status_changed:
            title = "Application status updated"
            status_label = APPLICATION_STATUS_LABELS.get(
                new_status, new_status.title()
            )
            body = (
                f"Your application for {previous_application['job_title']} "
                f"is now {status_label.lower()}."
            )
            notification_id = _insert_application_notification(
                cursor,
                previous_application["worker_user_id"],
                application_id,
                "application_status_changed",
                title,
                body,
            )
            push_notification = (
                previous_application["worker_user_id"],
                notification_id,
                title,
                body,
            )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect application status update failed.")
        raise DatabaseConnectionError(
            "Unable to update the application status."
        ) from None
    finally:
        _close_cursor(cursor)

    if push_notification is not None:
        _send_push_notification(*push_notification)
    flash("Application status updated.", "success")
    return redirect(url_for("job_applicants", job_id=job_id))


def _lock_employer_work_verification(cursor, job_id: int, application_id: int):
    cursor.execute(
        """
        SELECT a.application_id, a.worker_user_id, a.work_status,
               a.work_verified_at, j.employer_user_id, j.daily_wage
        FROM applications AS a
        JOIN jobs AS j ON j.job_id = a.job_id
        WHERE a.application_id = %s AND a.job_id = %s
          AND j.employer_user_id = %s AND a.status = 'hired'
        FOR UPDATE
        """,
        (application_id, job_id, session["user_id"]),
    )
    return cursor.fetchone()


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/verify"
)
@role_required("employer")
def verify_worker_completion(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        application = _lock_employer_work_verification(
            cursor, job_id, application_id
        )
        if application is None:
            connection.rollback()
            abort(404)
        if application["work_status"] == "completed":
            connection.commit()
            flash("This work was already verified as complete.", "info")
            return redirect(url_for("employer_dashboard"))
        if application["work_status"] != "completion_pending_verification":
            connection.rollback()
            flash("Only pending work can be verified.", "error")
            return redirect(url_for("employer_dashboard"))

        cursor.execute(
            """
            UPDATE applications
            SET work_status = 'completed',
                work_verified_at = CURRENT_TIMESTAMP
            WHERE application_id = %s AND status = 'hired'
              AND work_status = 'completion_pending_verification'
              AND completion_requested_at IS NOT NULL
              AND work_verified_at IS NULL
            """,
            (application["application_id"],),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("This verification request changed. Reload and try again.", "error")
            return redirect(url_for("employer_dashboard"))

        cursor.execute(
            """
            INSERT INTO work_payments (
                application_id, employer_user_id, worker_user_id, amount
            )
            VALUES (%s, %s, %s, %s)
            """,
            (
                application["application_id"],
                application["employer_user_id"],
                application["worker_user_id"],
                application["daily_wage"],
            ),
        )
        cursor.execute(
            """
            INSERT INTO worker_notifications (
                application_id, worker_user_id, notification_type
            )
            VALUES (%s, %s, 'work_verified')
            """,
            (application["application_id"], application["worker_user_id"]),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Employer work verification failed.")
        raise DatabaseConnectionError(
            "Unable to verify completed work."
        ) from None
    finally:
        _close_cursor(cursor)

    flash("Work completion verified. The worker has been notified.", "success")
    return redirect(url_for("employer_dashboard"))


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/report-problem"
)
@role_required("employer")
def report_worker_completion_problem(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    details = request.form.get("details", "").strip()
    if not details or len(details) > MAX_COMPLETION_PROBLEM_LENGTH:
        flash(
            "Enter a problem description between 1 and 2000 characters.",
            "error",
        )
        return redirect(url_for("employer_dashboard"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        application = _lock_employer_work_verification(
            cursor, job_id, application_id
        )
        if application is None:
            connection.rollback()
            abort(404)
        if application["work_status"] != "completion_pending_verification":
            connection.rollback()
            flash("Only pending work can be reported.", "error")
            return redirect(url_for("employer_dashboard"))

        cursor.execute(
            """
            SELECT application_id
            FROM work_completion_problems
            WHERE application_id = %s
            FOR UPDATE
            """,
            (application["application_id"],),
        )
        if cursor.fetchone() is not None:
            connection.commit()
            flash("A problem has already been reported for this work.", "info")
            return redirect(url_for("employer_dashboard"))

        cursor.execute(
            """
            INSERT INTO work_completion_problems (
                application_id, employer_user_id, details
            )
            VALUES (%s, %s, %s)
            """,
            (
                application["application_id"],
                application["employer_user_id"],
                details,
            ),
        )
        cursor.execute(
            """
            INSERT INTO worker_notifications (
                application_id, worker_user_id, notification_type
            )
            VALUES (%s, %s, 'completion_problem_reported')
            """,
            (application["application_id"], application["worker_user_id"]),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Employer completion problem report failed.")
        raise DatabaseConnectionError(
            "Unable to report a problem with this work."
        ) from None
    finally:
        _close_cursor(cursor)

    flash(
        "Problem reported to the worker. Work remains pending verification.",
        "success",
    )
    return redirect(url_for("employer_dashboard"))


def _lock_employer_payment(cursor, job_id: int, application_id: int):
    cursor.execute(
        """
        SELECT p.payment_id, p.application_id, p.employer_user_id,
               p.worker_user_id, p.amount, p.payment_method, p.status,
               p.gateway_order_id, p.transaction_id, p.paid_at,
               p.updated_at, a.work_status, j.title AS job_title
        FROM work_payments AS p
        JOIN applications AS a ON a.application_id = p.application_id
        JOIN jobs AS j ON j.job_id = a.job_id
        WHERE p.application_id = %s AND a.job_id = %s
          AND j.employer_user_id = %s
          AND a.status = 'hired' AND a.work_status = 'completed'
        FOR UPDATE
        """,
        (application_id, job_id, session["user_id"]),
    )
    return cursor.fetchone()


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/payments/cash"
)
@role_required("employer")
def mark_cash_payment(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    amount = _parse_payment_amount(request.form.get("amount", "").strip())
    if amount is None:
        flash("Enter an agreed payment amount between ₹0.01 and ₹99,999,999.99.", "error")
        return redirect(url_for("employer_dashboard"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        payment = _lock_employer_payment(cursor, job_id, application_id)
        if payment is None:
            connection.rollback()
            abort(404)
        if (
            payment["status"] == "awaiting_worker_confirmation"
            and payment["payment_method"] == "cash"
        ) or (
            payment["status"] == "completed" and payment["payment_method"] == "cash"
        ):
            connection.commit()
            flash("Cash payment has already been recorded.", "info")
            return redirect(url_for("employer_dashboard"))
        if payment["status"] != "due" or payment["payment_method"] is not None:
            connection.rollback()
            flash("This payment has already been started using another method.", "error")
            return redirect(url_for("employer_dashboard"))

        cursor.execute(
            """
            UPDATE work_payments
            SET amount = %s,
                payment_method = 'cash',
                status = 'awaiting_worker_confirmation',
                transaction_id = CONCAT('WC-CASH-', payment_id),
                employer_marked_paid_at = CURRENT_TIMESTAMP
            WHERE payment_id = %s AND status = 'due'
              AND payment_method IS NULL
            """,
            (amount, payment["payment_id"]),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("Payment state changed. Reload and try again.", "error")
            return redirect(url_for("employer_dashboard"))
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Cash payment recording failed.")
        raise DatabaseConnectionError("Unable to record the cash payment.") from None
    finally:
        _close_cursor(cursor)

    flash("Cash payment recorded. It will be completed after the worker confirms receipt.", "success")
    return redirect(url_for("employer_dashboard"))


@app.post(
    "/jobs/<int:job_id>/applications/<int:application_id>/payments/cash/confirm"
)
@role_required("worker")
def confirm_cash_payment(job_id: int, application_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT p.payment_id, p.payment_method, p.status, p.transaction_id
            FROM work_payments AS p
            JOIN applications AS a ON a.application_id = p.application_id
            JOIN jobs AS j ON j.job_id = a.job_id
            WHERE p.application_id = %s AND a.job_id = %s
              AND a.worker_user_id = %s AND a.status = 'hired'
              AND a.work_status = 'completed'
            FOR UPDATE
            """,
            (application_id, job_id, session["user_id"]),
        )
        payment = cursor.fetchone()
        if payment is None:
            connection.rollback()
            abort(404)
        if (
            payment["status"] == "completed"
            and payment["payment_method"] == "cash"
        ):
            connection.commit()
            flash("Cash receipt was already confirmed.", "info")
            return redirect(url_for("worker_earnings"))
        if (
            payment["status"] != "awaiting_worker_confirmation"
            or payment["payment_method"] != "cash"
        ):
            connection.rollback()
            flash("There is no cash payment awaiting your confirmation.", "error")
            return redirect(url_for("worker_earnings"))

        cursor.execute(
            """
            UPDATE work_payments
            SET status = 'completed',
                worker_confirmed_at = CURRENT_TIMESTAMP,
                paid_at = CURRENT_TIMESTAMP
            WHERE payment_id = %s
              AND status = 'awaiting_worker_confirmation'
              AND payment_method = 'cash'
              AND employer_marked_paid_at IS NOT NULL
            """,
            (payment["payment_id"],),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("Cash payment state changed. Reload and try again.", "error")
            return redirect(url_for("worker_earnings"))
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Worker cash receipt confirmation failed.")
        raise DatabaseConnectionError("Unable to confirm cash receipt.") from None
    finally:
        _close_cursor(cursor)

    flash("Cash receipt confirmed. The payment is now recorded as complete.", "success")
    return redirect(url_for("worker_earnings"))


def _payment_order_response(
    payment, job_id: int, application_id: int, key_id: str
):
    return {
        "key_id": key_id,
        "order_id": payment["gateway_order_id"],
        "amount": int(Decimal(str(payment["amount"])) * 100),
        "currency": "INR",
        "name": "WorkConnect",
        "description": payment["job_title"],
        "verify_url": url_for(
            "verify_razorpay_payment",
            job_id=job_id,
            application_id=application_id,
        ),
    }


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/payments/razorpay/order"
)
@role_required("employer")
def create_razorpay_order(job_id: int, application_id: int):
    if not _valid_csrf_token():
        return jsonify(error="Your session expired. Reload and try again."), 400

    amount = _parse_payment_amount(request.form.get("amount", "").strip())
    if amount is None:
        return jsonify(error="Enter a valid agreed payment amount in INR."), 400
    try:
        key_id, _key_secret = _razorpay_settings()
    except RazorpayConfigurationError:
        return jsonify(error="Razorpay test mode is not configured on this server."), 503

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    payment = None
    create_order = False
    try:
        payment = _lock_employer_payment(cursor, job_id, application_id)
        if payment is None:
            connection.rollback()
            return jsonify(error="Verified payment record was not found."), 404
        if (
            payment["status"] == "pending"
            and payment["payment_method"] == "razorpay"
            and payment["gateway_order_id"]
        ):
            connection.commit()
        elif payment["status"] == "due" and payment["payment_method"] is None:
            cursor.execute(
                """
                UPDATE work_payments
                SET amount = %s, payment_method = 'razorpay',
                    status = 'initializing'
                WHERE payment_id = %s AND status = 'due'
                  AND payment_method IS NULL
                """,
                (amount, payment["payment_id"]),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return jsonify(error="Payment state changed. Reload and try again."), 409
            connection.commit()
            payment["amount"] = amount
            payment["status"] = "initializing"
            create_order = True
        elif payment["status"] == "initializing":
            cursor.execute(
                """
                UPDATE work_payments
                SET payment_method = NULL, status = 'due'
                WHERE payment_id = %s AND status = 'initializing'
                  AND updated_at < CURRENT_TIMESTAMP - INTERVAL 1 MINUTE
                """,
                (payment["payment_id"],),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return (
                    jsonify(error="The payment order is still being prepared. Try again shortly."),
                    409,
                )
            cursor.execute(
                """
                UPDATE work_payments
                SET amount = %s, payment_method = 'razorpay',
                    status = 'initializing'
                WHERE payment_id = %s AND status = 'due'
                  AND payment_method IS NULL
                """,
                (amount, payment["payment_id"]),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return (
                    jsonify(error="Payment state changed. Reload and try again."),
                    409,
                )
            connection.commit()
            payment["amount"] = amount
            payment["status"] = "initializing"
            create_order = True
        else:
            connection.rollback()
            return jsonify(error="This payment has already been started or completed."), 409
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Razorpay order preparation failed.")
        raise DatabaseConnectionError("Unable to prepare the online payment.") from None
    finally:
        _close_cursor(cursor)

    if create_order:
        try:
            gateway_order = _create_razorpay_order(
                payment["payment_id"], application_id, amount
            )
            order_id = gateway_order.get("id")
            if (
                not isinstance(order_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", order_id)
                or gateway_order.get("amount") != int(amount * 100)
                or gateway_order.get("currency") != "INR"
                or gateway_order.get("status") != "created"
            ):
                raise RazorpayServiceError("Razorpay returned an invalid order.")
        except (RazorpayConfigurationError, RazorpayServiceError):
            reset_connection = get_db_connection()
            reset_cursor = reset_connection.cursor()
            try:
                reset_cursor.execute(
                    """
                    UPDATE work_payments
                    SET payment_method = NULL, status = 'due'
                    WHERE payment_id = %s AND status = 'initializing'
                    """,
                    (payment["payment_id"],),
                )
                reset_connection.commit()
            except mysql.connector.Error:
                _rollback(reset_connection)
                current_app.logger.error("Razorpay order state recovery failed.")
                raise DatabaseConnectionError(
                    "Unable to reset the online payment state."
                ) from None
            finally:
                _close_cursor(reset_cursor)
            current_app.logger.warning("Razorpay test order could not be created.")
            return (
                jsonify(
                    error="Razorpay could not create the order. No payment was completed."
                ),
                502,
            )

        update_connection = get_db_connection()
        update_cursor = update_connection.cursor()
        try:
            update_cursor.execute(
                """
                UPDATE work_payments
                SET gateway_order_id = %s, status = 'pending'
                WHERE payment_id = %s AND status = 'initializing'
                """,
                (order_id, payment["payment_id"]),
            )
            if update_cursor.rowcount != 1:
                update_connection.rollback()
                return (
                    jsonify(error="Online order state changed. Reload before paying."),
                    409,
                )
            update_connection.commit()
            payment["gateway_order_id"] = order_id
            payment["status"] = "pending"
        except mysql.connector.Error:
            _rollback(update_connection)
            current_app.logger.error("Razorpay order could not be saved.")
            raise DatabaseConnectionError(
                "Unable to save the online payment order."
            ) from None
        finally:
            _close_cursor(update_cursor)

    order_data = _payment_order_response(
        payment, job_id, application_id, key_id
    )
    return jsonify(order_data)


def _complete_captured_razorpay_payment(
    order_id: str, payment_id: str, amount_paise: int
) -> bool:
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT payment_id, status, payment_method, amount,
                   gateway_order_id, transaction_id
            FROM work_payments
            WHERE gateway_order_id = %s
            FOR UPDATE
            """,
            (order_id,),
        )
        payment = cursor.fetchone()
        if payment is None:
            connection.rollback()
            return False
        expected_amount = int(Decimal(str(payment["amount"])) * 100)
        if payment["status"] == "completed":
            is_same_transaction = payment["transaction_id"] == payment_id
            connection.commit()
            return is_same_transaction
        if (
            payment["status"] != "pending"
            or payment["payment_method"] != "razorpay"
            or payment["gateway_order_id"] != order_id
            or expected_amount != amount_paise
        ):
            connection.rollback()
            return False

        cursor.execute(
            """
            UPDATE work_payments
            SET status = 'completed', transaction_id = %s,
                paid_at = CURRENT_TIMESTAMP
            WHERE payment_id = %s AND status = 'pending'
              AND payment_method = 'razorpay'
              AND gateway_order_id = %s
            """,
            (payment_id, payment["payment_id"], order_id),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            return False
        connection.commit()
        return True
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Captured Razorpay payment could not be saved.")
        raise DatabaseConnectionError("Unable to save the verified payment.") from None
    finally:
        _close_cursor(cursor)


@app.post(
    "/employer/jobs/<int:job_id>/applications/<int:application_id>/payments/razorpay/verify"
)
@role_required("employer")
def verify_razorpay_payment(job_id: int, application_id: int):
    if not _valid_csrf_token():
        return jsonify(error="Your session expired. Reload and try again."), 400

    order_id = request.form.get("razorpay_order_id", "").strip()
    payment_id = request.form.get("razorpay_payment_id", "").strip()
    signature = request.form.get("razorpay_signature", "").strip()
    if (
        not re.fullmatch(r"[A-Za-z0-9_]{1,64}", order_id)
        or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", payment_id)
        or not re.fullmatch(r"[a-fA-F0-9]{64}", signature)
    ):
        return jsonify(error="Razorpay returned invalid payment details."), 400
    try:
        _key_id, key_secret = _razorpay_settings()
    except RazorpayConfigurationError:
        return jsonify(error="Razorpay test mode is not configured on this server."), 503

    expected_signature = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_signature, signature.lower()):
        return jsonify(error="Razorpay payment signature verification failed."), 400

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT p.payment_id, p.amount, p.status, p.payment_method,
                   p.gateway_order_id
            FROM work_payments AS p
            JOIN applications AS a ON a.application_id = p.application_id
            JOIN jobs AS j ON j.job_id = a.job_id
            WHERE p.application_id = %s AND a.job_id = %s
              AND j.employer_user_id = %s
              AND a.status = 'hired' AND a.work_status = 'completed'
            """,
            (application_id, job_id, session["user_id"]),
        )
        payment = cursor.fetchone()
    except mysql.connector.Error:
        current_app.logger.error("Razorpay verification authorization query failed.")
        raise DatabaseConnectionError("Unable to verify the payment.") from None
    finally:
        _close_cursor(cursor)

    if payment is None or payment["gateway_order_id"] != order_id:
        return jsonify(error="This Razorpay order is not associated with this job."), 404

    try:
        gateway_payment = _fetch_razorpay_payment(payment_id)
    except (RazorpayConfigurationError, RazorpayServiceError):
        current_app.logger.warning("Razorpay payment status could not be verified.")
        return jsonify(error="Razorpay payment status could not be verified yet."), 502

    expected_amount = int(Decimal(str(payment["amount"])) * 100)
    if (
        gateway_payment.get("id") != payment_id
        or gateway_payment.get("order_id") != order_id
        or gateway_payment.get("amount") != expected_amount
        or gateway_payment.get("currency") != "INR"
    ):
        return jsonify(error="Razorpay payment details do not match this order."), 400
    if (
        gateway_payment.get("status") != "captured"
        or gateway_payment.get("captured") is not True
    ):
        return (
            jsonify(
                status="pending",
                message="Payment is not captured yet; it will remain pending until Razorpay confirms it.",
            ),
            202,
        )
    try:
        completed = _complete_captured_razorpay_payment(
            order_id, payment_id, expected_amount
        )
    except DatabaseConnectionError:
        return jsonify(error="Verified payment could not be saved. Please retry."), 503
    if not completed:
        return jsonify(error="Payment could not be matched to the pending order."), 409
    return jsonify(
        status="completed",
        transaction_id=payment_id,
        message="Razorpay payment was verified and recorded.",
    )


@app.post("/payments/razorpay/webhook")
def razorpay_webhook():
    raw_body = request.get_data(cache=True)
    if len(raw_body) > 1024 * 1024:
        abort(413)
    signature = request.headers.get("X-Razorpay-Signature", "").strip()
    if not re.fullmatch(r"[a-fA-F0-9]{64}", signature):
        return jsonify(error="Invalid webhook signature."), 400
    try:
        webhook_secret = _razorpay_webhook_secret()
    except RazorpayConfigurationError:
        current_app.logger.error("Razorpay webhook secret is not configured.")
        return jsonify(error="Webhook is not configured."), 503
    expected_signature = hmac.new(
        webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_signature, signature.lower()):
        return jsonify(error="Invalid webhook signature."), 400
    try:
        event = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify(error="Invalid webhook payload."), 400
    if not isinstance(event, dict):
        return jsonify(error="Invalid webhook payload."), 400
    if event.get("event") != "payment.captured":
        return jsonify(status="ignored")

    payload = event.get("payload")
    payment_payload = payload.get("payment") if isinstance(payload, dict) else None
    payment_entity = (
        payment_payload.get("entity")
        if isinstance(payment_payload, dict)
        else None
    )
    if not isinstance(payment_entity, dict):
        return jsonify(error="Invalid captured-payment payload."), 400
    order_id = payment_entity.get("order_id")
    payment_id = payment_entity.get("id")
    amount_paise = payment_entity.get("amount")
    if (
        payment_entity.get("status") != "captured"
        or payment_entity.get("captured") is not True
        or payment_entity.get("currency") != "INR"
        or not isinstance(order_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", order_id)
        or not isinstance(payment_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", payment_id)
        or not isinstance(amount_paise, int)
        or isinstance(amount_paise, bool)
    ):
        return jsonify(error="Captured-payment details are invalid."), 400
    try:
        completed = _complete_captured_razorpay_payment(
            order_id, payment_id, amount_paise
        )
    except DatabaseConnectionError:
        return jsonify(error="Payment update failed; Razorpay may retry this webhook."), 503
    if not completed:
        current_app.logger.warning(
            "A signed Razorpay webhook did not match a pending WorkConnect payment."
        )
        return jsonify(error="Captured payment did not match a pending order."), 409
    return jsonify(status="completed")


@app.get("/worker/earnings")
@role_required("worker")
def worker_earnings():
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS total_amount,
                   COALESCE(SUM(
                     CASE WHEN status = 'completed' THEN amount ELSE 0 END
                   ), 0) AS completed_amount,
                   COALESCE(SUM(
                     CASE WHEN status <> 'completed' THEN amount ELSE 0 END
                   ), 0) AS pending_amount
            FROM work_payments
            WHERE worker_user_id = %s
            """,
            (session["user_id"],),
        )
        earnings_totals = cursor.fetchone()
        cursor.execute(
            """
            SELECT p.payment_id, p.application_id, p.amount, p.currency,
                   p.payment_method, p.status, p.transaction_id,
                   p.gateway_order_id, p.created_at, p.updated_at, p.paid_at,
                   p.employer_marked_paid_at, p.worker_confirmed_at,
                   j.job_id, j.title AS job_title,
                   COALESCE(NULLIF(ep.organization_name, ''), employer.name)
                     AS employer_name
            FROM work_payments AS p
            JOIN applications AS a ON a.application_id = p.application_id
            JOIN jobs AS j ON j.job_id = a.job_id
            JOIN users AS employer ON employer.user_id = j.employer_user_id
            LEFT JOIN employer_profiles AS ep ON ep.user_id = employer.user_id
            WHERE p.worker_user_id = %s
            ORDER BY p.created_at DESC, p.payment_id DESC
            """,
            (session["user_id"],),
        )
        payments = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    for payment in payments:
        payment["amount_label"] = f"₹{Decimal(str(payment['amount'])):,.2f}"
        payment["status_label"] = PAYMENT_STATUS_LABELS[payment["status"]]
        payment["payment_method_label"] = PAYMENT_METHOD_LABELS.get(
            payment["payment_method"], "Not selected"
        )
        payment["created_at_label"] = _format_timestamp(payment.get("created_at"))
        payment["updated_at_label"] = _format_timestamp(payment.get("updated_at"))
        payment["paid_at_label"] = _format_timestamp(payment.get("paid_at"))
        payment["employer_marked_paid_at_label"] = _format_timestamp(
            payment.get("employer_marked_paid_at")
        )
    for total_name in ("total_amount", "completed_amount", "pending_amount"):
        earnings_totals[f"{total_name}_label"] = (
            f"₹{Decimal(str(earnings_totals[total_name])):,.2f}"
        )

    response = current_app.make_response(
        render_template(
            "worker_earnings.html",
            earnings_totals=earnings_totals,
            payments=payments,
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/jobs/<int:job_id>/applications/<int:application_id>/chat")
def job_chat(job_id: int, application_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        context = _get_hired_chat_context(cursor, job_id, application_id)
    finally:
        _close_cursor(cursor)

    is_worker = session["account_type"] == "worker"
    back_url = (
        url_for("worker_hired_jobs")
        if is_worker
        else url_for("job_applicants", job_id=job_id)
    )
    return render_template(
        "chat.html",
        chat=context,
        job_id=job_id,
        application_id=application_id,
        is_worker=is_worker,
        back_url=back_url,
    )


@app.get(
    "/jobs/<int:job_id>/applications/<int:application_id>/employer-contact"
)
def hired_employer_contact(job_id: int, application_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error
    if session.get("account_type") != "worker":
        return jsonify(error="Only the hired worker can view employer contact details."), 403

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        context = _get_hired_chat_context(cursor, job_id, application_id)
        cursor.execute(
            """
            SELECT phone_number
            FROM employer_profiles
            WHERE user_id = %s AND phone_verified_at IS NOT NULL
              AND phone_number IS NOT NULL AND phone_number <> ''
            """,
            (context["employer_user_id"],),
        )
        employer = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    response = jsonify(
        phone_number=employer["phone_number"] if employer else None,
        verified=employer is not None,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/jobs/<int:job_id>/location")
def job_location(job_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    application_id = request.args.get("application_id", type=int)
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        job = _get_authorized_job_location(cursor, job_id, application_id)
    finally:
        _close_cursor(cursor)

    is_worker = session["account_type"] == "worker"
    back_url = (
        url_for("worker_hired_jobs")
        if is_worker
        else url_for("job_applicants", job_id=job_id)
    )
    location_query = {"application_id": application_id} if is_worker else {}
    return render_template(
        "job_location.html",
        job=job,
        job_id=job_id,
        application_id=application_id,
        is_worker=is_worker,
        back_url=back_url,
        has_exact_location=bool(job["destination"]),
        map_image_url=url_for(
            "job_location_map", job_id=job_id, **location_query
        ),
        estimate_url=url_for(
            "job_route_estimate", job_id=job_id, **location_query
        ),
    )


@app.get("/jobs/<int:job_id>/location/details")
def hired_job_location_details(job_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error

    application_id = request.args.get("application_id", type=int)
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        job = _get_authorized_job_location(cursor, job_id, application_id)
    finally:
        _close_cursor(cursor)

    response = jsonify(
        available=bool(job["destination"]),
        work_address=job["work_address"],
        latitude=float(job["latitude"]) if job["latitude"] is not None else None,
        longitude=float(job["longitude"]) if job["longitude"] is not None else None,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/jobs/<int:job_id>/location/map")
def job_location_map(job_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error

    application_id = request.args.get("application_id", type=int)
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        job = _get_authorized_job_location(cursor, job_id, application_id)
    finally:
        _close_cursor(cursor)

    if not job["destination"]:
        return Response("Exact work location is not available.", status=404)
    try:
        image = _google_static_map(job, _google_maps_api_key())
    except GoogleMapsConfigurationError:
        current_app.logger.error("Google Maps is not configured.")
        return Response("Map service is not configured.", status=503)
    except GoogleMapsServiceError:
        current_app.logger.error("Google Maps could not return a job map.")
        return Response("Map service is unavailable.", status=502)

    response = Response(image, mimetype="image/png")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/jobs/<int:job_id>/location/estimate")
def job_route_estimate(job_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error
    if not _valid_csrf_token():
        return jsonify(error="Reload the page and try again."), 400

    origin_latitude, origin_longitude, error = _parse_coordinate_pair(
        request.form.get("origin_latitude", "").strip(),
        request.form.get("origin_longitude", "").strip(),
    )
    if error or origin_latitude is None:
        return jsonify(error=error or "Share your location to estimate travel."), 400

    application_id = request.args.get("application_id", type=int)
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        job = _get_authorized_job_location(cursor, job_id, application_id)
    finally:
        _close_cursor(cursor)

    if job["latitude"] is None or job["longitude"] is None:
        return jsonify(error="Travel estimates need job coordinates."), 400
    try:
        estimate = _google_route_estimate(
            _google_maps_api_key(),
            (origin_latitude, origin_longitude),
            (job["latitude"], job["longitude"]),
        )
    except GoogleMapsConfigurationError:
        current_app.logger.error("Google Routes API is not configured.")
        return jsonify(error="Travel estimates are temporarily unavailable."), 503
    except GoogleMapsServiceError:
        current_app.logger.error("Google Routes API could not estimate a job route.")
        return jsonify(error="Travel estimates are temporarily unavailable."), 502

    if estimate is None:
        return jsonify(error="No driving route was found for this location."), 404
    response = jsonify(estimate)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/jobs/<int:job_id>/applications/<int:application_id>/messages")
def chat_messages(job_id: int, application_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error

    try:
        after_id = int(request.args.get("after_id", "0"))
    except ValueError:
        return jsonify(error="Message cursor must be a non-negative integer."), 400
    if after_id < 0:
        return jsonify(error="Message cursor must be a non-negative integer."), 400

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        _get_hired_chat_context(cursor, job_id, application_id)
        cursor.execute(
            """
            SELECT CAST(message_id AS CHAR) AS id,
                   CAST(sender_user_id AS CHAR) AS sender_id, body,
                   DATE_FORMAT(created_at, '%b %d, %Y %h:%i %p') AS created_at
            FROM chat_messages
            WHERE application_id = %s AND message_id > %s
            ORDER BY message_id
            """,
            (application_id, after_id),
        )
        messages = cursor.fetchall()

        cursor.execute(
            """
            UPDATE chat_messages
            SET read_at = CURRENT_TIMESTAMP
            WHERE application_id = %s AND recipient_user_id = %s
              AND read_at IS NULL
            """,
            (application_id, session["user_id"]),
        )
        cursor.execute(
            """
            SELECT COUNT(*) AS unread_count
            FROM chat_messages
            WHERE application_id = %s AND recipient_user_id = %s
              AND read_at IS NULL
            """,
            (application_id, session["user_id"]),
        )
        unread_count = cursor.fetchone()["unread_count"]
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect chat message retrieval failed.")
        raise DatabaseConnectionError(
            "Unable to load chat messages."
        ) from None
    finally:
        _close_cursor(cursor)

    return jsonify(
        messages=messages,
        unread_count=unread_count,
        current_user_id=str(session["user_id"]),
    )


@app.post("/jobs/<int:job_id>/applications/<int:application_id>/messages")
def send_chat_message(job_id: int, application_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error
    if not _valid_csrf_token():
        return jsonify(error="Your form session expired. Reload the page and try again."), 400

    body = request.form.get("body", "").strip()
    if not body or len(body) > MAX_CHAT_MESSAGE_LENGTH:
        return jsonify(
            error=f"Enter a message between 1 and {MAX_CHAT_MESSAGE_LENGTH} characters."
        ), 400

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        context = _get_hired_chat_context(
            cursor, job_id, application_id, lock=True
        )
        sender_id = session["user_id"]
        recipient_id = (
            context["employer_user_id"]
            if session["account_type"] == "worker"
            else context["worker_user_id"]
        )
        cursor.execute(
            """
            INSERT INTO chat_messages (
                application_id, sender_user_id, recipient_user_id, body
            )
            VALUES (%s, %s, %s, %s)
            """,
            (application_id, sender_id, recipient_id, body),
        )
        message_id = cursor.lastrowid
        cursor.execute(
            """
            SELECT CAST(message_id AS CHAR) AS id,
                   CAST(sender_user_id AS CHAR) AS sender_id, body,
                   DATE_FORMAT(created_at, '%b %d, %Y %h:%i %p') AS created_at
            FROM chat_messages
            WHERE message_id = %s AND application_id = %s
            """,
            (message_id, application_id),
        )
        message = cursor.fetchone()
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect chat message send failed.")
        raise DatabaseConnectionError(
            "Unable to send the chat message."
        ) from None
    finally:
        _close_cursor(cursor)

    return jsonify(message=message), 201


@app.get(
    "/jobs/<int:job_id>/applications/<int:application_id>/unread-count"
)
def chat_unread_count(job_id: int, application_id: int):
    session_error = _chat_api_session_error()
    if session_error is not None:
        return session_error

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        _get_hired_chat_context(cursor, job_id, application_id)
        cursor.execute(
            """
            SELECT COUNT(*) AS unread_count
            FROM chat_messages
            WHERE application_id = %s AND recipient_user_id = %s
              AND read_at IS NULL
            """,
            (application_id, session["user_id"]),
        )
        unread_count = cursor.fetchone()["unread_count"]
    finally:
        _close_cursor(cursor)

    return jsonify(unread_count=unread_count)


@app.get("/workers/<int:user_id>")
def worker_public_profile(user_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.user_id, u.name,
                   CASE WHEN wp.contact_visible = TRUE THEN u.email END
                     AS contact_email,
                   wp.location, wp.skills, wp.experience_years,
                   wp.profile_photo_path, wp.verification_status,
                   wp.contact_visible
            FROM users AS u
            JOIN worker_profiles AS wp ON wp.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'worker'
            """,
            (user_id,),
        )
        worker = cursor.fetchone()
        if worker is None:
            abort(404)
        rating_summary, profile_reviews = _profile_review_data(
            cursor, user_id, "worker"
        )
        review_opportunities = _profile_review_opportunities(
            cursor, user_id, "worker"
        )
        cursor.execute(
            """
            SELECT j.job_id, j.title, j.location, a.work_status,
                   a.work_started_at, a.work_verified_at
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            WHERE a.worker_user_id = %s AND a.status = 'hired'
              AND a.work_status = 'completed'
            ORDER BY a.work_verified_at DESC, a.application_id DESC
            LIMIT 20
            """,
            (user_id,),
        )
        completed_jobs = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    worker["skills_list"] = [
        skill.strip() for skill in (worker["skills"] or "").split(",") if skill.strip()
    ]
    for completed_job in completed_jobs:
        completed_job["completed_at_label"] = _format_timestamp(
            completed_job.get("work_verified_at")
        )
    response = current_app.make_response(
        render_template(
            "worker_public_profile.html",
            worker=worker,
            rating_summary=rating_summary,
            profile_reviews=profile_reviews,
            review_opportunities=review_opportunities,
            completed_jobs=completed_jobs,
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/workers/<int:user_id>/photo")
def worker_profile_photo(user_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT wp.profile_photo_path
            FROM worker_profiles AS wp
            JOIN users AS u ON u.user_id = wp.user_id
            WHERE u.user_id = %s AND u.account_type = 'worker'
            """,
            (user_id,),
        )
        worker = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    photo_path = worker["profile_photo_path"] if worker else None
    photo_file = _worker_profile_photo_file(photo_path)
    if photo_file is None:
        abort(404)

    if photo_file.is_file():
        mimetype = PROFILE_PHOTO_MIMETYPES[photo_file.suffix]
        response = send_file(photo_file, mimetype=mimetype, conditional=False)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    db_photo = _load_worker_profile_photo_from_db(user_id, photo_path)
    if db_photo is None:
        abort(404)

    response = send_file(
        io.BytesIO(bytes(db_photo["photo_data"])),
        mimetype=db_photo["mime_type"],
        conditional=False,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/employers/<int:user_id>")
def employer_public_profile(user_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    if session.get("account_type") not in {"worker", "employer"}:
        abort(403)

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.user_id, u.name,
                   COALESCE(NULLIF(ep.organization_name, ''), u.name)
                     AS organization_name,
                   ep.location
            FROM users AS u
            JOIN employer_profiles AS ep ON ep.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'employer'
            """,
            (user_id,),
        )
        employer = cursor.fetchone()
        if employer is None:
            abort(404)
        rating_summary, profile_reviews = _profile_review_data(
            cursor, user_id, "employer"
        )
        review_opportunities = _profile_review_opportunities(
            cursor, user_id, "employer"
        )
    finally:
        _close_cursor(cursor)

    return render_template(
        "employer_public_profile.html",
        employer=employer,
        rating_summary=rating_summary,
        profile_reviews=profile_reviews,
        review_opportunities=review_opportunities,
    )


@app.post("/jobs/<int:job_id>/applications/<int:application_id>/reviews")
def submit_job_review(job_id: int, application_id: int):
    if not session.get("user_id"):
        return redirect(url_for("login"))
    reviewer_role = session.get("account_type")
    if reviewer_role not in {"worker", "employer"}:
        abort(403)
    if not _valid_csrf_token():
        abort(400)

    try:
        rating = int(request.form.get("rating", ""))
    except ValueError:
        rating = 0
    feedback = request.form.get("feedback", "").strip()
    user_id = session["user_id"]
    profile_endpoint = (
        "employer_public_profile"
        if reviewer_role == "worker"
        else "worker_public_profile"
    )
    reviewee_user_id = user_id
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT a.application_id, a.worker_user_id, a.status AS application_status,
                   a.work_status, j.employer_user_id, p.status AS payment_status
            FROM applications AS a
            JOIN jobs AS j ON j.job_id = a.job_id
            LEFT JOIN work_payments AS p ON p.application_id = a.application_id
            WHERE a.application_id = %s AND a.job_id = %s
            FOR UPDATE
            """,
            (application_id, job_id),
        )
        application = cursor.fetchone()
        if application is None:
            _rollback(connection)
            abort(404)

        if reviewer_role == "worker" and application["worker_user_id"] == user_id:
            reviewee_user_id = application["employer_user_id"]
            reviewee_role = "employer"
        elif (
            reviewer_role == "employer"
            and application["employer_user_id"] == user_id
        ):
            reviewee_user_id = application["worker_user_id"]
            reviewee_role = "worker"
        else:
            _rollback(connection)
            abort(404)

        profile_endpoint = (
            "employer_public_profile"
            if reviewee_role == "employer"
            else "worker_public_profile"
        )
        profile_url = url_for(profile_endpoint, user_id=reviewee_user_id)
        if (
            application["application_status"] != "hired"
            or application["work_status"] != "completed"
            or application["payment_status"] != "completed"
        ):
            connection.commit()
            flash(
                "Reviews are available only after verified work and completed payment.",
                "error",
            )
            return redirect(profile_url)
        if rating < 1 or rating > 5:
            connection.commit()
            flash("Choose a rating from 1 to 5 stars.", "error")
            return redirect(profile_url)
        if not feedback or len(feedback) > MAX_REVIEW_FEEDBACK_LENGTH:
            connection.commit()
            flash(
                "Feedback is required and must be 2000 characters or fewer.",
                "error",
            )
            return redirect(profile_url)

        cursor.execute(
            """
            SELECT review_id
            FROM job_reviews
            WHERE application_id = %s AND reviewer_user_id = %s
            FOR UPDATE
            """,
            (application_id, user_id),
        )
        if cursor.fetchone() is not None:
            connection.commit()
            flash("You have already reviewed this completed job.", "error")
            return redirect(profile_url)

        cursor.execute(
            """
            INSERT INTO job_reviews (
                application_id, job_id, reviewer_user_id, reviewee_user_id,
                reviewer_role, rating, feedback
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                application_id,
                job_id,
                user_id,
                reviewee_user_id,
                reviewer_role,
                rating,
                feedback,
            ),
        )
        connection.commit()
    except mysql.connector.IntegrityError as error:
        _rollback(connection)
        if getattr(error, "errno", None) == 1062:
            flash("You have already reviewed this completed job.", "error")
            return redirect(url_for(profile_endpoint, user_id=reviewee_user_id))
        current_app.logger.error("WorkConnect review integrity validation failed.")
        raise DatabaseConnectionError("Unable to save the review.") from None
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect review submission failed.")
        raise DatabaseConnectionError("Unable to save the review.") from None
    finally:
        _close_cursor(cursor)

    flash("Your review has been submitted.", "success")
    return redirect(url_for(profile_endpoint, user_id=reviewee_user_id))


@app.route("/worker/profile", methods=["GET", "POST"])
@role_required("worker")
def worker_profile():
    user_id = session["user_id"]
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.user_id, u.name, u.email, wp.location, wp.skills,
                   wp.experience_years, wp.contact_visible,
                   wp.profile_photo_path, wp.verification_status,
                   wp.verification_rejection_reason,
                   wp.verification_submitted_at, wp.verification_reviewed_at
            FROM users AS u
            JOIN worker_profiles AS wp ON wp.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'worker'
            """,
            (user_id,),
        )
        worker = cursor.fetchone()
        if worker is not None:
            rating_summary, profile_reviews = _profile_review_data(
                cursor, user_id, "worker"
            )
            cursor.execute(
                """
                SELECT COUNT(*) AS completed_jobs_count
                FROM applications
                WHERE worker_user_id = %s AND status = 'hired'
                  AND work_status = 'completed'
                """,
                (user_id,),
            )
            completed_jobs_count = cursor.fetchone()["completed_jobs_count"]
            cursor.execute(
                """
                SELECT j.job_id, j.title, j.location, a.work_status,
                       a.work_started_at, a.work_verified_at
                FROM applications AS a
                JOIN jobs AS j ON j.job_id = a.job_id
                WHERE a.worker_user_id = %s AND a.status = 'hired'
                ORDER BY COALESCE(a.work_verified_at, a.work_started_at,
                                  a.updated_at) DESC,
                         a.application_id DESC
                LIMIT 20
                """,
                (user_id,),
            )
            work_history = cursor.fetchall()
    finally:
        _close_cursor(cursor)

    if worker is None:
        abort(404)

    worker["skills_text"] = worker["skills"] or ""
    for work_item in work_history:
        work_item["work_status_label"] = WORK_STATUS_LABELS.get(
            work_item.get("work_status"), "Not Started"
        )
        work_item["work_started_at_label"] = _format_timestamp(
            work_item.get("work_started_at")
        )
        work_item["completed_at_label"] = _format_timestamp(
            work_item.get("work_verified_at")
        )
    completion_fields = (
        bool(worker.get("name")),
        bool(worker.get("profile_photo_path")),
        bool(worker.get("location")),
        bool(worker.get("skills")),
        worker.get("experience_years") is not None,
    )
    profile_completion = round(
        sum(completion_fields) * 100 / len(completion_fields)
    )
    worker["skills_list"] = [
        skill.strip() for skill in worker["skills_text"].split(",") if skill.strip()
    ]
    profile_context = {
        "worker": worker,
        "rating_summary": rating_summary,
        "profile_reviews": profile_reviews,
        "work_history": work_history,
        "completed_jobs_count": completed_jobs_count,
        "profile_completion": profile_completion,
    }

    def profile_response(error=None, status_code=200):
        response = current_app.make_response(
            render_template(
                "worker_profile.html",
                **profile_context,
                error=error,
            )
        )
        response.status_code = status_code
        response.headers["Cache-Control"] = "private, no-store"
        return response

    if request.method == "GET":
        return profile_response()

    if not _valid_csrf_token():
        return profile_response(
            "Your form session expired. Reload the page and try again.",
            400,
        )

    name = request.form.get("name", "").strip()
    location = request.form.get("location", "").strip()
    skills_text = request.form.get("skills", "").strip()
    experience_text = request.form.get("experience_years", "").strip()
    contact_visible = request.form.get("contact_visible") == "yes"
    worker.update(
        name=name,
        location=location,
        skills_text=skills_text,
        contact_visible=contact_visible,
        experience_years=experience_text,
    )
    worker["skills_list"] = [
        skill.strip() for skill in skills_text.split(",") if skill.strip()
    ]

    if not name or len(name) > 120:
        error = "Enter a name between 1 and 120 characters."
    elif len(location) > 150:
        error = "Location must be 150 characters or fewer."
    elif len(skills_text) > 1000:
        error = "Skills must be 1000 characters or fewer."
    elif experience_text and (
        not experience_text.isdecimal()
        or int(experience_text) > 60
    ):
        error = "Enter years of experience from 0 to 60, or leave it blank."
    else:
        skills = [skill.strip() for skill in skills_text.split(",") if skill.strip()]
        if len(skills) > 20 or any(len(skill) > 80 for skill in skills):
            error = "Enter up to 20 skills, with no skill longer than 80 characters."
        else:
            error = None

    if error:
        return profile_response(error, 400)

    stored_skills = ", ".join(skills) or None
    experience_years = int(experience_text) if experience_text else None
    profile_photo, error = _read_worker_profile_photo(
        request.files.get("profile_photo")
    )
    if error:
        return profile_response(error, 400)

    previous_photo_path = worker["profile_photo_path"]
    new_photo_path = previous_photo_path
    store_photo_in_db = False
    stored_on_disk = False
    cursor = None
    try:
        if profile_photo is not None:
            new_photo_path, store_photo_in_db = (
                _prepare_worker_profile_photo_storage(profile_photo)
            )
            stored_on_disk = not store_photo_in_db
            if store_photo_in_db:
                _prepare_worker_profile_photos_table(connection)

        cursor = connection.cursor()
        cursor.execute(
            "UPDATE users SET name = %s WHERE user_id = %s AND account_type = 'worker'",
            (name, user_id),
        )
        cursor.execute(
            """
            UPDATE worker_profiles
            SET location = %s, skills = %s, experience_years = %s,
                contact_visible = %s, profile_photo_path = %s
            WHERE user_id = %s
            """,
            (
                location or None,
                stored_skills,
                experience_years,
                contact_visible,
                new_photo_path,
                user_id,
            ),
        )
        if store_photo_in_db:
            _save_worker_profile_photo_in_db(
                cursor, user_id, new_photo_path, profile_photo
            )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        if stored_on_disk:
            _delete_worker_profile_photo(new_photo_path)
        current_app.logger.error("WorkConnect worker profile update failed.")
        raise DatabaseConnectionError(
            "Unable to update the worker profile."
        ) from None
    finally:
        _close_cursor(cursor)

    if stored_on_disk:
        _delete_worker_profile_photo(previous_photo_path)
    return redirect(url_for("worker_dashboard"))


@app.route("/employer/profile", methods=["GET", "POST"])
@role_required("employer")
def employer_profile():
    user_id = session["user_id"]
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT u.name AS contact_name, ep.organization_name, ep.location,
                   ep.phone_number, ep.phone_verified_at
            FROM users AS u
            JOIN employer_profiles AS ep ON ep.user_id = u.user_id
            WHERE u.user_id = %s AND u.account_type = 'employer'
            """,
            (user_id,),
        )
        employer = cursor.fetchone()
        if employer is not None:
            rating_summary, profile_reviews = _profile_review_data(
                cursor, user_id, "employer"
            )
    finally:
        _close_cursor(cursor)

    if employer is None:
        abort(404)

    if request.method == "GET":
        return render_template(
            "employer_profile.html",
            employer=employer,
            rating_summary=rating_summary,
            profile_reviews=profile_reviews,
        )

    if not _valid_csrf_token():
        return render_template(
            "employer_profile.html",
            employer=employer,
            rating_summary=rating_summary,
            profile_reviews=profile_reviews,
            error="Your form session expired. Reload the page and try again.",
        ), 400

    contact_name = request.form.get("contact_name", "").strip()
    organization_name = request.form.get("organization_name", "").strip()
    location = request.form.get("location", "").strip()
    employer.update(
        contact_name=contact_name,
        organization_name=organization_name,
        location=location,
    )

    if not contact_name or len(contact_name) > 120:
        error = "Enter a contact name between 1 and 120 characters."
    elif len(organization_name) > 150:
        error = "Organization name must be 150 characters or fewer."
    elif len(location) > 150:
        error = "Location must be 150 characters or fewer."
    else:
        error = None

    if error:
        return render_template(
            "employer_profile.html",
            employer=employer,
            rating_summary=rating_summary,
            profile_reviews=profile_reviews,
            error=error,
        ), 400

    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE users SET name = %s WHERE user_id = %s AND account_type = 'employer'",
            (contact_name, user_id),
        )
        cursor.execute(
            "UPDATE employer_profiles SET organization_name = %s, location = %s WHERE user_id = %s",
            (organization_name or None, location or None, user_id),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect employer profile update failed.")
        raise DatabaseConnectionError(
            "Unable to update the employer profile."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(url_for("employer_dashboard"))


@app.post("/employer/profile/phone/send-code")
@role_required("employer")
def send_employer_phone_verification():
    if not _valid_csrf_token():
        flash("Your form session expired. Reload the page and try again.", "error")
        return redirect(url_for("employer_profile"))

    phone_number = re.sub(
        r"[\s().-]", "", request.form.get("phone_number", "").strip()
    )
    if not PHONE_E164_PATTERN.fullmatch(phone_number):
        flash("Enter a phone number in international E.164 format.", "error")
        return redirect(url_for("employer_profile"))

    try:
        _twilio_verify_settings()
    except PhoneVerificationConfigurationError:
        current_app.logger.error("Twilio Verify configuration is missing or invalid.")
        flash(PHONE_VERIFICATION_CONFIGURATION_MESSAGE, "error")
        return redirect(url_for("employer_profile"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT phone_number, phone_verified_at,
                   (
                       phone_verification_requested_at IS NOT NULL
                       AND phone_verification_requested_at >
                           CURRENT_TIMESTAMP - INTERVAL 60 SECOND
                   ) AS rate_limited
            FROM employer_profiles
            WHERE user_id = %s
            """,
            (session["user_id"],),
        )
        employer = cursor.fetchone()
        if employer is None:
            abort(404)
        if (
            employer["phone_number"] == phone_number
            and employer["phone_verified_at"] is not None
        ):
            flash("This phone number is already verified.", "info")
            return redirect(url_for("employer_profile"))
        if employer["rate_limited"]:
            flash("Wait one minute before requesting another verification code.", "error")
            return redirect(url_for("employer_profile"))

        cursor.execute(
            """
            UPDATE employer_profiles
            SET phone_number = %s, phone_verified_at = NULL,
                phone_verification_requested_at = CURRENT_TIMESTAMP
            WHERE user_id = %s
              AND (
                  phone_verification_requested_at IS NULL
                  OR phone_verification_requested_at <=
                      CURRENT_TIMESTAMP - INTERVAL 60 SECOND
              )
            """,
            (phone_number, session["user_id"]),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("Wait one minute before requesting another verification code.", "error")
            return redirect(url_for("employer_profile"))
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Employer phone verification request could not be saved.")
        raise DatabaseConnectionError(
            "Unable to start phone verification."
        ) from None
    finally:
        _close_cursor(cursor)

    try:
        _start_phone_verification(phone_number)
    except PhoneVerificationServiceError:
        current_app.logger.error("Twilio Verify could not send a phone code.")
        flash("The verification code could not be sent. Please try again later.", "error")
        return redirect(url_for("employer_profile"))

    flash("A verification code was sent to your phone.", "success")
    return redirect(url_for("employer_profile"))


@app.post("/employer/profile/phone/verify")
@role_required("employer")
def verify_employer_phone():
    if not _valid_csrf_token():
        flash("Your form session expired. Reload the page and try again.", "error")
        return redirect(url_for("employer_profile"))

    code = request.form.get("verification_code", "").strip()
    if not PHONE_VERIFICATION_CODE_PATTERN.fullmatch(code):
        flash("Enter the numeric verification code you received.", "error")
        return redirect(url_for("employer_profile"))

    try:
        _twilio_verify_settings()
    except PhoneVerificationConfigurationError:
        current_app.logger.error("Twilio Verify configuration is missing or invalid.")
        flash(PHONE_VERIFICATION_CONFIGURATION_MESSAGE, "error")
        return redirect(url_for("employer_profile"))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT phone_number
            FROM employer_profiles
            WHERE user_id = %s
            """,
            (session["user_id"],),
        )
        employer = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    if employer is None:
        abort(404)
    phone_number = employer["phone_number"]
    if not phone_number:
        flash("Add a phone number and request a code first.", "error")
        return redirect(url_for("employer_profile"))

    try:
        is_verified = _check_phone_verification(phone_number, code)
    except PhoneVerificationServiceError:
        current_app.logger.error("Twilio Verify could not check a phone code.")
        flash("Phone verification is temporarily unavailable.", "error")
        return redirect(url_for("employer_profile"))

    if not is_verified:
        flash("That verification code is invalid or expired.", "error")
        return redirect(url_for("employer_profile"))

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            UPDATE employer_profiles
            SET phone_verified_at = CURRENT_TIMESTAMP
            WHERE user_id = %s AND phone_number = %s
            """,
            (session["user_id"], phone_number),
        )
        if cursor.rowcount != 1:
            connection.rollback()
            flash("The saved phone number changed. Request a new code.", "error")
            return redirect(url_for("employer_profile"))
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("Employer phone verification could not be saved.")
        raise DatabaseConnectionError(
            "Unable to save phone verification."
        ) from None
    finally:
        _close_cursor(cursor)

    flash("Your phone number is verified.", "success")
    return redirect(url_for("employer_profile"))


def _job_form_data_from_row(job):
    return {
        "title": job["title"],
        "category": job["category"] or "",
        "description": job["description"],
        "required_skills": job["required_skills"],
        "daily_wage": str(job["daily_wage"]),
        "working_hours": job["working_hours"],
        "location": job["location"],
        "deadline": job["deadline"].isoformat(),
        "work_address": job.get("work_address") or "",
        "latitude": str(job["latitude"]) if job.get("latitude") is not None else "",
        "longitude": str(job["longitude"]) if job.get("longitude") is not None else "",
    }


@app.route("/employer/jobs/new", methods=["GET", "POST"])
@role_required("employer")
def new_job():
    if request.method == "GET":
        return render_template("post_job.html", form_data={}, editing=False)

    form_data = _read_job_form()
    if not _valid_csrf_token():
        return render_template(
            "post_job.html",
            form_data=form_data,
            editing=False,
            error="Your form session expired. Reload the page and try again.",
        ), 400

    job_values, error = _validate_job_form(form_data)
    if error:
        return render_template(
            "post_job.html",
            form_data=form_data,
            editing=False,
            error=error,
        ), 400

    connection = get_db_connection()
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO jobs (
                employer_user_id, title, category, description, required_skills,
                daily_wage, working_hours, location, deadline,
                work_address, latitude, longitude
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                session["user_id"],
                job_values["title"],
                job_values["category"],
                job_values["description"],
                job_values["required_skills"],
                job_values["daily_wage"],
                job_values["working_hours"],
                job_values["location"],
                job_values["deadline"],
                job_values["work_address"],
                job_values["latitude"],
                job_values["longitude"],
            ),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect job creation failed.")
        raise DatabaseConnectionError(
            "Unable to create the job post."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(url_for("employer_dashboard"))


@app.route("/employer/jobs/<int:job_id>/edit", methods=["GET", "POST"])
@role_required("employer")
def edit_job(job_id: int):
    user_id = session["user_id"]
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT job_id, title, category, description, required_skills,
                   daily_wage, working_hours, location, deadline,
                   work_address, latitude, longitude
            FROM jobs
            WHERE job_id = %s AND employer_user_id = %s
            """,
            (job_id, user_id),
        )
        job = cursor.fetchone()
    finally:
        _close_cursor(cursor)

    if job is None:
        abort(404)

    form_data = _job_form_data_from_row(job)
    if request.method == "GET":
        return render_template(
            "post_job.html",
            form_data=form_data,
            editing=True,
            job_id=job_id,
        )

    form_data = _read_job_form()
    if not _valid_csrf_token():
        return render_template(
            "post_job.html",
            form_data=form_data,
            editing=True,
            job_id=job_id,
            error="Your form session expired. Reload the page and try again.",
        ), 400

    job_values, error = _validate_job_form(form_data)
    if error:
        return render_template(
            "post_job.html",
            form_data=form_data,
            editing=True,
            job_id=job_id,
            error=error,
        ), 400

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            UPDATE jobs
            SET title = %s, category = %s, description = %s,
                required_skills = %s, daily_wage = %s, working_hours = %s,
                location = %s, deadline = %s, work_address = %s,
                latitude = %s, longitude = %s
            WHERE job_id = %s AND employer_user_id = %s
            """,
            (
                job_values["title"],
                job_values["category"],
                job_values["description"],
                job_values["required_skills"],
                job_values["daily_wage"],
                job_values["working_hours"],
                job_values["location"],
                job_values["deadline"],
                job_values["work_address"],
                job_values["latitude"],
                job_values["longitude"],
                job_id,
                user_id,
            ),
        )
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect job update failed.")
        raise DatabaseConnectionError(
            "Unable to update the job post."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(url_for("employer_dashboard"))


@app.post("/employer/jobs/<int:job_id>/close")
@role_required("employer")
def close_job(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            UPDATE jobs SET status = 'closed'
            WHERE job_id = %s AND employer_user_id = %s AND status = 'active'
            """,
            (job_id, session["user_id"]),
        )
        if cursor.rowcount != 1:
            abort(404)
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect job closing failed.")
        raise DatabaseConnectionError(
            "Unable to close the job post."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(url_for("employer_dashboard"))


@app.post("/employer/jobs/<int:job_id>/delete")
@role_required("employer")
def delete_job(job_id: int):
    if not _valid_csrf_token():
        abort(400)

    connection = get_db_connection()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "DELETE FROM jobs WHERE job_id = %s AND employer_user_id = %s",
            (job_id, session["user_id"]),
        )
        if cursor.rowcount != 1:
            abort(404)
        connection.commit()
    except mysql.connector.Error:
        _rollback(connection)
        current_app.logger.error("WorkConnect job deletion failed.")
        raise DatabaseConnectionError(
            "Unable to delete the job post."
        ) from None
    finally:
        _close_cursor(cursor)

    return redirect(url_for("employer_dashboard"))


@app.cli.command("check-db")
def check_database():
    """Verify MySQL access by reading a few recent job rows."""
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT job_id, title, location, daily_wage, status
            FROM jobs
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (5,),
        )
        jobs = cursor.fetchall()
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        raise click.ClickException(str(error)) from None
    except mysql.connector.Error:
        current_app.logger.error("WorkConnect database check failed.")
        raise click.ClickException(
            "Could not read sample jobs. Check the database settings and schema."
        ) from None
    finally:
        _close_cursor(cursor)

    job_ids = [str(job["job_id"]) for job in jobs]
    click.echo(f"MySQL connection succeeded; read {len(jobs)} job row(s).")
    if job_ids:
        click.echo("Sample job IDs: " + ", ".join(job_ids))

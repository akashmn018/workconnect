# WorkConnect MySQL setup

The Flask backend is in `backend/`; its HTML templates are in `templates/` and
browser assets are in `static/`. The backend uses `mysql-connector-python` and
opens a connection only when a route calls `get_db_connection()` from
`backend/database.py`. The connection is closed automatically at the end of
the Flask application context.

## 1. Install Python dependencies

From the project directory:

```powershell
python -m pip install -r requirements.txt
```

## 2. Create the database tables

Start the MySQL client from the project directory and run the schema:

```powershell
mysql -u root -p
```

At the MySQL prompt, run the schema from the project root:

```text
source backend/schema.sql
```

For an existing WorkConnect database created with the earlier application
statuses, back up the database and run this migration at the MySQL prompt:

```text
source backend/migrations/001_application_statuses.sql
```

It maps `reviewing` applications to `shortlisted` and `accepted` applications
to `hired`; existing `withdrawn` statuses are preserved.

For an existing database created from the earlier schema, also run the profile
role-integrity migration:

```text
source backend/migrations/002_profile_account_types.sql
```

It requires every existing worker profile to belong to a worker account and
every employer profile to belong to an employer account. If the migration
fails, inspect and correct mismatched profile rows before retrying.

To enable worker-employer chat for hired applications, run the chat migration:

```text
source backend/migrations/003_chat_messages.sql
```

It creates persistent message storage and unread-read tracking. New databases
created from `backend/schema.sql` already include this table.

To enable verified employer phone contact, run this migration after the chat
migration:

```text
source backend/migrations/004_employer_phone_verification.sql
```

Configure Twilio Verify for SMS phone verification using environment variables
`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_VERIFY_SERVICE_SID`.
Create a Twilio Verify Service with SMS enabled, and set all three values in
the server environment (or local `.env`); the example file intentionally leaves
them blank. Restart the app after configuring them. Keep these values in your deployment
secret store or local `.env`; do not commit `.env` or credentials to source
control. New databases created from
`backend/schema.sql` already include the employer phone columns, but still need
these Twilio environment variables before phone verification can be used.

After the migrations above, enable private work addresses and coordinates for
job locations by running:

```text
source backend/migrations/005_job_location_coordinates.sql
```

Set `GOOGLE_MAPS_API_KEY` in the server environment. Enable Google Maps Static
API and Routes API with billing, and restrict the key to those APIs and your
server IP addresses. The key is used only by the backend and is never rendered
into the browser. Map images and travel estimates require this key; Google Maps
navigation links remain available without it.

Employers can provide an exact work address and an optional latitude/longitude
pair when posting or editing a job. The existing general location field remains
available for public job listings; exact location details are only returned to
the job's employer and workers with a hired application. Travel estimates need
job coordinates, an HTTPS connection, and the worker's permission to share
their current location. The current location is sent to Google Routes for the
estimate and is not stored by WorkConnect.

To enable worker arrival confirmation and persistent in-app employer
notifications, run this migration after migration 005:

```text
source backend/migrations/006_worker_arrival_confirmation.sql
```

Migration 006 provides the arrival fields and one-notification-per-application
storage used by the later job-specific verification flow. WorkConnect does not
use background location tracking. Apply migration 014 below to replace
worker-only arrival confirmation with employer verification.

After migration 006, enable work start and completion requests with:

```text
source backend/migrations/007_work_start_completion.sql
```

Workers can start work after the arrival prerequisite is satisfied. With
migration 014 applied, this requires employer verification. Completion
requests are saved with a timestamp and create one persistent in-app employer
notification per hired application. The employer can see work progress on the
applicant list and recent completion requests on the dashboard.

After migration 007, enable employer work verification with:

```text
source backend/migrations/008_employer_work_verification.sql
```

Employers can verify pending completion requests or report a problem with a
reason. Reports keep work pending verification and notify the worker. Verified
work is retained as completed history with its verification timestamp; workers
see verification and problem-report updates in their hired jobs.

After migration 008, enable payment recording and earnings with:

```text
source backend/migrations/009_payments_and_earnings.sql
```

Each verified hired application gets one pending payment record, initially
prefilled with the job's daily wage. Employers can adjust it to the final
agreed INR amount. Cash payments remain pending until the worker confirms
receipt. Razorpay payments use test mode only; configure `RAZORPAY_KEY_ID`
(must begin with `rzp_test_`), `RAZORPAY_KEY_SECRET`, and
`RAZORPAY_WEBHOOK_SECRET` in the server environment. Configure the Razorpay
test webhook to send `payment.captured` events to
`https://<your-domain>/payments/razorpay/webhook`. Keep all three values in a
deployment secret store; never commit them. A Razorpay payment is recorded as
complete only after server-side signature and captured-payment verification or
a valid signed webhook. Enable automatic capture for the test account; an
authorized-but-uncaptured payment remains pending. Workers can review pending
and completed records from the My earnings page.

After migration 009, enable ratings and reviews with:

```text
source backend/migrations/010_job_reviews.sql
```

Only the hired worker and the job's employer can review each other, and only
after work has been verified and its payment has completed. Each participant
can submit one 1-to-5-star review with written feedback per job. Profile ratings
and recent reviews are visible to signed-in WorkConnect users; profile pages do
not expose email addresses or phone numbers.

After migration 010, add persistent notifications when an employer hires a
worker by running:

```text
source backend/migrations/011_worker_hire_notifications.sql
```

The hired notification is saved with the employer's status update and appears
on the worker's hired-jobs page. The per-application notification key prevents
duplicate hire notices.

After migration 011, enable worker profile photos with:

```text
source backend/migrations/012_worker_profile_photos.sql
```

Profile photos are limited to 5 MB and are decoded and re-encoded as JPG, PNG,
or WEBP before being saved under `backend/uploads/worker_profiles`. They are
served through an authenticated WorkConnect route rather than the public static
file directory. New databases created from `backend/schema.sql` already include
the nullable worker photo path column.

After migration 012, enable worker identity verification with:

```text
source backend/migrations/013_worker_profile_verification.sql
```

Administrators are existing accounts explicitly promoted in MySQL; there is no
public administrator registration. After confirming the intended account, set
its `is_admin` flag:

```sql
UPDATE users SET is_admin = TRUE WHERE email = 'admin@example.com';
```

The administrator must sign in again to receive the admin navigation. Admin
routes also recheck the database flag before granting access. Identity
documents may be one PDF, JPG, JPEG, PNG, or WEBP file up to 10 MB. Image files
are decoded and re-encoded; documents are stored outside the static directory,
reviewable only by authorized administrators, and deleted after approval or
rejection. The review decision, administrator, timestamp, and any rejection
reason remain in the database. Workers see their status and rejection reason;
public worker profiles expose only the identity-verification status.
Identity verification is separate from job-specific arrival verification.

After migration 013, enable job-specific arrival verification with:

```text
source backend/migrations/014_job_arrival_verification.sql
```

Each hired application receives an 8-digit, job-specific code derived from a
server secret and a random salt. Codes expire after 24 hours; a worker can
refresh an expired code from the hired job details page. Employers verify the
code from that job's applicant page, either by scanning the QR code in a
supported browser or by entering the code manually. Five invalid attempts
temporarily lock verification for 15 minutes. Only an employer-verified
arrival allows a worker to start new work. Attendance history is shown on the
relevant employer applicant page. Legacy arrival records remain unverified;
work already in progress before this feature remains available for completion.
Configure a stable `FLASK_SECRET_KEY` in the server environment because it is
used to derive the codes; do not expose it to browsers or commit it.

After migration 014, enable worker experience and email privacy controls with:

```text
source backend/migrations/015_worker_profile_details.sql
```

Existing worker records default to no experience value and private public-profile
email visibility. Workers can add their years of experience and opt in to show
their account email on their signed-in public profile. Applicant contact
details continue to follow the existing application workflow.

After migration 015, add database-backed persistent storage for worker profile
photos (used automatically when local filesystem uploads are unavailable, such
as serverless deployments) with:

```text
source backend/migrations/016_worker_profile_photos_storage.sql
```

For per-user application notifications and browser push subscriptions, apply
migration 017 after migration 016:

```text
source backend/migrations/017_web_push_notifications.sql
```

New databases created from `backend/schema.sql` already include these tables.
Install dependencies from `requirements.txt`, then generate one stable VAPID
key pair with `python -m backend.generate_vapid_keys`. Set the printed
`VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT` in the local
`.env` or deployment secret store. Replace the subject placeholder with a
monitored `mailto:` address. Keep the private key secret and stable; rotating
it invalidates existing browser subscriptions.

Push subscription management requires an HTTPS origin (localhost is allowed
for development). Set `SESSION_COOKIE_SECURE=true` in production. Android
Chrome/Firefox and compatible browsers can subscribe from the dashboard. On
iPhone or iPad, use iOS/iPadOS 16.4 or newer, open WorkConnect in Safari, add it
to the Home Screen, and enable notifications from the installed app. In-app
notification history remains available when push is unsupported or disabled.

To populate fictional sample records for a local check, run this at the MySQL
prompt after the schema:

```text
source backend/seed.sql
```

For regular app use, create a dedicated MySQL account with access only to the
`workconnect` database instead of using the MySQL root account. For example,
run the following as an administrator, replacing the placeholder with a
strong, unique password:

```sql
CREATE USER 'workconnect_app'@'localhost' IDENTIFIED BY 'REPLACE_WITH_A_STRONG_PASSWORD';
GRANT SELECT, INSERT, UPDATE, DELETE ON workconnect.* TO 'workconnect_app'@'localhost';
```

## 3. Set connection environment variables

In PowerShell, set the non-secret settings and enter the password without
echoing it:

```powershell
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_DATABASE = "workconnect"
$env:MYSQL_USER = "workconnect_app"
$securePassword = Read-Host "MySQL password" -AsSecureString
$env:MYSQL_PASSWORD = [System.Net.NetworkCredential]::new("", $securePassword).Password
```

Flask sessions also require a secret key. Generate a random key for the current
PowerShell session (store a stable secret in your deployment environment):

```powershell
$env:FLASK_SECRET_KEY = py -c "import secrets; print(secrets.token_hex(32))"
```

For HTTPS deployments, enable secure session cookies:

```powershell
$env:SESSION_COOKIE_SECURE = "true"
```

The settings are read when the first request asks for a connection. `MYSQL_USER`
and `MYSQL_PASSWORD` are required; host, port, and database default to
`127.0.0.1`, `3306`, and `workconnect`. Set the variables again in each new
PowerShell session, or configure them through your operating system's
environment-variable or secret-management facility.

Do not commit passwords or a populated `.env` file. The connection helper logs
only generic error messages and raises sanitized exceptions; routes should not
send exception details or credentials to browser responses. Use parameterized
SQL queries, and explicitly commit or roll back write transactions.

## 4. Verify the database connection

With the environment variables set in the current PowerShell session, run:

```powershell
python -m flask --app backend.app check-db
```

The command reads up to five recent job rows using a parameterized query. It
prints only the number of rows and their IDs, never the connection settings or
credentials. A successful check that reads zero rows means the connection and
query worked, but the jobs table is empty.

## 5. Start Flask

```powershell
python -m flask --app backend.app run
```

Route code can import `get_db_connection` from `backend/database.py`, create
and close cursors in the route, and use the returned connection for
parameterized queries.

# WorkConnect

WorkConnect is a local-services job marketplace that connects workers with
people and businesses looking to hire for nearby work. The project includes a
Flask application, a MySQL database, and a responsive frontend served by Flask.

## Features

- Worker and employer accounts with role-based pages and protected actions.
- Local job listings, category/location filtering, applications, and hiring.
- Worker profiles, profile photos, skills, work history, reviews, and ratings.
- Private identity-document submissions with administrator-reviewed status.
- Separate, job-specific arrival verification using an expiring QR code or OTP.
- Employer attendance history, worker-employer chat, and work completion
  verification.
- Per-user application notification history and optional browser push alerts.
- Payment tracking and optional Razorpay, Twilio Verify, and Google Maps
  integrations.

Identity verification and a job's arrival check-in are separate checks. Identity
verification records an administrator's review; arrival verification confirms
the assigned worker at a particular job.

## Technologies

- HTML, CSS, and vanilla JavaScript
- Python and Flask
- MySQL with `mysql-connector-python`
- Pillow for profile-image validation and processing
- `qrcode` for job-arrival QR codes
- `pywebpush` for VAPID-authenticated browser push notifications

## Project layout

```text
backend/       Flask application, database access, schema, and migrations
static/        CSS and JavaScript assets
templates/     Jinja HTML templates
tests/         Automated application tests
requirements.txt
DATABASE_SETUP.md
```

The HTML pages and static assets are served by Flask; a separate frontend
package manager or build step is not required.

## Prerequisites

- Python 3.10 or newer
- MySQL 8.0 or newer
- Git

## Local setup

From the project directory:

1. Create and activate a virtual environment:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   On macOS or Linux, use `python3 -m venv .venv` and
   `source .venv/bin/activate`.

2. Install the backend dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Create a local environment file:

   ```powershell
   Copy-Item .env.example .env
   ```

   Edit `.env` with your local MySQL username and password. Replace
   `FLASK_SECRET_KEY` with a random value of at least 32 characters. For
   example, generate one with:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   Keep `.env` private. Do not put credentials in source files or commit them
   to GitHub.

## MySQL setup

For a new database, start the MySQL client and load the complete schema:

```text
mysql -u root -p
source backend/schema.sql
```

The schema creates the `workconnect` database and tables. For local
development, you can create a dedicated application account at the MySQL
prompt:

```sql
CREATE USER 'workconnect_app'@'localhost'
  IDENTIFIED BY 'replace_with_a_strong_local_password';
GRANT SELECT, INSERT, UPDATE, DELETE ON workconnect.*
  TO 'workconnect_app'@'localhost';
```

Use the same account and password in `MYSQL_USER` and `MYSQL_PASSWORD` in
`.env`. The application does not create database tables at startup. Existing
database migrations should be run by an administrator account.

For an existing database, do not reload the full schema over existing records.
Back up the database, then apply only the migrations it still needs, in
sequence. See [DATABASE_SETUP.md](./DATABASE_SETUP.md) for the migration
history and integration-specific configuration.

## Frontend setup

There is no separate frontend server. Flask serves templates from `templates/`
and CSS/JavaScript from `static/`. Once the backend is running, open the local
URL in a browser to use the frontend.

## Run the application

From the project root, with the virtual environment active and `.env`
configured:

```powershell
python -m flask --app backend.app run --debug
```

Flask prints the local URL (normally `http://127.0.0.1:5000`). The development
server is intended for local development, not public production hosting.

## Vercel deployment

The root `pyproject.toml` points Vercel to the existing Flask instance exposed
by `api/index.py`. Vercel routes requests to that Flask app, including the
homepage and its existing application routes. Its configured build step copies
`static/` into `public/static/` so Vercel can serve CSS, JavaScript, and other
static assets directly while preserving the existing `/static/...` URLs.
The `.python-version` file pins the Vercel runtime to Python 3.12.

Set the Vercel project root to the repository root. Add these environment
variables in Vercel for each deployment environment:

- `FLASK_SECRET_KEY` (at least 32 characters)
- `MYSQL_HOST` (a remotely reachable database host)
- `MYSQL_PORT`
- `MYSQL_DATABASE`
- `MYSQL_USER`
- `MYSQL_PASSWORD`

For browser push, also add `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and
`VAPID_SUBJECT` to each Vercel deployment environment. Generate a stable key
pair with `python -m backend.generate_vapid_keys`; store the private key only
as a deployment secret. Apply migration 017 before enabling subscriptions.

The app intentionally refuses to start without a valid `FLASK_SECRET_KEY` and
MySQL username/password. The database host must not be `localhost` or
`127.0.0.1`. Set `SESSION_COOKIE_SECURE=true` for Vercel's HTTPS deployment.
Configure Google Maps, Twilio Verify, Razorpay, and Web Push variables only
when enabling those optional integrations. Push also requires
`VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT`; see
[DATABASE_SETUP.md](./DATABASE_SETUP.md) for key generation, migration, and
iOS Home Screen installation instructions.

If a custom Vercel Build Command is configured in Project Settings, set it to
`python build_vercel.py` so the static asset copy runs during deployment.

Worker photos and identity documents currently use local filesystem storage;
configure persistent external storage before relying on uploads in a serverless
deployment.

## Run tests

The tests use Python's standard-library `unittest` runner:

```powershell
python -m unittest discover -s tests -v
```

## Optional integrations

Core pages and workflows can run without third-party service credentials.
Configure these only when enabling their corresponding features:

- Google Maps: `GOOGLE_MAPS_API_KEY`
- Twilio Verify: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and
  `TWILIO_VERIFY_SERVICE_SID`
- Razorpay: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and
  `RAZORPAY_WEBHOOK_SECRET`

Employer phone verification requires all three Twilio Verify settings. When
they are missing or invalid, WorkConnect keeps the number unverified and shows
which settings must be configured; it never treats an unavailable provider as
a successful verification.

Use restricted keys and store production secrets in the hosting provider's
secret manager. Do not commit credentials.

## Private and local data

Worker photos and identity documents are runtime uploads and must stay out of
version control. `.gitignore` excludes upload folders, environment files,
virtual environments, and Python/test caches. The local `backend/seed.sql` is
also excluded until its contact-like values have been reviewed and sanitized.

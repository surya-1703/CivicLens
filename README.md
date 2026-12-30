# CivicLens

CivicLens is a community problem reporting and resolution platform. It includes
a responsive homepage, role-based authentication, and a citizen reporting
system for public-space issues. Administrators can review reports and manage
maintenance assignments; maintenance teams can accept assigned work, add
progress notes and photos, and submit completion requests for admin approval.
Authenticated users can also explore a privacy-conscious map of reported
locations and follow complaint timelines.

## Requirements

- Python 3.10 or newer
- pip

## Set up locally

Open a terminal in this project folder, then create and activate a virtual
environment. This keeps CivicLens's Python packages separate from other
projects.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

If `.env` already exists, do not overwrite it. Generate a private signing key:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the generated value into `SECRET_KEY` in `.env`. Keep `.env` private; it
is excluded from version control. `DATABASE_URL` defaults to SQLite in the
`instance` folder.

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the generated key into `SECRET_KEY` in `.env`.

## Prepare the database

With the virtual environment active, create any missing tables and apply the
safe, additive authentication and reporting schema updates:

```powershell
flask --app run.py init-db
flask --app run.py upgrade-auth-schema
flask --app run.py upgrade-reporting-schema
flask --app run.py upgrade-admin-schema
flask --app run.py upgrade-maintenance-schema
```

The upgrade commands add missing schema fields and indexes, install any missing
standard categories, and expand the complaint workflow statuses. The admin
upgrade preserves existing complaint and history records, gives existing
complaints a medium priority, and links existing maintenance accounts to the
team directory. The maintenance upgrade adds team specializations and private
task-update/photo storage, citizen-sharing flags, and map/timeline indexes.
Existing users, complaints, assignments, custom categories, and status history
are preserved. The upgrades are safe to run again.

## Create the first administrator

Administrator accounts cannot be registered through the public website. Create
the first one from a terminal using secure password prompts:

```powershell
flask --app run.py create-admin
```

The command only creates an administrator if none exists. It does not take a
password on the command line. Public registration always creates citizen
accounts. Once signed in, an administrator can create maintenance accounts
from the admin portal.

## Start the app

```powershell
python run.py
```

Open <http://127.0.0.1:5000>. Stop the development server with `Ctrl+C`. Do not
use Flask's development server in production. For production over HTTPS, set
`SESSION_COOKIE_SECURE=1` in the deployment environment.

## Run tests

```powershell
python -m pytest
```

## Project structure

```text
CivicLens/
├── civiclens/
│   ├── admin/
│   │   ├── __init__.py
│   │   ├── forms.py
│   │   └── routes.py
│   ├── auth/
│   │   ├── __init__.py
│   │   ├── forms.py
│   │   ├── routes.py
│   └── tracking.py
│   │   └── validators.py
│   ├── maintenance/
│   │   ├── __init__.py
│   │   ├── forms.py
│   │   └── routes.py
│   ├── maps/
│   │   ├── __init__.py
│   │   └── routes.py
│   ├── reporting/
│   │   ├── categories.py
│   │   ├── forms.py
│   │   ├── routes.py
│   │   └── uploads.py
│   ├── static/
│   │   ├── css/style.css
│   │   └── js/
│   │       ├── auth.js
│   │       ├── complaint_map.js
│   │       └── reporting.js
│   ├── templates/
│   │   ├── maps/map.html
│   │   ├── admin/
│   │   │   ├── completion_requests.html
│   │   │   ├── analytics.html
│   │   │   ├── assignments.html
│   │   │   ├── base.html
│   │   │   ├── complaint_detail.html
│   │   │   ├── complaints.html
│   │   │   ├── dashboard.html
│   │   │   ├── profile.html
│   │   │   └── teams.html
│   │   ├── auth/
│   │   ├── maintenance/
│   │   │   ├── base.html
│   │   │   ├── dashboard.html
│   │   │   ├── history.html
│   │   │   ├── profile.html
│   │   │   ├── task_detail.html
│   │   │   └── tasks.html
│   │   ├── reporting/
│   │   ├── 413.html
│   │   ├── base.html
│   │   ├── home.html
│   │   ├── portal.html
│   │   └── profile.html
│   ├── __init__.py
│   ├── commands.py
│   ├── config.py
│   ├── extensions.py
│   ├── models.py
│   ├── portals.py
│   └── routes.py
├── tests/
│   ├── test_admin.py
│   ├── test_app.py
│   ├── test_auth.py
│   ├── test_maintenance.py
│   ├── test_maps.py
│   └── test_reporting.py
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
└── run.py
```

## What's available

- Public CivicLens homepage
- A portal selector with separate citizen, admin, and maintenance-team login
  pages
- Citizen registration and sign-in, with secure password hashes
- CSRF-protected forms, feedback for invalid input, and password visibility
- Sign out and private citizen profile editing
- Server-verified roles and role-specific dashboard redirects
- Citizen, administrator, and maintenance-team role-protected portal routes
- First-admin initialization from the Flask CLI and admin-only maintenance
  account creation
- Citizen complaint forms with category, address, optional map pin, and optional
  photo
- Private report list and detail pages, including attached photos and status
  history
- Citizen dashboard statistics and recent reports from the database
- Server-validated JPG, JPEG, PNG, and WEBP uploads, stored outside public
  static files
- Admin dashboard with live complaint, workflow, and category statistics
- Admin complaint search, filtering, sorting, detail review, and private photo
  access
- Audited status verification and rejection with a required rejection reason
- Saved complaint priorities and verified-report maintenance team assignments
- Maintenance team directory, availability controls, assignment history,
- category specializations, account activation, administrator password resets,
  analytics, and administrator profile settings
- Maintenance dashboard and scoped task list, task history, profile settings,
  private task details, and assignment notes
- Audited task acceptance, work-start, progress notes/photos, and completion
  requests; administrators can approve requests as resolved or return them
  with a required reason
- Phase 1 models: User, Category, Complaint, MaintenanceTeam, Assignment, and
  StatusHistory, plus assignment-linked task updates and photos
- Leaflet/OpenStreetMap complaint map with live category, status, priority, and
  date filters; map results omit citizen contact details and are scoped to the
  signed-in role
- Chronological citizen, administrator, and maintenance complaint timelines;
  citizens see only status notes and work updates explicitly shared with them
- Admin dashboard and complaint list indicators for unresolved reports older
  than the configurable `COMPLAINT_DELAY_DAYS` threshold (14 days by default)

## Phase 5 workflow

1. Sign in as an administrator and create a maintenance account with a
   specialization. The initial password is stored as a secure hash.
2. Verify a complaint and assign it to an available team matching its category
   (or to a team without a specific specialization).
3. Sign in through the Maintenance Team portal. The team accepts the task,
   starts work, and records progress notes/photos.
4. Submit completion notes/photos for admin verification. The request appears
   on the admin dashboard and in **Completion requests**.
5. The administrator approves the request to resolve the complaint, or returns
   it with a reason so the team can continue work.

Maintenance accounts cannot register publicly or set complaints to Resolved.
Task pages and work photos are scoped to the latest assignment for the signed-in
team.

## Phase 6: maps and tracking

After applying `upgrade-maintenance-schema`, citizens, administrators, and
maintenance team members can open **Community map** or **Complaint map** from
their navigation. Leaflet displays only complaints with valid stored
coordinates. Filters are applied against the database; complaints without a
location remain available in the normal report and task lists.

Citizens can open details only for their own map markers. Administrators can
open any complaint, while maintenance members see only locations on their
current assignments. Map responses contain no address, description, name,
email, or phone number. Citizen timelines show only updates explicitly shared
by an administrator or maintenance member; existing history and work notes
remain private by default. The admin dashboard’s delayed-report count and list
use `COMPLAINT_DELAY_DAYS` (14 days by default), which can be overridden by the
application configuration.

## Phase 7: Production readiness

### Environments and configuration
CivicLens separates `development`, `testing`, and `production` configurations in
`civiclens/config.py`. Select the environment with `APP_ENV` (falls back to
`FLASK_ENV`, defaults to `development`).

| Variable | Default (dev / prod) | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `testing`, or `production` |
| `SECRET_KEY` | Required (min 32 chars) | Session/CSRF signing; weak/placeholder keys rejected in production |
| `DATABASE_URL` | `sqlite:///civiclens.db` / required | SQLite or PostgreSQL (`postgres://` normalized to `postgresql://`) |
| `FLASK_DEBUG` | `1` / forbidden | Refused in production |
| `SESSION_COOKIE_SECURE` | `0` / `1` | Secure cookie flag over HTTPS |
| `REMEMBER_COOKIE_SECURE` | `0` / matches session | Secure remember-cookie flag |
| `PREFERRED_URL_SCHEME` | `http` / `https` | URL generation scheme |
| `TRUST_PROXY_COUNT` | `0` / `1` | Enables `ProxyFix` behind reverse proxies |
| `UPLOAD_FOLDER` | `<instance>/uploads` | Persistent directory for private uploads |
| `COMPLAINT_DELAY_DAYS` | `14` | Threshold for delayed/overdue indicators |
| `MAX_CONTENT_LENGTH` | `6291456` (6 MB) | Maximum request body size |
| `MAX_IMAGE_SIZE` | `5242880` (5 MB) | Maximum image upload size |
| `WTF_CSRF_TIME_LIMIT` | `3600` | CSRF token lifetime in seconds |
| `LOG_LEVEL` | `INFO` | Logging level |
| `LOG_FORMAT` | `text` / `json` | Structured JSON logs in production with automatic secret/email redaction |

### Database migrations (Flask-Migrate / Alembic)
CivicLens includes Alembic migrations under `migrations/` configured with
`render_as_batch=True` and PostgreSQL-compatible defaults (`sa.true()`,
`sa.false()`, `sa.func.now()`).

```bash
flask --app run.py db upgrade
```

For existing pre-Alembic SQLite databases created before Phase 7, do **not**
overwrite `instance/civiclens.db`; keep using the additive CLI upgrade commands
or stamp the schema once you have backed up the database and added the new
tables/constraints.

### Production server & deployment
- WSGI entrypoint: `wsgi:app`
- Gunicorn config: `gunicorn.conf.py` (Linux/container environments)
- Process file: `Procfile`
- Container build: `Dockerfile` (non-root user, built-in `/health` healthcheck)
- Blueprint: `render.yaml` (persistent upload disk, generated `SECRET_KEY`)

```bash
gunicorn --config gunicorn.conf.py wsgi:app
```

### Health checks and security
- `GET /health`: lightweight liveness probe (`{"status": "ok"}`).
- `GET /health/ready`: checks database connectivity and upload folder writability.
- Strict security headers (`X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, and HSTS
  on HTTPS/production).
- Private upload storage validated against path traversal and served only with
  `Cache-Control: private, no-store`.
- Graceful `400`, `403`, `404`, `413`, and `500` error handlers (JSON for `/api/`).

## Phase 8: Notifications
- In-app notifications stored in `notifications` with per-user preferences in
  `notification_preferences` and deduplication via `dedupe_key`.
- Routes: `/notifications`, `/notifications/<id>/read`,
  `/notifications/read-all`, `/notifications/preferences`,
  `/api/notifications/unread-count`.
- Privacy-safe summaries only — internal admin/maintenance notes are never
  copied into citizen notifications or emails.
- Optional SMTP email delivery (`MAIL_ENABLED=1`, `MAIL_HOST`, `MAIL_PORT`,
  `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_USE_TLS`, `MAIL_USE_SSL`, `MAIL_FROM`,
  `MAIL_TIMEOUT`). Delivery failures are logged and never crash workflows.

## Phase 9: Advanced complaint management
- **Citizens:** edit/cancel eligible (`submitted` or `under_review`) complaints,
  search/filter/sort/paginate `/citizen/reports`.
- **Administrators:** category management (`/admin/categories`), advanced
  filters (`from_date`, `to_date`, `unassigned`, `sort=delayed|updated`),
  private priority-change audit trail, and per-team workload stats.
- **Maintenance:** overdue count on dashboard, paginated/searchable task list
  and history, latest completion review feedback banner, and self-managed team
  availability toggle on `/maintenance/profile`.

## Phase 10: UX, performance, and PWA
- Eager loading and pagination across citizen, admin, and maintenance views,
  plus lazy-loaded list thumbnails.
- Keyboard focus-visible rings, skip-to-content link, and responsive styles.
- Installable web app manifest (`/static/manifest.webmanifest`), SVG icons,
  offline fallback (`/static/offline.html`), and security-scoped service worker
  (`/static/sw.js`) that **never caches** `/api/`, `/auth/`, `/citizen/`,
  `/admin/`, `/maintenance/`, `/notifications`, `/portal`, or `/map`.

## Phase 11: CI/CD
- `.github/workflows/ci.yml`: runs syntax checks, app/production import checks,
  Alembic migration verification, and the full pytest suite on pushes and pull
  requests to `main`.
- `.github/workflows/deploy.yml`: gated on CI passing; triggers
  `DEPLOY_HOOK_URL` only when configured in repository secrets.

## Known limitations & external configuration required
The following require external infrastructure or credentials before going live:
1. A managed **PostgreSQL** instance (`DATABASE_URL`) and `psycopg[binary]`
   installed in the Linux/container runtime.
2. **SMTP credentials** (`MAIL_*`) if email notifications are enabled.
3. A **hosting platform** (Docker host, Render, Railway, etc.) with HTTPS, a
   reverse proxy, and a persistent mounted volume for `UPLOAD_FOLDER`.
4. **Gunicorn** runs on POSIX/Linux/Docker (not natively on Windows).
5. GitHub repository secret `DEPLOY_HOOK_URL` for automated deployment.


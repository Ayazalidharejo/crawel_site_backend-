# Get Idea Backend

FastAPI backend for website management, crawling, SEO and content audits,
technology/feature detection, analysis history, competitor comparisons, and
authentication. The frontend is a separate application.

## Requirements

- Python version supported by the installed project dependencies.
- PostgreSQL.
- PowerShell on Windows (commands below assume the backend directory is current).

## Configuration

Create `backend\.env` (do not overwrite an existing file) from
[`.env.example`](./.env.example), then set the real PostgreSQL credentials and
a private session secret. Generate a secret with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Variable | Purpose |
| --- | --- |
| `APP_NAME`, `APP_VERSION` | OpenAPI title and version. |
| `DEBUG` | Development diagnostics. Set `False` in production. |
| `DATABASE_URL` | SQLAlchemy PostgreSQL URL; use `postgresql+psycopg://...`. |
| `SESSION_SECRET_KEY` | Session signing key; at least 32 characters. Required when `DEBUG=False`. |
| `SESSION_MAX_AGE_SECONDS` | Session cookie lifetime. |
| `SESSION_COOKIE_NAME` | Session cookie name. |
| `SESSION_COOKIE_SAME_SITE` | `lax`, `strict`, or `none`; `none` requires HTTPS. |
| `SESSION_COOKIE_SECURE` | Set `True` to require HTTPS for the cookie. |
| `FRONTEND_ORIGIN` | Exact origin allowed by credentialed CORS. |
| `AUTH_RATE_LIMIT_ATTEMPTS` | Failed authentication attempts before throttling. |
| `AUTH_RATE_LIMIT_WINDOW_SECONDS` | Authentication throttling window. |

Never commit `.env` or use the example database password in a real environment.
Special characters in a database URL password must be URL-encoded.

## PostgreSQL and migrations

Create an empty PostgreSQL database named `get_idea` using pgAdmin or:

```powershell
createdb -U postgres get_idea
```

From `backend\`, run:

```powershell
.\venv\Scripts\python.exe -m alembic upgrade head
.\venv\Scripts\python.exe -m alembic current
.\venv\Scripts\python.exe -m alembic check
```

The application uses PostgreSQL. SQLite is used only by isolated automated
tests; do not point tests at a production database.

## Install, run, and test

From `backend\`:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Interactive API documentation is at `http://127.0.0.1:8000/docs`; the OpenAPI
schema is at `http://127.0.0.1:8000/openapi.json`.

Run the isolated tests and syntax compilation with:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
.\venv\Scripts\python.exe -m compileall -q app migrations tests
```

## API workflow

All API routes are under `/api/v1`. Most website operations require a logged-in
session and ownership of the website.

1. `POST /api/v1/auth/register` with `{ "email": "...", "password": "..." }`.
2. `POST /api/v1/auth/login` with the same credentials; retain the session cookie.
3. `GET /api/v1/auth/csrf`; send the returned value as `X-CSRF-Token` on
   state-changing cookie-authenticated requests.
4. `POST /api/v1/websites` to register a website.
5. To crawl asynchronously, submit
   `POST /api/v1/websites/{website_id}/jobs` with
   `{ "job_type": "full" }`. Poll `GET /api/v1/websites/{website_id}/jobs/{job_id}`;
   list job history at `GET /api/v1/websites/{website_id}/jobs`.
   `POST /api/v1/websites/{website_id}/crawl` is also an asynchronous crawl-only
   alias and returns the same kind of job record.
6. Read the resulting reports from:
   - `POST /api/v1/websites/{website_id}/analyze`
   - `GET /api/v1/websites/{website_id}/analyses`
   - `GET /api/v1/websites/{website_id}/analyses/{analysis_id}`
   - `GET /api/v1/websites/{website_id}/seo`
   - `GET /api/v1/websites/{website_id}/content`
   - `GET /api/v1/websites/{website_id}/structure`
7. Competitor routes are under
   `/api/v1/websites/{website_id}/competitors` and include association,
   listing, detail, and comparison operations.

Health checks: `GET /api/v1/health` and `GET /api/v1/health/database`.

## Architecture and operational notes

- API routers validate/authenticate requests; service modules own crawler,
  analysis, persistence, and report logic.
- Crawls persist pages and links; SEO/content/structure reports analyze stored
  data and do not initiate network fetches.
- The crawler restricts schemes, validates public destinations, pins validated
  DNS addresses for the HTTP connection, validates redirects, limits response
  size and redirects, applies timeouts, and observes robots.txt before crawling
  pages. Sitemap parsing is bounded. It does not infer redirect chains when
  redirect history is not persisted.
- Cookie authentication uses HttpOnly signed sessions, CSRF checks on
  state-changing routes, ownership checks, and throttling for authentication.
- Analysis history stores separate versioned reports; comparison routes report
  differences between saved analyses.
- Background jobs use an in-process bounded thread pool, not a durable external
  queue. Run a single Uvicorn process for this job implementation; jobs can be
  marked interrupted after process restart.
- Content language and source freshness cannot be established unless the
  relevant evidence is present in stored crawl data. Content classification is
  a URL-path heuristic, not semantic classification.
- Competitor comparisons use saved crawl/analysis data and do not reveal
  private analytics, traffic, or other non-public information.

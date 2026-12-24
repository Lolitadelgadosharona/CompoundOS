# CompoundOS

CompoundOS is a personal, local AI Family Office and Wealth Operating System.
Sprint 006 adds the AI Investment Committee: multi-perspective decision support
with deterministic evidence, provider abstraction, and mandatory Owner confirmation.

> **Security boundary:** On your computer CompoundOS has no login and listens on
> 127.0.0.1 only. Never expose that setup to the internet. To use it from
> elsewhere, follow [the server guide](docs/DEPLOYMENT_RUNBOOK.md), which adds
> HTTPS, sign-in and encrypted backups.

## Current Scope

- Create, read, and update the sole `HouseholdProfile` at `/household`.
- Author Investment Policy Draft text and target allocations at `/policy`;
  publish immutable Version snapshots.
- Record Portfolio holdings through `/portfolio` with decimal precision,
  draft/confirm lifecycle, and snapshot history.
- Create and manage Decision Journal entries at `/decisions`.
- Configure Guardian monitoring checks at `/guardian`; run evaluations.
- **Schedule automated Guardian evaluations at `/automation`** — daily
  schedules with IANA timezone, created disabled by default, requiring
  explicit enable.  Manual one-shot triggers, run history, Worker status.
- A standalone Worker process connects directly to PostgreSQL (not HTTP).
- 491 PostgreSQL / 136 non-PostgreSQL / 242 frontend test baseline.
- Keep broker, trading, recommendation, market data, AI/LLM, and
  authentication behavior outside the current implementation.

## Repository Layout

- apps/api: FastAPI backend service
- frontend: Next.js frontend application (App Router)
- migrations: explicit Alembic database migrations (0001–0011)
- docs: product, architecture, and governance documentation
- tests: backend health, API, validation, migration, and PostgreSQL integration tests

## Automation (/automation)

The Automation workspace lets the Owner create daily schedules for Guardian
evaluation.  Schedules are **created disabled** — enable them explicitly after
review.  The Worker process connects directly to PostgreSQL; it never calls
the FastAPI HTTP server.

### Schedule lifecycle

1. Create a schedule (job type, execution time, IANA timezone)
2. Review and **explicitly enable** the schedule
3. The Worker picks up due schedules and executes them
4. View run history and attempt details in the dashboard
5. Disable or delete schedules at any time

### Manual trigger

Use "Trigger run now" on a schedule detail to create a one-shot manual run.
This creates a new Run — it never modifies existing Run history.

### Worker

The Worker runs as a separate process (`python -m apps.cli worker` or via
launchd).  The `/automation` page shows Worker status (read-only) —
it does **not** start, stop, or restart the Worker from the browser.

### Database safety

The test database name **must end with `_test`** (e.g., `compoundos_test`).
Destructive tests are rejected against non-test databases.  Run the full
PostgreSQL suite with:

```
COMPOUNDOS_REQUIRE_POSTGRES_TESTS=1 \
TEST_DATABASE_URL="postgresql+psycopg://user:pass@localhost:5432/compoundos_test" \
DATABASE_URL="$TEST_DATABASE_URL" \
pytest -q -m postgres
```

Never run destructive tests against the `compoundos` development database.

## Local Development

### Prerequisites

- Node.js 22.x
- npm 10.x (the repository standard; use the committed `package-lock.json`)
- Python 3.9 or newer
- PostgreSQL 16 for local database-backed API work, or Docker with Compose

Sprint 001.1 uses Next.js 16.2.10 with TypeScript. See
`docs/ADR/0001-frontend-framework-and-package-manager.md` for the accepted version
and package-manager decision.

### Start everything on this computer

After the one-time setup below (`.venv`, `npm ci`, migrated database):

```bash
scripts/start-local.sh
```

It starts the API, the scheduled-job worker and the web app, then prints the
address. It uses the `compoundos` database on `127.0.0.1:5432`, not a Docker
one, and never migrates by itself. Everything listens on `127.0.0.1` only,
because development mode has no login. Stop it with Ctrl+C.

On a Mac you can start it with a double click instead. This puts a CompoundOS app on
the desktop:

```bash
scripts/desktop/install.sh
```

The app starts everything and opens the page. Quit it from the Dock to stop CompoundOS.
It does not start by itself at login. Its log is `~/Library/Logs/CompoundOS.log`. Run
the script again after moving this folder.

### Portfolio alerts

The Goals page (`/goals`) checks four things: one holding above your limit, a mix
outside its target range, a fall larger than you accept, and falling behind the
goal. It also warns when data is out of date. The limits are the ones in your
published investment policy and your goal. A check that cannot run is listed with
the reason.

Turn on Mac notifications on the same page. The worker started by
`scripts/start-local.sh` checks every 15 minutes, so notifications arrive only
while it is running. They contain no amounts or holdings and go to no outside
service. For fresh data, enable the daily net worth job on the Automation page.

While notifications are on, the worker also refreshes prices and records net worth every
15 minutes during US trading hours, once you have a goal and holdings. A fall below your
limit is therefore noticed the same day. The fall is measured on everything you recorded,
cash included, from its highest daily value. Quiet hours delay an alert.

### Daily scan of US stocks

With notifications on, a goal and Claude connected, the worker looks through US-listed
companies once after each trading day and asks Claude to study up to 10 of them. Results are
on the `/ideas` page, and a notification follows when Claude recommends a company. The trend
rules are arithmetic on past prices and have not been shown to predict anything. Banks,
insurers, property companies, companies without profit and most foreign ones are left out.

### Rebalancing and growth ideas

The `/ideas` page does two calculations. Neither uses AI or places orders.

- **Rebalancing** compares holdings with the targets in the Investment workspace.
  It shows how to correct drift with new money only, and what selling the excess
  would look like. Taxes, fees and lot sizes are not counted.
- **US growth companies** filters company filings from the SEC by sales growth,
  size and profit. The rules are on the page and can be changed. It is a list to
  research, not advice to buy.

The SEC asks automated clients to give a contact address. Set
`COMPOUNDOS_SEC_CONTACT` if you want to send one; nothing is sent by default.

### Connect Fosun (read-only)

CompoundOS can read cash and holdings from the official Fosun Wealth OpenAPI. It
cannot place orders: only the account, cash and holdings endpoints are allowed.
Run these yourself in your own terminal. Fosun's terms do not allow API keys to
be given to AI tools, so the commands refuse to run inside an AI coding session.

1. `.venv/bin/python -m apps.cli fosun-keygen` creates your key pair and prints
   the public key file. Send Fosun that public key and your fixed IP address.
2. When Fosun approves the request, run
   `.venv/bin/python -m apps.cli fosun-connect` and enter the API address, the
   Fosun public key file and the API key.
3. Later reads happen with each net worth record, or with
   `.venv/bin/python -m apps.cli fosun-sync`.

The private key is stored encrypted in `~/.compoundos/fosun`. Its passphrase and
the API key are in the macOS Keychain. Fosun holdings are left out of everything
sent to AI providers, and AI review of your portfolio is off while Fosun assets
are included. Stock codes are looked up with the market data provider, without
quantities or account details. Options, margin debt and short positions are not supported.

### Backend

1. Create a virtual environment: `python3 -m venv .venv`
2. Activate it: `source .venv/bin/activate`
3. Install dependencies: `python -m pip install -r requirements-dev.txt`
4. Copy `.env.example` to `.env`, then export it for the current shell with
   `set -a; source .env; set +a`.
5. Apply the explicit migration: `alembic upgrade head`
6. Check the migration revision: `alembic current`
7. Start the API: `python -m uvicorn apps.api.main:app --reload`

The backend is available at `http://localhost:8000`; its health endpoint is
`GET /api/health`.

The application never creates tables implicitly at startup. Migration to Alembic
head is a required, separate step.

### Household API

FastAPI publishes interactive local API documentation at `http://127.0.0.1:8000/docs`.
Slice 1 exposes only:

- `POST /api/households` — create the sole profile; a later create returns 409
- `GET /api/households/current` — read the profile; returns 404 when absent
- `PATCH /api/households/current` — update approved fields; empty/no-op returns 400
- `GET /api/households/current/audit-events` — read the stable audit timeline

Request bodies reject undeclared fields. Responses use explicit schemas and do
not expose ORM-only singleton state.

### Investment Policy API

Slice 2B exposes the local-only backend contracts documented by FastAPI at
`http://127.0.0.1:8000/docs`. The API supports the sole Policy and Draft,
whole-collection allocation replacement, immutable publication, version reads,
and a Policy-filtered audit timeline under `/api/policies`.

Percentages are JSON decimal strings such as `"12.50"`. These endpoints record
only user-entered policy information; they do not evaluate, recommend, score, or
execute anything.

## AI Investment Committee (/committee)

The Committee workspace lets the Owner submit investment proposals for
structured multi-perspective analysis.  The system extracts deterministic
evidence from your Household, Policy, Portfolio, Guardian Events, and
Decision Journal — then sends only minimized structured facts to an
external LLM provider.

### Session lifecycle

1. Create a session with a title and proposal
2. Review the privacy preview — see exactly what data will be sent
3. Confirm and run the committee (single structured call, 7 perspectives)
4. View the balanced report: supporting/opposing arguments, risks,
   policy alignment, minority opinions, evidence citations
5. Record your outcome: Accept, Reject, or Defer

### Safety boundaries

- **Manual only**: every session is Owner-initiated.  No automatic triggers.
- **Privacy preview**: full Policy text, Portfolio holdings, quantities,
  and prices are never sent to the provider.
- **No investment advice**: the Committee provides decision support only.
- **No autonomous trading**: no orders, trades, or automatic mutations.
- **Evidence vs inference**: every claim is either cited from evidence
  or explicitly marked as model inference.

### Provider setup

Reviews run through the Claude Code program on your computer, with your own Claude
plan. API keys are never used. Install Claude Code, then sign in once:

```bash
claude auth login
```

### Frontend

1. Change directories: `cd frontend`
2. Install dependencies: `npm ci`
3. Start the development server: `npm run dev`

The frontend is available at `http://127.0.0.1:3000`; its health endpoint is
`GET /api/health`, the Household flow is at `/household`, and the local-only
Investment Policy workflow is at `/policy`.

### Validation

- Database migration: `alembic upgrade head && alembic current`
- Backend lint: `ruff check apps tests`
- Backend tests without a local PostgreSQL URL: `pytest -q` (the explicitly marked
  PostgreSQL integration suite is skipped)
- Real PostgreSQL tests: `TEST_DATABASE_URL="$DATABASE_URL" pytest -q -m postgres -ra`
- CI-equivalent PostgreSQL gate:
  `COMPOUNDOS_REQUIRE_POSTGRES_TESTS=1 TEST_DATABASE_URL="$DATABASE_URL" pytest -q -m postgres -ra`
- Frontend lint: `npm --prefix frontend run lint`
- Frontend type check: `npm --prefix frontend run type-check`
- Frontend tests: `npm --prefix frontend test`
- Frontend production build: `npm --prefix frontend run build`

The project-specific required-mode flag intentionally fails when
`TEST_DATABASE_URL` is missing or empty. It prevents CI configuration regressions
from turning required PostgreSQL coverage into a successful skipped test run.

## Environment Variables

Copy `.env.example` to `.env` and adjust values if needed. The example contains
development-only placeholders and no real secrets.

## Local Infrastructure

The containerized local stack includes the Next.js frontend, FastAPI backend,
PostgreSQL, and Redis:

1. Copy `.env.example` to `.env` if local overrides are needed.
2. Validate the configuration: `docker compose config`
3. Build and start the stack: `docker compose up --build -d`
4. Check service state: `docker compose ps`
5. Verify `http://localhost:3000/api/health` and
   `http://localhost:8000/health`.
6. Stop the stack: `docker compose down`

Compose binds web, API, PostgreSQL, and Redis host ports to `127.0.0.1`. A
one-shot `migrate` service applies Alembic before the API starts. Redis remains
in the development stack but carries no Slice 1 product logic.

## Monorepo Convention

The current validated layout keeps the API in `apps/api/` and the web application
in `frontend/`. A possible migration from `frontend/` to `apps/web/` is deferred
to a separately approved sprint; Sprint 001.1 does not restructure working code.

## Notes

Slice 3B implements the Decision Journal backend workflow and API. It does not
implement the Decision frontend, trading, broker integrations, authentication,
Guardian logic, recommendations, or autonomous agents. Sprint 002 is not
complete; Slice 3B is in Review and Slice 3C is not authorized or started.

# NeuroScanAI

Brain tumor MRI analysis with classification, segmentation, local-LLM reporting and report verification.
Final year project, BSCS, University of Central Punjab (group S26CS005).

See `CLAUDE.md` for the project brief, and `docs/SECURITY.md` and `docs/DESIGN.md` for the rules.
Choices and their reasons are logged in `docs/decisions.md`.

## Folders

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI API, database models, background workers, tests |
| `frontend/` | Next.js web app |
| `ml/` | Model wrappers (mock first, real models later) |
| `docs/` | Rules, decisions, security report |
| `.github/` | CI checks and Dependabot |

## What you need installed

| Software | Check with |
|---|---|
| Git | `git --version` |
| Docker Desktop (WSL 2 backend on Windows) | `docker --version` |
| Node.js 22 LTS | `node --version` |
| Python 3.11 | `py -3.11 --version` (Windows) or `python3.11 --version` |
| uv | `uv --version` |

## First-time setup

```
# 1. Settings: copy the template, then change every "change-me" value in .env
copy .env.example .env            # macOS/Linux: cp .env.example .env
#    SESSION_SECRET must be random; generate one with:
#    python -c "import secrets; print(secrets.token_urlsafe(48))"

# 2. Start Postgres, Redis and Mailpit
docker compose up -d
docker compose ps                 # all three should say "healthy"

# 3. Backend
cd backend
uv sync
uv run alembic upgrade head       # create or update the database tables
uv run uvicorn app.main:create_app --factory --reload --no-proxy-headers
# open http://localhost:8000/health  ->  {"status":"ok"}
# API docs (development only): http://localhost:8000/docs

# 4. Frontend (second terminal)
cd frontend
npm ci
npx next telemetry disable
npm run dev
# open http://localhost:3000

# 5. Pre-commit checks (once, from the repo root)
backend\.venv\Scripts\pre-commit install     # macOS/Linux: backend/.venv/bin/pre-commit install
```

Test emails arrive in Mailpit: http://localhost:8025

## Running the checks

Backend tests need the Docker services running. They use a separate database
(`neuroscan_test`, created automatically and rebuilt on every run); your development data is never touched.
In Redis, each test writes only under its own random key prefix and deletes exactly those keys afterwards.
The full backend run takes about a minute, mostly real Argon2 password hashing.

```
cd backend
uv run pytest
uv run ruff check .
uv run mypy app tests

cd frontend
npm test
npm run lint
npm run typecheck
```

The same checks run in GitHub Actions on every push, plus Semgrep and Gitleaks.

## Stopping the services

```
docker compose down          # stop, keep the data
docker compose down -v       # stop and delete the database data
```

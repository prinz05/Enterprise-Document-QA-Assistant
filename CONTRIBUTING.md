# Contributing

Thanks for helping out. Small, focused pull requests are easiest to review.
Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Set up

```bash
# Backend (Python 3.12)
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

# Frontend (Node 22)
cd frontend && npm ci
```

The default `LLM_PROVIDER=fake` runs everything offline, so no AWS account is needed to develop or test.

## Before you open a pull request

```bash
cd backend  && ruff check . && ruff format --check . && mypy && pytest -q --cov=app
cd frontend && npm run lint && npm run format:check && npm test && npm run build
```

To fix formatting rather than only check it: `ruff format .` in `backend`, `npm run format` in `frontend`.

CI runs the same checks, plus browser end-to-end tests, a Postgres migration test, `pip-audit`, CodeQL and a
container scan. Coverage must stay at or above the threshold in `backend/pyproject.toml`.

`pre-commit install` (optional) runs the quick checks on each commit.

## Guidelines

- Add or update tests for behaviour changes; add a line under "Unreleased" in `CHANGELOG.md`.
- Database changes need an Alembic migration in `backend/migrations/versions/`.
- New settings are documented in `docs/configuration.md` and `.env.example`.
- Security problems: do not open a public issue, follow `SECURITY.md`.

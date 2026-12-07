---
name: check
description: Run this repo's CI checks locally (backend ruff/mypy/pytest/offline eval, frontend lint/format/test/build, optional e2e and audits) and report a pass/fail table.
disable-model-invocation: true
argument-hint: "[backend|frontend|e2e|audit|all]  (default: backend + frontend)"
---

# /check — run CI locally

Scope from `$ARGUMENTS`: `backend`, `frontend`, `e2e`, `audit`, `all`, or empty (= backend + frontend).
`all` = backend + frontend + e2e + audit.

## Rules

- **Never touch Bedrock.** The backend defaults to `LLM_PROVIDER=bedrock` and reads `.env`, so every
  backend command below sets `LLM_PROVIDER=fake` explicitly. Never run anything without it.
- Report only; do not change files. If formatting fails, offer `ruff format .` / `npm run format` —
  run them only if the user says yes. For real failures, show the error and stop; don't start fixing.
- Run every step in scope even when an earlier one fails, so the user sees the whole picture.
- Use the project venv: `backend/.venv/Scripts/` on Windows, `backend/.venv/bin/` elsewhere.
  If it or `frontend/node_modules` is missing, say so and point to `CONTRIBUTING.md` set-up.

## Steps (same order as `.github/workflows/ci.yml`)

Backend, in `backend/` (set `PY` to the venv's python):

1. `$PY -m ruff check .`
2. `$PY -m ruff format --check .`
3. `$PY -m mypy`
4. `LLM_PROVIDER=fake $PY -m pytest -q --cov=app --cov-report=term-missing`
   (coverage floor comes from `pyproject.toml`; the Postgres migration test skips without
   `TEST_POSTGRES_URL` — mention that it was skipped)
5. `LLM_PROVIDER=fake $PY -m eval.run_eval --label ci` (offline smoke test)

Frontend, in `frontend/`:

6. `npm run lint`
7. `npm run format:check`
8. `npm test`
9. `npm run build`

e2e (only for `e2e`/`all`), in `frontend/`, with `backend/.venv/Scripts` (or `bin`) prepended to `PATH`:

10. `npm run e2e`

Audits (only for `audit`/`all`; need network):

11. in `backend/`: `$PY -m pip_audit -r constraints.txt --no-deps --disable-pip`
12. in `frontend/`: `npm audit --audit-level=high --omit=dev`

## Report

A table: step, result (pass / FAIL / skipped), one-line detail (e.g. coverage %, failing test names,
count of lint errors). Then, for each failure, the relevant part of the output. End with one line:
"Ready to push" or "N checks failing". Note anything CI runs that this didn't (Postgres migration
test, Docker builds, CodeQL, container scan).

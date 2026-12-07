# CLAUDE.md

Retrieval-augmented Q&A over company documents with cited sources.
FastAPI + LangGraph backend (`backend/`), React 18 + Vite frontend (`frontend/`), Qdrant for vectors,
PostgreSQL (SQLite locally) for everything else, AWS Bedrock as the model provider.
Architecture: `docs/architecture.md`. Settings: `docs/configuration.md`.

## Layout

- `backend/app/api/` — HTTP routes (`routes.py`) and admin endpoints (`admin.py`)
- `backend/app/rag/` — LangGraph agent (`graph.py`), loaders, chunking, vector store, rerank, prompts
- `backend/app/` — auth, passwords, link tokens, rate limits, mailer, DB models, settings
- `backend/migrations/versions/` — Alembic migrations
- `backend/eval/` — offline/Bedrock evaluation (`run_eval.py`) and feedback export
- `frontend/src/` — React app; `frontend/e2e/` — Playwright tests

## Commands

Shortcuts: `/check [backend|frontend|e2e|audit|all]` runs the CI checks locally; `/release x.y.z` prepares a
release branch and `/release tag x.y.z` tags it after merge (see `.claude/skills/`).

Backend (run in `backend/`, Python 3.12, venv at `backend/.venv`; on Windows use `.venv/Scripts/`):

```bash
ruff check . && ruff format --check . && mypy && pytest -q --cov=app   # coverage floor is in pyproject.toml
ruff format .                                                         # fix formatting
python -m eval.run_eval --label ci                                    # with LLM_PROVIDER=fake: offline smoke test
```

Frontend (run in `frontend/`, Node 22):

```bash
npm run lint && npm run format:check && npm test && npm run build
npm run format          # Prettier, width 120
npm run e2e             # needs backend/.venv/Scripts (or bin) on PATH first
```

Run fully offline (no AWS, no Docker):
`LLM_PROVIDER=fake QDRANT_URL=:memory: EMBEDDING_DIM=64 DATABASE_URL=sqlite+aiosqlite:///./dev.db`

## Rules

- **Privacy:** admins never see users' chats or document text. Admin views show counts/totals only
  (e.g. thumbs up/down totals). Any new admin endpoint or export must keep to this.
- **Bedrock costs money.** Never run the eval or anything else with `LLM_PROVIDER=bedrock` without asking.
  Smoke test when approved: `python -m eval.run_eval --label smoke --limit 5`. `eval.yml` stays manual-only.
- **`frontend/src/vendor/react-bits/`** is MIT + Commons Clause: keep those files byte-for-byte unchanged
  (Prettier ignores `src/vendor/`). Wrap or restyle them from outside.
- The release version lives only in `backend/app/__init__.py` (`__version__`).
- Behaviour changes need tests and a line under "Unreleased" in `CHANGELOG.md`.
- Database changes need an Alembic migration; new settings go in `docs/configuration.md` and `.env.example`.
- Never read or edit `.env` (real secrets); use `.env.example`.

## Gotchas

- Aurora/ShinyText effects are hidden when the OS reduces motion (Windows "Animation effects" off) — not a bug.
- CI runs ruff, mypy, pytest against Postgres, pip-audit, the offline eval, ESLint, Prettier, Vitest,
  `npm audit`, the build and Playwright; match it locally before pushing.

## Working style

From [andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills) (MIT), derived from Andrej Karpathy's observations on LLM coding pitfalls.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

### 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

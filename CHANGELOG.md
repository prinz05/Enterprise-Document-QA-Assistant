# Changelog

## Unreleased

- Dependabot checks once a month instead of weekly, and puts major-version updates in one separate grouped pull request, so fewer emails and pull requests arrive.
- Rating answers is rate limited per user (`FEEDBACK_RATE_LIMIT_PER_MINUTE`, default 60).
- Code formatting is checked in CI (Ruff for the backend, Prettier for the frontend).

## 0.5.0 - 2026-12-07

- Thumbs up / down on answers. Pressing the chosen one again takes the rating back. Admins see the totals;
  `python -m eval.export_feedback` turns rated answers into draft eval questions for review.
- The real-model evaluation workflow runs only when started by hand, since every run costs money.
- The release version is written in one place, `backend/app/__init__.py`; `pyproject.toml` and the API read it from there.

## 0.4.0 - 2026-12-07

- A sun and moon button switches between light and dark mode; until you use it, the system setting applies.
- A soft animated background on the sign-in screen and a shine on the progress text, both off when reduced motion is requested. They use two components from React Bits, which keep their own license (MIT + Commons Clause).

## 0.3.0 - 2026-12-07

- Copy an answer with one click, and retry a question that failed or was stopped.
- Dark mode that follows the system setting, visible keyboard focus, and no animation when reduced motion is requested.
- Answers show Markdown tables, and each `[n]` marker opens the source it refers to.
- The chat no longer scrolls to the bottom while you are reading further up.
- Suggested questions are now a setting (`SUGGESTED_QUESTIONS`) and none are shown by default; they were fixed to the sample documents.
- The API reports the release version instead of a hard-coded 1.0.0.

## 0.2.0 - 2026-12-07

- Quality and security tooling: ESLint for the frontend, a backend coverage floor (84%), `pip-audit` and `npm audit`, CodeQL, and Trivy image scans in CI.
- The frontend container now runs nginx as an unprivileged user and listens on port 8080 inside the container (still published on 3000).
- Both images apply the operating system's security updates at build time.
- Contributor files: `CONTRIBUTING.md`, issue and pull request templates, `CODEOWNERS`, and an optional pre-commit config.
- Easy-to-guess passwords are refused when a password is set (common passwords, keyboard runs, your own email); checked offline, sign-in is never blocked.
- Admins can email invitations from the admin panel; the link is always shown too, so a mail failure never loses an invitation.
- Browser end-to-end tests (Playwright) with an `e2e` CI job; refreshed screenshots, including the admin panel.
- Dependabot groups minor and patch updates and ignores risky major versions.
- Documentation: corrected the note that sign-in tokens live in `localStorage` (they are in an HttpOnly cookie).

## 0.1.0

First tagged release.

**Assistant**
- Retrieval-augmented answers with cited sources: LangGraph agent, AWS Bedrock models, Qdrant hybrid (vector plus keyword) search, optional reranking, streaming answers.
- PDF, Word, Markdown and text uploads (OCR for scanned PDFs is optional), indexed in the background.
- 36-question evaluation set with retrieval, answer-quality, latency and cost metrics, and a nightly real-model run.

**Accounts and administration**
- Accounts with private or shared documents, admin panel (users, documents, invitations, audit log), change and reset password, optional email verification, sign out on all devices.
- Invitation-only sign-up, email-domain allowlist, per-user rate limits, a daily token budget and an indexing budget.

**Security and operations**
- HttpOnly cookie sign-in with cross-site request protection; scrypt hashing off the event loop; uploads checked by content with zip-bomb limits.
- Production mode refuses to start with insecure defaults; Alembic migrations; Docker Compose with health checks; CI with tests, type checks and Postgres migration tests.
- Deployment guide and a load-test script.

**Known gaps**
- The real-Bedrock evaluation results are not published yet.
- Rate limits are per process; use your proxy for limits across replicas.

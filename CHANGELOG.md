# Changelog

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

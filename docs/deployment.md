# Deployment and operations

How to run the assistant for real users: HTTPS, secrets, backups, upgrades and what to watch. For every
setting see [Configuration](configuration.md).

## What you are running

| Container | Role | Data |
|---|---|---|
| `frontend` | nginx: serves the web app and proxies `/api/` to the backend | none |
| `backend` | FastAPI app (one process) | none; uploads wait in a temp folder until indexed, then are deleted |
| `postgres` | users, conversations, document records, audit log, emailed-link tokens | volume `pgdata` |
| `qdrant` | document passages and their vectors | volume `qdrant` |

Postgres and Qdrant are published on `127.0.0.1` only. The only public entry point should be the frontend.

## Before you go live

1. **Set the secrets and switch to production mode** in `.env`:

   ```bash
   ENVIRONMENT=production
   JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(48))">
   POSTGRES_PASSWORD=<letters and digits only; set BEFORE the first start>
   LLM_PROVIDER=bedrock
   APP_BASE_URL=https://docs.yourcompany.com
   MAIL_PROVIDER=smtp
   SMTP_HOST=...   # plus SMTP_USER, SMTP_PASSWORD, SMTP_FROM
   ```

   In production mode the server refuses to start, and lists why, if any of these are unsafe.
2. **Decide who may sign up**: `ALLOW_REGISTRATION=false` (invitation-only, admins create invite links),
   `ALLOWED_EMAIL_DOMAINS=["yourcompany.com"]`, and/or `REQUIRE_EMAIL_VERIFICATION=true`.
3. **Cap the model bill**: set `DAILY_TOKEN_BUDGET_PER_USER` (and `DAILY_INDEXED_CHUNKS_PER_USER` if uploads are open
   to many people). The default `0` means unlimited.
4. **Create the first admin** with `ADMIN_EMAIL` / `ADMIN_PASSWORD`, start once, then remove `ADMIN_PASSWORD`.
5. **Give the AWS identity only what it needs**: `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream`
   (plus `bedrock:Rerank` if you use the Bedrock reranker). Prefer an IAM role to long-lived keys.
6. **Check the model id** for your region. Ids carry a routing prefix that depends on where you run, for example
   `us.anthropic.claude-opus-5-5` or `global.anthropic.claude-opus-5-5`. Copy it from the Bedrock console.

## HTTPS

The app must be served over HTTPS: the sign-in cookie is marked `Secure` whenever `APP_BASE_URL` starts with
`https://`, and browsers will not send it over plain HTTP.

The simplest setup is a TLS-terminating proxy in front of the `frontend` container (port 3000), for example Caddy:

```caddyfile
docs.yourcompany.com {
    reverse_proxy 127.0.0.1:3000
}
```

**Important: client addresses.** The frontend's nginx sets `X-Forwarded-For` to the address it sees, so behind another
proxy every visitor looks like the proxy, and the per-IP sign-in rate limit is shared by everyone. Tell nginx to trust
your proxy by adding this to the `server` block in `frontend/nginx.conf` (use your proxy's address or network):

```nginx
set_real_ip_from 172.16.0.0/12;   # the proxy's address as nginx sees it
real_ip_header   X-Forwarded-For;
```

Then rebuild the frontend image. Without this, sign-in limits still work but are not per person.

## Backups

State lives in two volumes. Back up both, and test a restore.

```bash
# Postgres (users, conversations, document records, audit log)
docker compose exec -T postgres pg_dump -U rag rag | gzip > backup-$(date +%F).sql.gz

# Qdrant (document vectors): create a snapshot, then copy it out of the volume
curl -X POST http://127.0.0.1:6333/collections/enterprise_docs/snapshots
```

Restore Postgres with `gunzip -c backup.sql.gz | docker compose exec -T postgres psql -U rag rag` into an empty
database. If you lose only Qdrant, the documents' vectors are gone but the records remain; re-upload the documents, or
restore the snapshot. Do not copy the Postgres volume while the database is running.

Uploaded files are not kept after indexing, so your original documents are the source of truth for a rebuild.

## Upgrading

```bash
git pull
docker compose up -d --build
```

Dependabot opens grouped monthly pull requests: one for minor and patch updates, one for other major versions. It ignores major versions of
React, Vite, Python and Node: upgrade those by hand on a branch, run the full tests and the browser tests, and only then
change the version in `.github/dependabot.yml` or the Dockerfile.

The Docker build installs exactly the versions in `backend/constraints.txt`, which Dependabot does not touch because the
pins only work together. To refresh them: in a clean virtualenv run `pip install -r requirements.txt` and save
`pip freeze` as the new `constraints.txt` (keep its first comment line); then add `pip install -r requirements-dev.txt`,
run the tests, and rebuild the Docker image before merging.

Database migrations apply on startup (`RUN_MIGRATIONS=true`), under a database lock so replicas starting together run
them once. Take a Postgres backup first. Migrations only move forward; to roll back, restore the backup.

## Secrets and rotation

- **`JWT_SECRET`**: changing it signs everyone out (their tokens stop verifying). Do this if it leaks.
- **A user's sessions**: *Sign out on all devices* in the app, or an admin password reset, ends them immediately.
- **AWS keys, SMTP password, `POSTGRES_PASSWORD`**: change at the source, update `.env`, restart. For
  `POSTGRES_PASSWORD` on an existing database also run `ALTER USER rag PASSWORD '...'` first.
- Never commit `.env`. It is in `.gitignore`.

## Scaling

One backend process handles the numbers below on a laptop. If you run several backend replicas, remember that the
rate limiters and the "questions at once" counter live in each process, so limits apply per replica; also limit at
your proxy. Qdrant and Postgres can be moved to managed services by changing `QDRANT_URL` / `DATABASE_URL`.

### Load test results

`backend/loadtest/run_load.py` measures a running server. Run against a local Docker stack (Postgres, Qdrant) with the
offline model and rate limits off, 20 concurrent users for 20 seconds each phase:

| Test | Result |
|---|---|
| Chat, users asking back to back | about 24 answers/s; median 0.76 s, 95th percentile 1.2 s, worst 1.6 s, 0 failures |
| Sign-in storm | about 40 sign-ins/s; median 0.48 s |
| `/api/health` during the storm | median 3 ms, worst 48 ms (sign-ins no longer block other requests) |

These use the offline model, so they measure the application, Postgres and Qdrant, not Bedrock. With the real model,
each answer takes seconds, dominated by the model; the per-user limits (`CHAT_RATE_LIMIT_PER_MINUTE`,
`MAX_CONCURRENT_CHATS_PER_USER`) decide how many run at once. Before this was measured, password hashing ran on the
event loop: the same storm managed 14 sign-ins/s and froze `/api/health` for hundreds of milliseconds.

Run it yourself:

```bash
cd backend
LLM_PROVIDER=fake AUTH_RATE_LIMIT_PER_MINUTE=0 CHAT_RATE_LIMIT_PER_MINUTE=0 \
  uvicorn app.main:app --port 8010          # a throwaway database, never one with real users
python -m loadtest.run_load --url http://127.0.0.1:8010 --users 20 --seconds 20
```

On Windows use `127.0.0.1` rather than `localhost` in URLs: `localhost` can add about 2 seconds to every connection
while it tries IPv6 first.

## Monitoring

- **Health**: `GET /api/health/ready` checks the database and Qdrant (Docker uses it for the container healthcheck).
- **Logs**: `docker compose logs backend`. Set `LOG_FORMAT=json` for one structured line per event; every request has an
  id (also returned as `X-Request-ID`) that appears in its log lines.
- **Audit log**: admin actions are in the Admin panel (`GET /api/admin/audit`).
- **Quality and cost**: set the Langfuse keys for traces, and run the real-model eval (see
  [Evaluation](evaluation.md)) to catch quality regressions.

[Back to README](../README.md)

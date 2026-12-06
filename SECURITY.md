# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Use GitHub's private reporting instead:
**Security → Report a vulnerability** on this repository. Include what you found, how to reproduce it, and the
version or commit. You will get an acknowledgement, and a fix or a clear answer, as soon as the maintainer can.

## What is in scope

The application in this repository: sign-in and sessions, access control between users, the admin features, uploads
and document parsing, and the Docker setup. Problems in third-party services (AWS Bedrock, Qdrant, Postgres) or in
how you deploy and configure them belong with those projects, though a safer default here is welcome.

## Built-in protections

Passwords are hashed with scrypt; sign-in uses an HttpOnly cookie; sessions can be ended everywhere; sign-up,
password-reset and sign-in are rate limited and do not reveal which emails have accounts; uploads are checked by
content; per-user limits and a daily token budget cap model spend; the server refuses to start in production with
insecure defaults. See [Architecture](docs/architecture.md) and [Deployment](docs/deployment.md).

Prompt injection through uploaded documents cannot be fully prevented. Retrieved text is treated as untrusted
evidence, but limit uploads to people you trust.

"""A small load test for a running server.

    python -m loadtest.run_load --url http://localhost:8010 --users 20 --seconds 30

It creates throwaway accounts (``load-<n>-<run>@example.com``), then measures two things:

* **chat**: every user asks questions back to back, and we report throughput and latency percentiles;
* **sign-in storm**: users sign in repeatedly while a separate probe calls ``/api/health``. If password hashing
  blocked the server, the probe would stall; its latency shows whether other requests stay responsive.

Run it against a server started with relaxed rate limits and the offline model, otherwise the limits (and the
real model's speed) are what you measure::

    LLM_PROVIDER=fake AUTH_RATE_LIMIT_PER_MINUTE=0 CHAT_RATE_LIMIT_PER_MINUTE=0 uvicorn app.main:app --port 8010

Do not point it at a server with real users: it creates accounts and conversations.
"""

import argparse
import asyncio
import statistics
import time
import uuid
from collections import Counter

import httpx

QUESTIONS = [
    "How many PTO days can I carry over?",
    "What is the minimum password length?",
    "Can I fly business class?",
    "Who approves purchases over 5000 dollars?",
]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))]


def summary(label: str, latencies: list[float], statuses: Counter, seconds: float) -> None:
    total = sum(statuses.values())
    ok = statuses.get(200, 0)
    print(f"\n{label}")
    print(f"  requests: {total}  ok: {ok}  failed: {total - ok}  ({total / seconds:.1f}/s)")
    if latencies:
        print(
            f"  latency ms: p50 {percentile(latencies, 0.5) * 1000:.0f}  p95 {percentile(latencies, 0.95) * 1000:.0f}  "
            f"max {max(latencies) * 1000:.0f}  mean {statistics.mean(latencies) * 1000:.0f}"
        )
    if set(statuses) - {200}:
        print(f"  statuses: {dict(statuses)}")


async def make_user(base: str, run: str, n: int) -> tuple[str, str, dict]:
    email, password = f"load-{n}-{run}@example.com", "load-test-password"
    async with httpx.AsyncClient(base_url=base, timeout=60) as c:
        r = await c.post("/api/auth/register", json={"email": email, "password": password})
        r.raise_for_status()
        return email, password, {"Authorization": f"Bearer {r.json()['access_token']}"}


async def chat_phase(base: str, users: list[tuple[str, str, dict]], seconds: float) -> None:
    latencies: list[float] = []
    statuses: Counter = Counter()
    # Build every HTTP client first: creating one is CPU-heavy, and doing it inside the timed section
    # would measure the load generator instead of the server.
    clients = [httpx.AsyncClient(base_url=base, timeout=120, headers=h) for _, _, h in users]
    deadline = time.perf_counter() + seconds

    async def worker(c: httpx.AsyncClient, offset: int) -> None:
        i = offset
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            try:
                r = await c.post("/api/chat", json={"question": QUESTIONS[i % len(QUESTIONS)]})
                statuses[r.status_code] += 1
            except httpx.HTTPError:
                statuses[0] += 1
            latencies.append(time.perf_counter() - started)
            i += 1

    started = time.perf_counter()
    await asyncio.gather(*(worker(c, i) for i, c in enumerate(clients)))
    await asyncio.gather(*(c.aclose() for c in clients))
    elapsed = time.perf_counter() - started
    summary(f"Chat: {len(users)} users asking back to back for {seconds:.0f}s", latencies, statuses, elapsed)


async def signin_storm(base: str, users: list[tuple[str, str, dict]], seconds: float) -> None:
    login_latencies: list[float] = []
    probe_latencies: list[float] = []
    login_status: Counter = Counter()
    probe_status: Counter = Counter()
    clients = [httpx.AsyncClient(base_url=base, timeout=120) for _ in users]
    probe_client = httpx.AsyncClient(base_url=base, timeout=120)
    deadline = time.perf_counter() + seconds

    async def signer(c: httpx.AsyncClient, email: str, password: str) -> None:
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            r = await c.post("/api/auth/login", json={"email": email, "password": password})
            login_status[r.status_code] += 1
            login_latencies.append(time.perf_counter() - started)

    async def probe() -> None:
        c = probe_client
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            r = await c.get("/api/health")
            probe_status[r.status_code] += 1
            probe_latencies.append(time.perf_counter() - started)
            await asyncio.sleep(0.05)

    started = time.perf_counter()
    await asyncio.gather(probe(), *(signer(c, e, p) for c, (e, p, _) in zip(clients, users, strict=True)))
    await asyncio.gather(probe_client.aclose(), *(c.aclose() for c in clients))
    elapsed = time.perf_counter() - started
    title = f"Sign-in storm: {len(users)} users signing in repeatedly for {seconds:.0f}s"
    summary(title, login_latencies, login_status, elapsed)
    note = "  ...meanwhile /api/health (stays fast if hashing does not block the server)"
    summary(note, probe_latencies, probe_status, elapsed)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8010")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()

    run = uuid.uuid4().hex[:6]
    print(f"Creating {args.users} users against {args.url} ...")
    users = [await make_user(args.url, run, n) for n in range(args.users)]
    await chat_phase(args.url, users, args.seconds)
    await signin_storm(args.url, users, args.seconds)
    print(f"\nDone. Test accounts are named load-*-{run}@example.com; delete them when finished.")


if __name__ == "__main__":
    asyncio.run(main())

"""Measure Linkroom's throughput and latency on this machine.

By default the script starts its own server in a separate process (one uvicorn worker, access log
off) on a temporary database, and seeds one link with 100,000 visits to show stats at scale. It
then sends requests over loopback with a minimal keep-alive HTTP/1.1 client from the standard
library and prints a Markdown table of throughput and latency percentiles.

Successful creations come from many loopback addresses (127.1.x.y), five each, so every request
passes through the real rate limiter rather than a test switch.
"""

import argparse
import asyncio
from collections import Counter
import json
import os
import platform
import secrets
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DESTINATION = "https://example.com/winter-sale?utm_source=benchmark"
SEEDED_VISITS = 100_000


class Connection:
    """One keep-alive HTTP/1.1 connection that sends a request and reads the whole response."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def open(cls, host, port, source=None):
        local = (source, 0) if source else None
        return cls(*await asyncio.open_connection(host, port, local_addr=local))

    async def send(self, raw: bytes, head: bool = False) -> int:
        self.writer.write(raw)
        status_line = await self.reader.readline()
        if not status_line:
            raise ConnectionError("The server closed the connection.")
        length = 0
        while (line := await self.reader.readline()) not in (b"\r\n", b""):
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                length = int(value)
        if length and not head:
            await self.reader.readexactly(length)
        return int(status_line.split()[1])

    def close(self):
        self.writer.close()


def request(method: str, host: str, path: str, body=None, headers=()) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", *headers]
    data = b""
    if body is not None:
        data = json.dumps(body).encode()
        lines += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + data


async def measure(base, plans, concurrency, head=False):
    """Play each plan, a source address and its requests, on its own connection."""
    latencies, statuses = [], {}
    gate = asyncio.Semaphore(concurrency)

    async def play(source, raws):
        async with gate:
            connection = await Connection.open(base.hostname, base.port or 80, source)
            try:
                for raw in raws:
                    start = time.perf_counter()
                    status = await connection.send(raw, head)
                    latencies.append(time.perf_counter() - start)
                    statuses[status] = statuses.get(status, 0) + 1
            finally:
                connection.close()

    start = time.perf_counter()
    await asyncio.gather(*(play(source, raws) for source, raws in plans))
    return time.perf_counter() - start, latencies, statuses


def spread(raw: bytes, total: int, concurrency: int):
    """Split `total` copies of one request across `concurrency` connections."""
    share, extra = divmod(total, concurrency)
    return [(None, [raw] * (share + (i < extra))) for i in range(concurrency)]


def summary(name, wall, latencies, statuses, expected):
    p = statistics.quantiles(latencies, n=100, method="inclusive")
    unexpected = {code: count for code, count in statuses.items() if code != expected}
    return {"name": name, "count": len(latencies), "rate": len(latencies) / wall,
            "p50": p[49], "p95": p[94], "p99": p[98], "statuses": statuses,
            "unexpected": unexpected}


def table(runs):
    """One Markdown row per scenario: the median of each figure across runs."""
    rows = ["| Request | Count | Throughput | p50 | p95 | p99 | Responses |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for results in zip(*runs):
        median = {key: statistics.median(r[key] for r in results)
                  for key in ("rate", "p50", "p95", "p99")}
        statuses = sum((Counter(r["statuses"]) for r in results), Counter())
        codes = ", ".join(f"{count:,} × {code}" for code, count in sorted(statuses.items()))
        ms = {key: f"{median[key] * 1000:,.1f} ms" for key in ("p50", "p95", "p99")}
        rows.append(f"| {results[0]['name']} | {results[0]['count']:,} | "
                    f"{median['rate']:,.0f} req/s | {ms['p50']} | {ms['p95']} | {ms['p99']} "
                    f"| {codes} |")
    return "\n".join(rows)


async def benchmark(base_url: str, total: int, concurrency: int, own_server: bool):
    base = urlsplit(base_url)
    host = base.netloc

    async def call(method, path, body=None):
        connection = await Connection.open(base.hostname, base.port or 80)
        try:
            return await connection.send(request(method, host, path, body), method == "HEAD")
        finally:
            connection.close()

    rows = []
    # Stats need the team key when the server has one, as in scripts/demo.py.
    key = os.environ.get("TEAM_API_KEY")
    auth = (f"X-Team-Key: {key}",) if key else ()

    async def scenario(name, raw, expected, head=False, count=total, warmup=200):
        await measure(base, spread(raw, warmup, concurrency), concurrency, head)
        result = await measure(base, spread(raw, count, concurrency), concurrency, head)
        rows.append(summary(name, *result, expected))
        print(f"  done: {name}", file=sys.stderr, flush=True)

    code = "bench-" + secrets.token_hex(3)
    if await call("POST", "/api/links", {"url": DESTINATION, "custom_code": code}) != 201:
        raise RuntimeError("Could not create the benchmark link. Is the creation quota free?")
    await scenario("`GET /health/live`, no database", request("GET", host, "/health/live"), 200)
    await scenario("`GET /r/{code}`, redirect and record the visit",
                   request("GET", host, f"/r/{code}"), 302)
    await scenario("`HEAD /r/{code}`, check without recording",
                   request("HEAD", host, f"/r/{code}"), 302, head=True)
    await scenario(f"Stats for a link with {total + 200:,} visits",
                   request("GET", host, f"/api/links/{code}/stats", headers=auth), 200)
    if own_server:
        await scenario(f"Stats for a link with {SEEDED_VISITS:,} visits",
                       request("GET", host, "/api/links/seeded/stats", headers=auth), 200,
                       count=max(total // 4, 100))

    for _ in range(5):  # Use up this address's five creations; the limiter then answers 429.
        if await call("POST", "/api/links", {"url": DESTINATION}) == 429:
            break
    await scenario("`POST /api/links` over the limit, rejected",
                   request("POST", host, "/api/links", {"url": DESTINATION}), 429)

    # Visits while a bot keeps hitting the limit: half the connections each.
    half = max(concurrency // 2, 1)
    flood = spread(request("POST", host, "/api/links", {"url": DESTINATION}), total, half)
    visits = spread(request("GET", host, f"/r/{code}"), total, half)
    (_, _, rejected), visited = await asyncio.gather(
        measure(base, flood, half), measure(base, visits, half))
    rows.append(summary(f"`GET /r/{{code}}` while {rejected.get(429, 0):,} creations are "
                        "rejected at the same time", *visited, 302))
    rows[-1]["unexpected"].update(  # The flood itself must have been refused, too.
        {f"{code} from the flood": count for code, count in rejected.items() if code != 429})
    print("  done: visits during a flood", file=sys.stderr, flush=True)

    if own_server:
        addresses = max(total // 10, 20)
        plans = [(f"127.1.{i // 250}.{i % 250 + 1}",
                  [request("POST", host, "/api/links", {"url": DESTINATION})] * 5)
                 for i in range(addresses)]
        result = await measure(base, plans, concurrency)
        rows.append(summary(f"`POST /api/links`, created from {addresses} addresses", *result,
                            201))
        print("  done: creations", file=sys.stderr, flush=True)
    return rows


def seed(database: Path) -> None:
    """Add a link with 100,000 visits spread over the last 29 days."""
    now = time.time_ns() // 1_000
    with closing(sqlite3.connect(database)) as db, db:
        created = now - 30 * 86_400 * 1_000_000
        db.execute("INSERT INTO links VALUES ('seeded', ?, ?)", (DESTINATION, created))
        db.executemany("INSERT INTO visits (link_code, visited_us) VALUES ('seeded', ?)",
                       ((now - i * 25_000_000,) for i in range(SEEDED_VISITS)))


@contextmanager
def server():
    sys.path.insert(0, str(ROOT))
    from linkroom.database import initialize

    with tempfile.TemporaryDirectory(prefix="linkroom-bench-", ignore_cleanup_errors=True) as tmp:
        database = Path(tmp) / "bench.sqlite3"
        initialize(database)
        seed(database)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "DATABASE_PATH": str(database), "PUBLIC_BASE_URL": base}
        command = [sys.executable, "-m", "uvicorn", "linkroom.main:app", "--host", "127.0.0.1",
                   "--port", str(port), "--no-proxy-headers", "--no-access-log",
                   "--log-level", "warning"]
        process = subprocess.Popen(command, cwd=ROOT, env=env)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("The server exited during startup.")
                try:
                    urllib.request.urlopen(f"{base}/health/ready", timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("The server did not become ready.")
            yield base
        finally:
            process.terminate()
            process.wait(timeout=10)


def http_origin(value: str) -> str:
    """Check --base-url. The client speaks plain HTTP only, and it may send the team key."""
    parts = urlsplit(value)
    try:
        _ = parts.port  # Raises on a malformed port.
    except ValueError:
        parts = None
    if parts is not None and parts.scheme == "https":
        raise argparse.ArgumentTypeError(
            "HTTPS isn't supported. The client would send requests, and any team key, "
            "unencrypted, so it refuses. Use a plain http:// origin."
        )
    if (
        parts is None
        or parts.scheme != "http"
        or not parts.hostname
        or parts.username is not None
        or parts.path.strip("/")
        or parts.query
        or parts.fragment
    ):
        raise argparse.ArgumentTypeError(
            "use a plain http:// origin with no path or credentials, such as "
            "http://127.0.0.1:8000"
        )
    return f"http://{parts.netloc}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--requests", type=int, default=2000,
                        help="requests per scenario (default 2000)")
    parser.add_argument("--concurrency", type=int, default=16,
                        help="connections sending requests at once (default 16)")
    parser.add_argument("--runs", type=int, default=1,
                        help="repeat everything on a fresh server and report medians (default 1)")
    parser.add_argument("--base-url", type=http_origin,
                        help="measure a running app at this plain http:// origin instead, for "
                        "example http://127.0.0.1:8000; skips the seeded and many-address cases")
    args = parser.parse_args()
    if args.requests < 100 or args.concurrency < 1 or args.runs < 1:
        parser.error("Use at least 100 requests, 1 connection and 1 run.")

    runs = []
    for number in range(1, args.runs + 1):
        print(f"Run {number} of {args.runs}", file=sys.stderr, flush=True)
        with server() if not args.base_url else nullcontext(args.base_url) as base:
            runs.append(asyncio.run(
                benchmark(base, args.requests, args.concurrency, not args.base_url)))
    medians = f"median of {args.runs} runs · " if args.runs > 1 else ""
    print(f"\n{platform.system()} {platform.release()} · {os.cpu_count()} logical CPUs · "
          f"Python {platform.python_version()} · SQLite {sqlite3.sqlite_version} · "
          f"{medians}{args.concurrency} connections\n")
    print(table(runs))
    issues = []
    for results in zip(*runs):
        wrong = sum((Counter(r["unexpected"]) for r in results), Counter())
        if wrong:
            issues.append(f"  {results[0]['name']}: {dict(wrong)}")
    if issues:
        sys.exit("\nSome responses had an unexpected status, so these rows don't measure what "
                 "they say:\n" + "\n".join(issues) + "\nA 401 means the server needs "
                 "TEAM_API_KEY; a 503 means a request waited too long for the database.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as error:
        sys.exit(f"Benchmark failed: {error}")

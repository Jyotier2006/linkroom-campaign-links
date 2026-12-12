# Architecture

This document explains how Linkroom keeps its data correct under concurrent requests. The [README](../README.md) has the overview diagrams.

## Layers

| Module | Responsibility | Knows about HTTP? | Knows about SQL? |
| --- | --- | --- | --- |
| `main.py` | Routes, status codes, response headers, the self-link check | Yes | No |
| `models.py` | Request and response shapes, URL validation, code normalization, site comparison | No | No |
| `service.py` | One method per use case, each wrapped in one transaction | No | Yes |
| `limiter.py` | Quota rules, retry timing, client identity | No | Yes |
| `database.py` | Connection pool, writer turns, schema, `BEGIN`, `COMMIT`, `ROLLBACK` | No | Yes |

Each request borrows a connection from a small pool and returns it afterwards. Opening a SQLite connection takes about 10 ms on Windows, far longer than a transaction, so reusing them is the largest single speed-up (see [benchmarks](../README.md#benchmarks)). Route handlers are plain `def` functions, so FastAPI runs them in a thread pool and blocking SQLite calls never stall the event loop. Time and code generation are passed into `LinkService`, which lets tests move the clock by single microseconds and force code collisions.

## Data model

| Table | Key and index | Purpose |
| --- | --- | --- |
| `links(code, destination, created_us)` | Primary key on `code` | Custom and generated codes share one namespace, and the database settles collisions. |
| `visits(id, link_code, visited_us)` | Foreign key to `links`. Index on `(link_code, visited_us DESC, id DESC)` | One row per counted visit. The index serves the total, the latest ten and the daily ranges. `id` breaks ties between equal timestamps. |
| `creation_events(client_ip, created_us)` | Index on `(client_ip, created_us DESC)` and on `created_us` | One row per successful creation, for the 5-per-minute quota. |
| `creation_attempts(client_ip, created_us)` | Same two indexes | One row per attempt that reached the database, for the 30-per-minute quota. |

Times are integer UTC microseconds. The API formats them as RFC 3339 strings ending in `Z`. Expired quota rows are deleted whenever a new row is written to the same table. No visitor IP is stored. The `client_ip` column holds the quota key: an IPv4 address or an IPv6 `/64` network.

The schema uses `CREATE … IF NOT EXISTS`, so a database created by an older version gains the `creation_attempts` table on the next start.

## Creating a link

1. FastAPI validates the body with Pydantic. Custom codes are lowercased first, so `Winter-Sale` becomes `winter-sale`. Invalid input returns `422` and never touches the database.
2. `main.py` compares the destination's site (host plus port, with international names in punycode, spellings such as `0x7f.0.0.1` resolved, loopback addresses merged, and ports 80 and 443 treated as one) against `PUBLIC_BASE_URL` and the `Host` the request arrived on. On a match, it normalizes the path the way clients and proxies do before routing: it decodes `%72` to `r`, resolves `.` and `..`, and merges `//`. If the result is a short-link path under `/r/`, it returns `422`, because the link would redirect to itself. Other pages on the same host, such as `/docs`, are allowed.
3. `LinkService.create` waits for this process's writer turn, opens `BEGIN IMMEDIATE`, which takes SQLite's writer lock, and only then reads the clock.
4. `limiter.check_allowance` reads at most 5 or 30 recent rows for the client from each quota table. If either quota is full, it raises `CreationLimited` with the longer of the waits, rounded up to whole seconds. The transaction rolls back, so a refused request records nothing.
5. The attempt is recorded. The insert uses `ON CONFLICT(code) DO NOTHING`.
   - **Inserted:** the creation is recorded and everything commits together. The response is `201`.
   - **Custom code taken:** the transaction commits the attempt only, and then `CodeTaken` becomes `409`. Raising after the commit is what makes repeated duplicates count toward the attempt quota.
   - **Generated code taken:** retry with a new random code, up to 12 times. If every try collides, `CodeGenerationBusy` rolls back and returns `503`.
6. If any write fails, for example on a full disk, the whole transaction rolls back. A failed request never uses quota.

### Why `BEGIN IMMEDIATE`

A plain `BEGIN` takes the write lock only at the first write. Two requests could then both read "4 events", both insert, and the client would get 6 links. `BEGIN IMMEDIATE` makes the second request wait until the first commits, so it reads 5 events and receives `429`. The test `test_two_connections_compete_for_one_remaining_slot` checks this with two real connections.

### The window boundary

An event exactly 60 seconds old is outside the window (`created_us > now - 60 s`). The retry time is `oldest_active + 60 s - now`, rounded **up**. A client that waits the advertised number of seconds always succeeds. `test_sliding_window_rounds_up_and_expires_at_exact_boundary` moves the clock to one microsecond before expiry and then to the exact boundary.

### Client identity

`limiter.client_key` turns the TCP peer address into a quota key:

| Peer address | Quota key |
| --- | --- |
| `192.0.2.1` | `192.0.2.1` |
| `::ffff:192.0.2.1` (IPv4-mapped IPv6) | `192.0.2.1` |
| `2001:db8::abcd:1` | `2001:db8::/64` |

Internet providers typically assign one IPv6 `/64` to a household or server. Limiting per `/64` stops one machine from rotating addresses to get a fresh quota.

## Opening a link

`GET /r/{code}` lowercases the code, opens a short write transaction, confirms the link exists, inserts a visit and commits. Only then does it return `302` with `Cache-Control: no-store`. A missing code raises `404` before any insert. The creation quotas don't apply to this route.

`HEAD /r/{code}` uses a read-only transaction and returns the same `302` without inserting a visit. Link checkers use `HEAD` to confirm a URL works, and that isn't a person opening the link.

A visit is counted when the server records it, even if the destination page later fails to load. Link-preview bots that send `GET` are counted like any other client.

## Reading insights

`stats` reads inside one transaction, so the link, total, latest ten and daily totals all come from the same snapshot. Daily totals use integer division of microseconds by the length of a UTC day. The service fills in every one of the seven days, including days with zero visits, so the dashboard never has to estimate.

## Trade-offs

- **SQLite.** It needs no database server and runs anywhere. All writes share one lock, which is fine for an internal tool. Writers in one process take turns on a Python lock, so they don't fall back on SQLite's busy handler, whose growing sleeps once left some requests waiting over a second. A request that waits more than 5 seconds for its turn, or for another process holding the file, gets `503` with `Retry-After: 1`. Every commit is still flushed to disk (`synchronous=FULL`). In a test on the same machine, `synchronous=NORMAL` made redirects up to 1.8 times faster, but the last commits could then be lost on a power cut.
- **Per-IP identity.** People behind one office gateway share a quota. The app ignores forwarded headers by default. Behind a trusted proxy, enable uvicorn's proxy headers only for that proxy's address.
- **Insights access.** Anyone who knows a code can read its stats unless `TEAM_API_KEY` is set. A multi-team product would need user accounts and per-link ownership.
- **Public URL.** Short links are built from the configured `PUBLIC_BASE_URL`, not from the request's `Host` header, which a client can set to anything. It is converted to its ASCII form at startup, so an international domain such as `bücher.example` becomes `xn--bcher-kva.example`. A `Location` header must be ASCII, and a non-ASCII one used to fail after the link was already saved.
- **Scaling out.** Several replicas on several nodes would need PostgreSQL for links, visits and quotas. The per-client quota check would still need to be serialized, for example with `SELECT … FOR UPDATE` on a per-client row or an advisory lock. Changing the database alone doesn't remove the last-slot race.

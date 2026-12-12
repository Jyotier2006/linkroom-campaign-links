<div align="center">

<img src="linkroom/static/mark.svg" width="64" alt="Linkroom logo">

# Linkroom

**Short campaign links with spam protection and click insights, for an internal marketing team.**

[![Linkroom checks](https://github.com/Jyotier2006/linkroom-campaign-links/actions/workflows/ci.yml/badge.svg)](https://github.com/Jyotier2006/linkroom-campaign-links/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-kind%20tested-326CE5?logo=kubernetes&logoColor=white)

</div>

Linkroom turns a long campaign URL into a short link such as `http://localhost:8000/r/winter-sale`, redirects every visitor to the original page, and records each visit. Team members can look up a code to see its destination, creation time, total clicks and latest opens. A rate limiter written in plain Python stops any single client from creating more than five links a minute. Existing links always keep redirecting.

## Demo

<p align="center">
  <a href="https://cdn.jsdelivr.net/gh/Jyotier2006/linkroom-campaign-links@17e0da9/Linkroom_Demo.mp4">
    <img src="docs/images/demo-thumbnail.jpg" width="860" alt="Play the 4-minute demo video. This frame shows a link's two clicks, its last opening time and the seven-day chart.">
  </a>
</p>

<p align="center"><b><a href="https://cdn.jsdelivr.net/gh/Jyotier2006/linkroom-campaign-links@17e0da9/Linkroom_Demo.mp4">▶ Watch the 4-minute demo</a></b> in your browser, or <a href="https://github.com/Jyotier2006/linkroom-campaign-links/raw/refs/heads/main/Linkroom_Demo.mp4">download the MP4</a>.</p>

The recording explains the problem and the stack, then creates a custom link and a generated one, shows that `Winter-Sale` and `winter-sale` count as the same code, and opens the link with its tracking tags intact. It reads the link's clicks and seven-day chart, shows that `HEAD` requests aren't counted, walks through the limiter, and creates links until the sixth gets `429` and a countdown, while the existing link keeps counting visits. It ends with the test where two requests race for the last slot, and the Docker and Kubernetes setups, where the link and its clicks survive a restart.

## Contents

- [What the brief asked for](#what-the-brief-asked-for)
- [Tech stack](#tech-stack)
- [Quick start](#quick-start)
- [Dashboard](#dashboard)
- [Architecture](#architecture)
- [Request workflows](#request-workflows)
- [Spam protection](#spam-protection)
- [Data model](#data-model)
- [API reference](#api-reference)
- [Edge cases](#edge-cases)
- [Run with Python](#run-with-python)
- [Run with Docker](#run-with-docker)
- [Run on Kubernetes](#run-on-kubernetes)
- [Configuration](#configuration)
- [Troubleshooting](#troubleshooting)
- [Testing and CI](#testing-and-ci)
- [Benchmarks](#benchmarks)
- [Project structure](#project-structure)
- [Design decisions](#design-decisions)
- [Limits and next steps](#limits-and-next-steps)

## What the brief asked for

| Requirement | How Linkroom meets it |
| --- | --- |
| Submit a valid web URL and get a short link | `POST /api/links` accepts absolute `http`/`https` URLs only and returns `201` with the short URL. The query string and fragment are kept exactly, so UTM tags survive. |
| Optional custom name, rejected cleanly if taken | `custom_code` takes 1–48 letters, digits, `-` or `_`. Codes are case-insensitive and saved in lowercase. A taken name returns `409 Conflict` and uses none of the creation quota. |
| Generate a unique code when none is given | An eight-character code from `secrets` (36⁸ ≈ 2.8 trillion options). The database's primary key decides collisions, and the service retries with a fresh code. |
| No more than 5 links per client per minute | A sliding-window limiter in [`limiter.py`](linkroom/limiter.py), written in plain Python with SQLite and no rate-limiting library. |
| Say how long to wait | `429 Too Many Requests`, a `Retry-After` header and `retry_after_seconds` in the body, rounded up to whole seconds. |
| Visiting links is never blocked | The redirect route has no quota at all. Tests open links while creation is blocked. |
| Redirect, and record every valid visit | `GET /r/{code}` stores one visit row, then returns `302` to the destination. |
| Unknown links get a proper response | `404` with a JSON message. Nothing is recorded. |
| Insights per code | `GET /api/links/{code}/stats` returns the original URL, creation time, total clicks, last access, the 10 latest timestamps and a 7-day UTC chart. |

### How the brief was read

Where the brief left room for interpretation, these are the choices made:

- **"5 links per minute"** means at most 5 in any rolling 60 seconds, not per clock minute.
- **"A valid web URL"** is an absolute `http` or `https` URL with a host. Other schemes, embedded usernames or passwords, spaces and invalid ports are rejected.
- **"A single client"** is the connecting IP address. IPv6 addresses are grouped by /64, because one household or server usually owns a whole /64.
- **A visit** is a successful `GET` of a short link. `HEAD` requests and stats lookups don't count, but link-preview bots that send a `GET` do.
- **"Recent access timestamps"** are the 10 latest opens, in UTC.
- **Only links actually created** use the 5-per-minute quota. Failed attempts, such as taken names, have a separate limit of 30 per minute.
- **Short codes ignore letter case**, so `Winter-Sale` and `winter-sale` are the same link.

## Tech stack

<p align="center">
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/python/python-original.svg" height="44" alt="Python" title="Python">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/fastapi/fastapi-original.svg" height="44" alt="FastAPI" title="FastAPI">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/swagger/swagger-original.svg" height="44" alt="Swagger UI" title="Swagger UI">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/sqlite/sqlite-original.svg" height="44" alt="SQLite" title="SQLite">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/html5/html5-original.svg" height="44" alt="HTML" title="HTML">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/css3/css3-original.svg" height="44" alt="CSS" title="CSS">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/javascript/javascript-original.svg" height="44" alt="JavaScript" title="JavaScript">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/docker/docker-original.svg" height="44" alt="Docker" title="Docker">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/kubernetes/kubernetes-original.svg" height="44" alt="Kubernetes" title="Kubernetes">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/githubactions/githubactions-original.svg" height="44" alt="GitHub Actions" title="GitHub Actions">&nbsp;&nbsp;
  <img src="https://cdn.jsdelivr.net/gh/devicons/devicon@v2.18.0/icons/playwright/playwright-original.svg" height="44" alt="Playwright" title="Playwright">
</p>

| Technology | What it does here |
| --- | --- |
| **Python 3.11+** | The whole backend. The rate limiter needs nothing beyond the standard library. |
| **FastAPI**, Pydantic, Uvicorn | Routes, request validation, error responses and interactive Swagger docs, served by the Uvicorn ASGI server. |
| **SQLite**, WAL mode | Stores links, visits and quota events. Its write lock keeps the 5-per-minute check exact under concurrent requests. |
| **HTML, CSS, JavaScript** | The dashboard, with no framework and no build step. |
| **Docker**, Docker Compose | A non-root image with a health check, and local hosting with a persistent volume. |
| **Kubernetes**, kind | Deployment, Service and storage manifests, tested on a local kind cluster. |
| **GitHub Actions** | Runs the tests, the browser checks and the Docker and Kubernetes deployment checks on every push. |
| **Playwright**, unittest, HTTPX | Browser tests of the dashboard, and API tests against a real SQLite file. |

The brief allowed Flask or FastAPI, and SQLite or PostgreSQL. FastAPI validates requests and generates interactive docs without extra code. SQLite needs no database server, so anyone can run the project with one command. [Limits and next steps](#limits-and-next-steps) covers moving to PostgreSQL.

## Quick start

Clone the repository, then pick one way to run it. Each serves the dashboard at **http://localhost:8000** and interactive API docs at **http://localhost:8000/docs**.

```sh
git clone https://github.com/Jyotier2006/linkroom-campaign-links.git
cd linkroom-campaign-links
```

### 🐍 Python 3.11+

Windows PowerShell is shown here. macOS and Linux commands are under [Run with Python](#run-with-python).

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn linkroom.main:app --port 8000 --no-proxy-headers
```

### 🐳 Docker Compose

```sh
docker compose up --build -d --wait
```

### ☸️ Kubernetes (kind)

```sh
docker build -t linkroom:local .
kind create cluster --name linkroom
kind load docker-image linkroom:local --name linkroom
kubectl apply -k deploy/k8s
kubectl -n linkroom rollout status deployment/linkroom
kubectl -n linkroom port-forward svc/linkroom 8000:80
```

### Try it

Run the whole API flow against the running app in under a minute:

```sh
python scripts/demo.py --base-url http://127.0.0.1:8000
```

It creates a custom link, rejects a duplicate and a self-link, opens the link, then keeps creating links until your IP reaches the five-per-minute limit and gets a `429`. If five links were already created in the last minute, it tells you how many seconds to wait. With the dependencies installed, `python scripts/demo.py` on its own runs the same steps against a temporary server instead.

> [!NOTE]
> On Windows, `localhost` resolves to IPv6 `::1` first. The app listens on IPv4 only, so Python and PowerShell wait about 2 seconds per request before falling back. Browsers and `curl` switch over immediately. Use `127.0.0.1` in scripts.

## Dashboard

<p align="center">
  <img src="docs/images/dashboard.png" width="860" alt="Linkroom dashboard: the create-link form on the left, and insights for winter-sale on the right with 65 total clicks, a seven-day bar chart and the latest opens">
</p>

- **Create** a link from a destination URL and an optional custom code. **Copy** puts the short link on the clipboard, and **Open** follows it in a new tab.
- **Refresh stats** reloads the total, the last open, the seven-day chart and the ten latest opens. All times are UTC.
- **Look up** any code under *Link insights*. The page address keeps `?code=…`, so a lookup can be bookmarked or shared.
- When the creation limit is reached, the button counts down the seconds the server sent back, and existing links keep working.
- If `TEAM_API_KEY` is set, the dashboard asks for the key before showing insights.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        UI["Dashboard<br/>static HTML, CSS, JS"]
        SW["Swagger UI<br/>/docs"]
        CLI["curl, scripts,<br/>other services"]
        V["Visitors opening<br/>short links"]
    end

    subgraph App["FastAPI app · linkroom/"]
        M["main.py<br/>routes, HTTP errors,<br/>self-link check"]
        MD["models.py<br/>input validation,<br/>code normalization"]
        S["service.py<br/>create · open · peek · stats<br/>transaction boundaries"]
        L["limiter.py<br/>sliding-window quotas,<br/>IPv6 /64 grouping"]
        D["database.py<br/>connections, schema,<br/>commit and rollback"]
    end

    DB[("SQLite, WAL mode<br/>links · visits<br/>creation_events · creation_attempts")]

    UI --> M
    SW --> M
    CLI --> M
    V --> M
    M --> MD
    M --> S
    S --> L
    S --> D
    L --> D
    D --> DB
```

Each layer has one job. Routes translate HTTP into function calls and errors into status codes. The service owns every unit of work and its transaction. The limiter holds the quota rules. Only the database module talks to SQLite. The clock and the code generator are injected into the service, so tests control time exactly instead of sleeping.

## Request workflows

### Creating a link

```mermaid
flowchart TD
    A["POST /api/links"] --> B{"Valid body?<br/>http/https URL,<br/>code pattern"}
    B -->|no| R422["422 Unprocessable"]
    B -->|yes| C{"Destination is a<br/>Linkroom short link?"}
    C -->|yes| R422b["422 Cannot point back"]
    C -->|no| T["BEGIN IMMEDIATE<br/>take the writer lock, read the clock"]
    T --> Q{"Attempt quota or<br/>creation quota full?"}
    Q -->|yes| R429["429 + Retry-After<br/>rollback, nothing stored"]
    Q -->|no| ATT["Record the attempt"]
    ATT --> INS{"INSERT code<br/>ON CONFLICT DO NOTHING"}
    INS -->|"custom code taken"| C409["COMMIT the attempt"] --> R409["409 Conflict"]
    INS -->|"generated code taken"| RETRY{"Fewer than<br/>12 tries?"}
    RETRY -->|yes| INS
    RETRY -->|no| R503["503 rollback, retry later"]
    INS -->|inserted| REC["Record the creation"] --> COMMIT["COMMIT"] --> R201["201 Created<br/>short_url + Location header"]
```

Validation and the self-link check run before the database is touched, so bad input never uses quota. Both quotas are checked and updated inside the same `BEGIN IMMEDIATE` transaction as the insert. Two requests competing for a client's last slot therefore can't both succeed.

### Opening a link and reading insights

```mermaid
sequenceDiagram
    autonumber
    actor Visitor
    actor Marketer
    participant API as FastAPI
    participant Svc as LinkService
    participant DB as SQLite

    Visitor->>API: GET /r/Winter-Sale
    API->>Svc: open("winter-sale")
    Svc->>DB: BEGIN IMMEDIATE, find link, INSERT visit only if found, COMMIT
    alt code exists
        API-->>Visitor: 302 Location = original URL, Cache-Control no-store
    else unknown code
        API-->>Visitor: 404 No link was found
    end

    Note over Visitor,API: HEAD /r/{code} returns the same 302 but records nothing

    Marketer->>API: GET /api/links/winter-sale/stats
    API->>Svc: stats("winter-sale")
    Svc->>DB: one read snapshot - count, latest 10, 7 daily totals
    API-->>Marketer: 200 JSON insights
```

A `302` (temporary) redirect is deliberate. Browsers cache a `301` and skip the server next time, and those visits would never be counted.

## Spam protection

The limiter is a **sliding-window log**. Each client has an event row per action, and a request is allowed when fewer than *N* events are younger than 60 seconds. Unlike a fixed window that resets on the minute, this can't be gamed by sending 5 requests at 0:59 and 5 more at 1:00.

```text
time (s)        0    5    10   15   20  ............ 45 ............ 60   65
creations       ●    ●    ●    ●    ●
                └──────────── 60-second window of the oldest event ─────┘
request at 45 s  →  429, Retry-After: 15    (the event at 0 s expires at 60 s)
request at 60 s  →  201 Created             (the event at 0 s has left the window)
request at 61 s  →  429, Retry-After: 4     (the event at 5 s expires at 65 s)
```

| Quota | Limit per client per rolling minute | What counts | Why |
| --- | --- | --- | --- |
| `creations` | **5** | Links actually created | The brief's rule. Stops bots filling the database. |
| `attempts` | **30** | Every request that reaches the database, including rejected duplicates | Stops a bot from probing for taken names with endless duplicates. Over the limit, a request is refused before any insert is tried, though it still takes a brief turn on the write lock. |

The 429 body names the quota that blocked the request, so the dashboard can explain it:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 15
Cache-Control: no-store

{
  "detail": "Creation limit reached. Try again in 15 seconds.",
  "limit": "creations",
  "retry_after_seconds": 15
}
```

**Who counts as a client?** IPv4 clients are limited per address. IPv6 clients are limited per **/64 block**, because a single household or server normally owns a whole /64 and could otherwise rotate through billions of addresses. The app uses the TCP peer address and ignores `X-Forwarded-For` by default, so a client can't fake its identity with a header.

**Why store quota events in SQLite instead of a Python dict?** The quota survives restarts and is shared by every worker process using the same file. The check and the insert also commit or roll back together, so a failed write never spends quota.

## Data model

```mermaid
erDiagram
    LINKS ||--o{ VISITS : "is opened as"
    LINKS {
        TEXT code PK "lowercase, 1-48 chars"
        TEXT destination "original URL, unchanged"
        INTEGER created_us "UTC microseconds"
    }
    VISITS {
        INTEGER id PK
        TEXT link_code FK
        INTEGER visited_us "UTC microseconds"
    }
    CREATION_EVENTS {
        TEXT client_ip "IPv4 or IPv6 /64"
        INTEGER created_us
    }
    CREATION_ATTEMPTS {
        TEXT client_ip "IPv4 or IPv6 /64"
        INTEGER created_us
    }
```

- One row per visit means the total and the recent timestamps come from the same data and can't drift apart. An index on `(link_code, visited_us DESC)` keeps both queries fast.
- Times are stored as integer microseconds, so ordering is exact. The API returns RFC 3339 UTC strings such as `2026-12-12T09:30:00.123456Z`.
- Expired quota rows are deleted as new ones are written, so the quota tables stay small. Visitor IPs are never stored.

### Cost per request

With *n* rows in a table and *k* visits for one link:

| Request | Database work | Cost |
| --- | --- | --- |
| Create a link | Read up to 5 and 30 recent quota events by index, then insert the link and two events | O(log&nbsp;n) |
| Open a link (`GET`) | Look up the code by primary key and insert one visit | O(log&nbsp;n) |
| Check a link (`HEAD`) | Look up the code by primary key | O(log&nbsp;n) |
| Read stats | Count the link's visits, read the latest 10 and total the last 7 days | O(log&nbsp;n&nbsp;+&nbsp;k) |

The creation limit depends only on the 5th most recent creation. If it happened less than 60 seconds ago, the client must wait until it leaves the window, rounded up to whole seconds. For links with millions of visits, a stored counter would make stats O(1); see [next steps](#limits-and-next-steps).

## API reference

| Method and path | Success | Other responses |
| --- | --- | --- |
| `POST /api/links` | `201` with code, short URL, original URL, creation time and a `Location` header | `409` code taken · `422` invalid input or self-link · `429` quota used up · `503` temporary failure |
| `GET /r/{code}` | `302` to the destination, after the visit is saved | `404` unknown code · `503` database busy |
| `HEAD /r/{code}` | `302` without recording a visit | `404` unknown code |
| `GET /api/links/{code}/stats` | `200` with insights | `404` unknown code · `401` wrong or missing team key, if one is configured |
| `GET /health/live` | `200` while the process is up | |
| `GET /health/ready` | `200` when the database answers | `503` storage unavailable |

**macOS, Linux or Git Bash**

```sh
curl -i http://localhost:8000/api/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.org/?utm_source=email","custom_code":"winter-sale"}'

curl -i http://localhost:8000/r/winter-sale            # 302, counts one visit
curl http://localhost:8000/api/links/winter-sale/stats
```

**Windows PowerShell**

```powershell
$body = @{ url = "https://example.org/?utm_source=email"; custom_code = "winter-sale" } | ConvertTo-Json
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/links `
    -ContentType "application/json" -Body $body

curl.exe -i http://127.0.0.1:8000/r/winter-sale          # 302, counts one visit
Invoke-RestMethod http://127.0.0.1:8000/api/links/winter-sale/stats
```

<details>
<summary><b>Example responses</b></summary>

`POST /api/links` → `201 Created`

```json
{
  "code": "winter-sale",
  "short_url": "http://localhost:8000/r/winter-sale",
  "original_url": "https://example.org/?utm_source=email",
  "created_at": "2026-12-12T09:30:00.123456Z"
}
```

`GET /api/links/winter-sale/stats` → `200 OK`

```json
{
  "code": "winter-sale",
  "short_url": "http://localhost:8000/r/winter-sale",
  "original_url": "https://example.org/?utm_source=email",
  "created_at": "2026-12-12T09:30:00.123456Z",
  "total_clicks": 2,
  "last_accessed_at": "2026-12-12T09:31:10.654321Z",
  "recent_accesses": ["2026-12-12T09:31:10.654321Z", "2026-12-12T09:30:42.000001Z"],
  "daily_clicks": [
    {"date": "2026-12-06", "clicks": 0},
    {"date": "2026-12-07", "clicks": 0},
    {"date": "2026-12-08", "clicks": 0},
    {"date": "2026-12-09", "clicks": 0},
    {"date": "2026-12-10", "clicks": 0},
    {"date": "2026-12-11", "clicks": 0},
    {"date": "2026-12-12", "clicks": 2}
  ]
}
```

A new link has `total_clicks: 0`, `last_accessed_at: null`, an empty `recent_accesses` list and seven zero days.

</details>

## Edge cases

| Situation | Result |
| --- | --- |
| Custom code already exists, in any letter case | `409`, and the original link is unchanged |
| `Winter-Sale` as a custom code | Saved as `winter-sale`. `/r/WINTER-SALE` and `/r/winter-sale` both work. |
| `example.com`, `ftp://…`, `javascript:…`, `https://user:pass@…`, spaces, port `65536` | `422` with a readable message |
| Destination that is another short link on Linkroom's host, such as `http://localhost:8000/r/loop` | `422`. It would loop forever and count a click on every hop. Other spellings are caught too: `127.0.0.1`, `[::1]` or `0x7f.0.0.1` for the host, and `/%72/loop`, `/docs/../r/loop` or `//r/loop` for the path. |
| Destination that is another page on Linkroom's host, such as `/docs` | Allowed, because only `/r/` paths redirect. A landing page on a shared domain works. |
| Generated code collides with an existing one | Retried with a new random code, up to 12 times, then `503` |
| Sixth creation within 60 seconds | `429` with `Retry-After`. Redirects and stats keep working. |
| 31st attempt within 60 seconds, for example repeated duplicates | `429` with `"limit": "attempts"` |
| Two requests race for the client's last slot | Exactly one `201` and one `429`, guaranteed by `BEGIN IMMEDIATE` |
| Client rotates IPv6 addresses inside one /64 | Shares a single quota |
| Unknown code | `404`. No visit is stored. |
| `HEAD` request from a link checker | `302` without counting a visit |
| Reading stats | Never counts as a visit |
| Trailing slash, `/r/winter-sale/` | `307` to `/r/winter-sale` |
| International domain, `https://bücher.example` | Stored exactly as typed. The redirect header uses the punycode form. |
| Linkroom itself on an international domain, such as `PUBLIC_BASE_URL=https://bücher.example` | Short links use the punycode form, `https://xn--bcher-kva.example/r/…`, which is valid in every `Location` header. |
| Database busy for more than 5 seconds | `503` with `Retry-After: 1` instead of hanging |
| Process, container or pod restart | Links, visits and active quotas persist |

## Run with Python

Needs **Python 3.11 or newer** (tested on 3.11, 3.12 and 3.14). On Windows, change `-3.12` to whichever version you have installed, for example `py -3.13`.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn linkroom.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

**macOS or Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn linkroom.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

The database is created at `data/linkroom.sqlite3` on first start. If you use a port other than 8000, set `PUBLIC_BASE_URL` to match, for example `$env:PUBLIC_BASE_URL = "http://localhost:9000"` in PowerShell, so returned short links point to the right place.

> [!TIP]
> On Windows, avoid keeping the project inside a OneDrive, Dropbox or Google Drive folder while the app runs. Sync clients can lock SQLite's `-wal` and `-shm` files. Run it from a folder such as `C:\dev`, or set `DATABASE_PATH` to a path outside the synced folder.

## Run with Docker

```mermaid
flowchart LR
    B["Browser or curl<br/>on your machine"]
    subgraph Docker["Docker Compose · service app"]
        C["linkroom container<br/>python:3.12-slim<br/>uvicorn on :8000<br/>runs as UID 10001"]
        H["HEALTHCHECK<br/>/health/ready every 10 s"]
    end
    V[("named volume<br/>linkroom-data")]
    B -->|"127.0.0.1:8000"| C
    C -->|"/data/linkroom.sqlite3"| V
    H -.-> C
```

```sh
docker compose up --build -d --wait   # build, start, and wait until healthy
docker compose ps                     # STATUS shows (healthy)
docker compose logs -f app            # follow the logs
docker compose down                   # stop; data stays in the volume
docker compose down -v                # stop and delete all data
```

| Image detail | Value |
| --- | --- |
| Base | `python:3.12-slim`, with only `requirements.txt` installed |
| User | Non-root UID/GID `10001` |
| Port | `8000`, published on `127.0.0.1` only, so it isn't exposed to your network |
| Storage | `/data` on the named volume `linkroom-data` |
| Health | Docker `HEALTHCHECK` calls `/health/ready` |
| Settings | Read from an optional `.env` file. Copy [`.env.example`](.env.example) to start. |

To check that data survives a container replacement:

```sh
python scripts/demo.py --base-url http://127.0.0.1:8000 --receipt receipt.json
docker compose down
docker compose up -d --wait
python scripts/demo.py --base-url http://127.0.0.1:8000 --verify receipt.json
```

## Run on Kubernetes

```mermaid
flowchart LR
    U["Browser"]
    PF["kubectl port-forward"]
    subgraph NS["namespace: linkroom"]
        SVC["Service linkroom<br/>ClusterIP :80"]
        subgraph DEP["Deployment linkroom · 1 replica · Recreate"]
            POD["Pod<br/>non-root · read-only root FS<br/>all capabilities dropped"]
        end
        PVC[("PVC linkroom-data<br/>1 GiB · ReadWriteOnce")]
        SEC["Secret linkroom-team<br/>optional"]
    end
    U -->|"localhost:8000"| PF
    PF --> SVC
    SVC -->|"targetPort 8000"| POD
    POD -->|"mount /data"| PVC
    SEC -.->|"TEAM_API_KEY"| POD
```

Needs Docker, [kind](https://kind.sigs.k8s.io/) and `kubectl`. The manifests in [`deploy/k8s/`](deploy/k8s) are applied together by Kustomize.

```sh
docker build -t linkroom:local .
kind create cluster --name linkroom
kind load docker-image linkroom:local --name linkroom
kubectl --context kind-linkroom apply -k deploy/k8s
kubectl --context kind-linkroom -n linkroom rollout status deployment/linkroom --timeout=180s
kubectl --context kind-linkroom -n linkroom port-forward service/linkroom 8000:80
```

| Manifest | Contents |
| --- | --- |
| [`namespace.yaml`](deploy/k8s/namespace.yaml) | The `linkroom` namespace |
| [`deployment.yaml`](deploy/k8s/deployment.yaml) | One replica with the `Recreate` strategy, readiness and liveness probes, CPU and memory limits, a hardened security context, and the optional team key from a Secret |
| [`service.yaml`](deploy/k8s/service.yaml) | A `ClusterIP` Service from port 80 to the container's port 8000 |
| [`storage.yaml`](deploy/k8s/storage.yaml) | A 1 GiB `ReadWriteOnce` PersistentVolumeClaim for the SQLite file |
| [`kustomization.yaml`](deploy/k8s/kustomization.yaml) | Applies all four into the namespace |

**Why one replica with `Recreate`?** SQLite allows one writer per file, and a `ReadWriteOnce` volume mounts on one node. `Recreate` stops the old pod before the new one starts, so two pods never write to the same file. Running several replicas would need a shared database such as PostgreSQL (see [next steps](#limits-and-next-steps)).

To protect insights with a team key, run `kubectl -n linkroom create secret generic linkroom-team --from-literal=api-key=<your-key>`, then restart the Deployment. When you are done, `kind delete cluster --name linkroom` removes the cluster and its data. The [deployment guide](docs/DEPLOYMENT.md) covers a persistence check across pod restarts, and troubleshooting.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | The origin used to build short links. It must be an `http(s)` origin with no path. An international domain is stored in its punycode form, as browsers use it. It also tells the API which destinations would be its own short links. |
| `DATABASE_PATH` | `data/linkroom.sqlite3` (Python), `/data/linkroom.sqlite3` (containers) | The SQLite file. Its folder must be writable. |
| `TEAM_API_KEY` | empty | When set, the stats endpoint requires a matching `X-Team-Key` header. The dashboard asks for it. Creation and redirects stay open. |

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `py -3.12` says that version isn't installed | Run `py -0` to list your versions and use any from 3.11 up, for example `py -3.13`. |
| Port 8000 is already in use | Stop the other app, or start Linkroom on another port and set `PUBLIC_BASE_URL` to match. With Docker, change the first `8000` in `compose.yaml` and set `PUBLIC_BASE_URL` in `.env`. |
| Scripts take about 2 seconds per request on Windows | Use `http://127.0.0.1:8000` instead of `localhost`. Windows tries IPv6 first, and the app listens on IPv4. |
| `docker-credential-desktop` not found when building in Git Bash | Run the Docker commands from PowerShell or Command Prompt. |
| Database errors while the project is in OneDrive or Dropbox | Sync clients can lock SQLite's files. Move the project to a local folder such as `C:\dev`, or set `DATABASE_PATH` outside the synced folder. |
| `kind` isn't recognized | Install it with `winget install Kubernetes.kind`, or see the [kind docs](https://kind.sigs.k8s.io/). Docker Desktop already includes `kubectl`. |
| The walkthrough asks you to wait | Your IP created five links in the last minute. Run it again after the number of seconds it prints. |
| A Kubernetes pod stays `Pending` | Check its volume with `kubectl -n linkroom describe pvc linkroom-data`. The [deployment guide](docs/DEPLOYMENT.md) covers more. |

## Testing and CI

```sh
python -m unittest discover -v     # 30 tests: the API on a real SQLite file, plus the scripts
python scripts/demo.py             # live HTTP walkthrough on a temporary server
```

The tests drive the real ASGI app through `httpx` with an injected clock. They cover the 60-second boundary down to the microsecond, `Retry-After` rounding, both quotas, IPv6 grouping, two clients racing for the last slot, rollback when a write fails, self-link rejection, case-insensitive codes, `HEAD` requests, international domains, every spelling of `PUBLIC_BASE_URL` producing a short link that redirects, connection reuse, bounded waits for the write lock, and persistence across app restarts.

**Browser tests (optional)** drive the dashboard in Chromium at desktop (1536×1024) and phone (390×844) sizes:

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python tests/browser_flow.py
```

Every push runs three GitHub Actions jobs:

```mermaid
flowchart LR
    P["push · pull request · manual"] --> A & B & C
    A["api job<br/>Python 3.11 and 3.12"] --> A1["unit tests"] --> A2["demo walkthrough"]
    B["dashboard job"] --> B1["Playwright Chromium<br/>desktop and phone"]
    C["deployment job"] --> C1["docker compose up<br/>save a receipt"] --> C2["recreate the container<br/>verify the receipt"] --> C3["kind cluster<br/>apply manifests"] --> C4["restart the pod<br/>verify the receipt"]
```

## Benchmarks

Measured with [`scripts/benchmark.py`](scripts/benchmark.py) on a laptop with an Intel Core i7-12700H (14 cores), 16 GB of RAM and an NVMe SSD, running Windows 11, Python 3.12.6 and SQLite 3.45.3. The script starts one uvicorn worker on a fresh database, seeds a link with 100,000 visits, and sends 2,000 requests per case over 16 keep-alive connections from the same machine. Each figure is the median of 3 runs, and every response had the expected status.

```sh
python scripts/benchmark.py --runs 3
```

| Request | Throughput | p50 | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| `GET /r/{code}`, redirect and record the visit | 805&nbsp;req/s | 19.4&nbsp;ms | 23.8&nbsp;ms | 26.8&nbsp;ms |
| `HEAD /r/{code}`, check without recording | 2,057&nbsp;req/s | 7.6&nbsp;ms | 10.3&nbsp;ms | 14.2&nbsp;ms |
| Stats for a link with 2,200 visits | 843&nbsp;req/s | 18.5&nbsp;ms | 24.8&nbsp;ms | 29.5&nbsp;ms |
| Stats for a link with 100,000 visits | 445&nbsp;req/s | 34.9&nbsp;ms | 42.0&nbsp;ms | 44.8&nbsp;ms |
| `POST /api/links`, created from 200 client addresses | 507&nbsp;req/s | 30.6&nbsp;ms | 37.6&nbsp;ms | 45.2&nbsp;ms |
| `POST /api/links` over the limit, rejected with `429` | 1,103&nbsp;req/s | 14.3&nbsp;ms | 16.5&nbsp;ms | 18.7&nbsp;ms |
| `GET /r/{code}` while 2,000 creations are rejected at the same time | 443&nbsp;req/s | 17.6&nbsp;ms | 21.5&nbsp;ms | 24.2&nbsp;ms |
| `GET /health/live`, no database: the framework's own ceiling | 2,579&nbsp;req/s | 5.6&nbsp;ms | 8.2&nbsp;ms | 18.8&nbsp;ms |

- **Every redirect is a durable write.** The visit is committed and flushed to disk before the `302` goes out, so writes top out near 800 a second here, while reads reach about 2,000, close to the framework's own ceiling.
- **The limit is cheap to enforce.** Rejecting an over-quota request costs two small indexed reads and no write. While a bot's 2,000 creations were being rejected, visits kept flowing at 443 a second with a p99 of 24 ms.
- **Stats grow with a link's visits.** At 100,000 visits a stats request takes 35 ms at the median, as the [cost table](#cost-per-request) predicts. A stored counter would make it constant.
- **Latency is mostly queueing.** Sixteen connections send at once, so a request spends most of its time waiting for its turn.

`python scripts/benchmark.py --base-url http://127.0.0.1:8000` measures an app that is already running, such as the Docker container. It skips the seeded and many-address cases, because it can't add data directly or choose client addresses there. It accepts only a plain `http://` origin: the client has no HTTPS support, so it refuses rather than send requests, or a team key, unencrypted.

If `TEAM_API_KEY` is set, stats requests send it. Every row is checked against the status it should return, and the script exits with an error naming any row that got something else, so a row can't quietly time the wrong operation.

### What the first benchmark run fixed

The first measurements found two problems. Opening a SQLite connection takes about 10 ms on Windows, and every request opened a new one. Writers that arrived together also waited in SQLite's busy handler, whose growing sleeps pushed a few past the 5-second limit. Pooling connections and letting writers take turns on a lock fixed both, and every commit is still flushed to disk:

| Request | Before | After |
| --- | --- | --- |
| Redirects | 108&nbsp;req/s, p99 1,408.1&nbsp;ms, 2 failed with `503` | **805&nbsp;req/s, p99 26.8&nbsp;ms**, none failed |
| Creations | 111&nbsp;req/s, p99 1,984.8&nbsp;ms, 1 failed with `503` | **507&nbsp;req/s, p99 45.2&nbsp;ms**, none failed |
| Redirects during a flood of rejected creations | 81&nbsp;req/s, p99 1,244.1&nbsp;ms | **443&nbsp;req/s, p99 24.2&nbsp;ms** |
| `HEAD` checks | 1,200&nbsp;req/s, p99 85.8&nbsp;ms | **2,057&nbsp;req/s, p99 14.2&nbsp;ms** |

The `503` counts are across all three runs: 2 of 6,000 redirects and 1 of 3,000 creations.

## Project structure

```text
linkroom-campaign-links/
├── linkroom/
│   ├── main.py            # FastAPI app: routes, error mapping, self-link check, docs, health
│   ├── models.py          # request/response models, URL validation, code normalization
│   ├── service.py         # create, open, peek, stats, each in one transaction
│   ├── limiter.py         # sliding-window quotas and client identity (IPv6 /64)
│   ├── database.py        # SQLite connections, schema, BEGIN/COMMIT/ROLLBACK
│   ├── config.py          # settings from environment variables
│   ├── errors.py          # domain errors, mapped to HTTP codes in main.py
│   └── static/            # dashboard: index.html, app.css, app.js, mark.svg
├── tests/
│   ├── test_api.py        # 29 API and integration tests
│   ├── test_scripts.py    # the benchmark's --base-url check
│   └── browser_flow.py    # optional Playwright dashboard test
├── scripts/
│   ├── demo.py            # repeatable live walkthrough and persistence receipts
│   └── benchmark.py       # throughput and latency benchmark
├── deploy/k8s/            # Namespace, Deployment, Service, PVC, Kustomization
├── docs/                  # architecture deep dive, deployment guide, screenshot
├── .github/workflows/     # CI: tests, browser, Docker and kind
├── Dockerfile
└── compose.yaml
```

## Design decisions

| Decision | Reason |
| --- | --- |
| **SQLite in WAL mode** | It needs no database server, so a reviewer can run the project in one command. WAL lets reads continue while one write is in progress. |
| **`BEGIN IMMEDIATE` for writes** | It takes the writer lock before reading the quota. That makes "check the quota, then insert" atomic across threads and processes. |
| **Quota counts only real creations** | A typo or a taken name shouldn't cost one of five slots. The separate 30-attempt quota still limits bots. |
| **One row per visit** | Totals, recent times and daily charts come from one source of truth, with no counter to drift. |
| **`302` with `no-store`** | Every visit reaches the server and is counted. A `301` would be cached by browsers. |
| **The `/r/` prefix** | Short codes can never collide with app routes such as `/docs` or `/api`. |
| **Case-insensitive codes** | People retype links by hand. `Winter-Sale` and `winter-sale` mean the same link. |
| **Connection pool and writer turns** | Opening a SQLite connection takes about 10 ms on Windows. Reusing connections, and queueing writers on a lock instead of in SQLite's busy handler, made redirects 7 times faster and stopped `503`s under load (see [Benchmarks](#benchmarks)). |
| **Injected clock and code generator** | Tests can jump to exactly 59.999999 s without sleeping, and force collisions on purpose. |
| **Constant-time key comparison** | `hmac.compare_digest` keeps response timing from revealing how much of a guessed team key was correct. |
| **Ignore forwarded headers** | `X-Forwarded-For` can be set by anyone. Behind a trusted proxy, configure uvicorn's `--forwarded-allow-ips` instead. |

The [architecture notes](docs/ARCHITECTURE.md) go deeper into transactions, concurrency and trade-offs.

## Limits and next steps

- **Several replicas:** move links, visits and quotas to PostgreSQL and keep the per-client quota check in a single transaction. That would use `SELECT … FOR UPDATE` or an advisory lock per client.
- **Very popular links:** keep daily rollup counters updated in the same transaction as each visit, and keep raw rows for auditing.
- **Bot visits:** link-preview bots that send `GET` are counted, like any other client. Storing the `User-Agent` would let reports filter them out.
- **Accounts:** the optional shared team key suits a small internal team. A larger product would need user logins and per-link ownership.
- **Public hosting:** needs a real domain, HTTPS and a trusted reverse proxy, with `PUBLIC_BASE_URL` set to the public origin.

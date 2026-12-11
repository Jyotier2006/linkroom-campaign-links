# Linkroom

A FastAPI link shortener for a marketing team. Create a named campaign link, share it, and look up its visits in a small browser dashboard. Five successful creations are allowed per client IP in any rolling 60 seconds. Existing links keep redirecting while creation is limited.

## Demo

https://github.com/user-attachments/assets/4d604808-ffb9-420b-8ba6-8fcadf2e16c2

The 4-minute 23-second recording shows the live dashboard and API, the quota countdown, successful opens during cooldown, and the code and tests behind them. [Download the MP4](https://github.com/Jyotier2006/linkroom-campaign-links/raw/refs/heads/main/Linkroom_Demo.mp4).

## Start locally

**Docker Compose** needs Docker with the Compose plugin. From the repository root:

```sh
docker compose up --build -d --wait
```

Open **http://localhost:8000** for the dashboard or **http://localhost:8000/docs** for interactive Swagger UI. Both interfaces serve their assets locally. The initial database is empty. Use `docker compose down` to stop the app. The named volume retains links, visits, and unexpired quota records.

**Python** needs Python 3.11 or newer. Create a virtual environment and install the dependencies from the repository root.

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

The default Python database is `data/linkroom.sqlite3`, created automatically on startup. `requirements.txt` alone is sufficient to run the service.

## One-minute review

Use the Python environment above for these commands. On Windows, `.\.venv\Scripts\python.exe` can replace `python`.

```sh
python scripts/demo.py
python -m unittest discover -v
```

The first command launches a real HTTP server with a fresh temporary database, performs the walkthrough and stops the server. You can rerun it immediately. It exercises custom and generated codes, a duplicate name, query preservation, the fifth and sixth creations, redirects during cooldown, visit counts, and a missing link.

To exercise an already running installation, start with five available slots on your IP:

```sh
python scripts/demo.py --base-url http://localhost:8000 --receipt receipt.json
```

This mode requires only the Python standard library and writes five example links to the target. After recreating the container or pod, verify the same record without generating another visit:

```sh
python scripts/demo.py --base-url http://localhost:8000 --verify receipt.json
```

## Dashboard walkthrough

1. Enter a destination such as `https://example.org/?utm_source=instagram&campaign=winter` and enter `winter-sale` as the custom code. Create the link. **Copy** gives you the shareable URL, and **Open** follows the real redirect in a new tab.
2. Open it twice. Return to the dashboard and choose **Refresh stats**. The lifetime count is two. The two latest timestamps and the seven-day chart come from the API. Dates are UTC.
3. Leave the custom code blank to generate a code. Request a used name to see a conflict. Once the IP has used its five successful creations, the create button displays the server's countdown. Open and refresh remain available.
4. Look up a code from another session using **Link insights**. The selected code is saved in the page URL for bookmarking. A configured team key is requested only when loading protected insights.

## HTTP contract

| Method and path | Successful result | Other outcomes |
| --- | --- | --- |
| `POST /api/links` | `201` with the code, destination, creation time, short URL, and a Location header | `409` name taken, `422` invalid input, `429` quota exhausted, `503` temporary storage or generation failure |
| `GET /r/{code}` | `302` and a Location header containing the destination after the visit commits | `404` unknown code, `503` on database contention timeout |
| `GET /api/links/{code}/stats` | `200` with the link, lifetime count, last open, latest 10 opens, and seven UTC daily totals | `404` unknown code, `401` when a configured team key is missing or incorrect |
| `GET /health/live` | `200` while the process can answer | For liveness probes |
| `GET /health/ready` | `200` when the links table can be queried | `503` on storage failure |

Try the following in a POSIX shell. On Windows, use the interactive docs or the Python walkthrough.

```sh
curl -i http://localhost:8000/api/links \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.org/?utm_source=email","custom_code":"winter-sale"}'

curl -i http://localhost:8000/r/winter-sale
curl http://localhost:8000/api/links/winter-sale/stats
```

`curl -i` displays the redirect and records one open. Omit the optional custom code to receive a generated eight-character code. Custom codes accept 1–48 lowercase ASCII letters, digits, hyphens, or underscores. Destinations must be absolute HTTP(S) URLs. Embedded credentials, whitespace and malformed ports are rejected. The original URL is stored with its query string and fragment. Unknown request fields return a validation error.

A blocked creation returns an integer wait in both places:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 15
Cache-Control: no-store

{"detail":"Creation limit reached. Try again in 15 seconds.","retry_after_seconds":15}
```

A new link has `total_clicks: 0`, `last_accessed_at: null`, an empty recent list, and seven zero-filled day buckets. A click means a successful GET to the redirect endpoint. Previews and bots that actually request the URL can therefore count. Reading statistics never increments the count.

## Code and design

| Location | Responsibility |
| --- | --- |
| `linkroom/main.py` | Wires configuration, routes, HTTP errors, OpenAPI docs, static assets and health checks |
| `linkroom/models.py` | Validates URL and custom code input and defines the response shapes |
| `linkroom/service.py` | Runs the create, open and insights use cases inside explicit transaction boundaries |
| `linkroom/limiter.py` | Applies the rolling window in Python, computes retry timing, records successful creations |
| `linkroom/database.py` | Owns SQLite connections, schema, indexes, and commit/rollback behavior |
| `linkroom/static/` | Responsive accessible dashboard implemented with HTML, CSS and JavaScript |
| `tests/` | Real SQLite API/integration tests and optional Chromium browser checks |
| `deploy/k8s/` | Single-replica Deployment, persistent storage, Service and namespace |
| `.github/workflows/ci.yml` | Python tests, browser checks, Compose persistence and a local kind cluster on the runner |

Read the [architecture notes](docs/ARCHITECTURE.md) for the data model, quota algorithm, concurrency, and deployment limits. The [deployment guide](docs/DEPLOYMENT.md) covers configuration and Kubernetes. The [presenter guide](docs/WALKTHROUGH.md) contains a four-minute recording outline and interview questions.

## Optional browser test

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python tests/browser_flow.py
```

Set `BROWSER_EXECUTABLE` to use an existing Chromium executable. The test runs the same flow at 1536×1024 and 390×844. CI installs browser system prerequisites using Playwright on Ubuntu.

## Project scope

The local review setup allows insights to anyone with a code. Set `TEAM_API_KEY` for a shared team deployment. Five creations per IP, a ten-event recent list, and UTC calendar days are deliberate defaults. The Kubernetes example is for a single SQLite writer on persistent storage. Public hosting, a DNS name and individual user accounts require separate infrastructure choices.

# Architecture

## Request paths

```mermaid
flowchart TD
    Client["Dashboard or HTTP client"] --> API["FastAPI routes"]
    API --> Create["Create link"]
    API --> Open["Open link"]
    API --> Stats["Read insights"]
    Create --> Limit["Check IP quota"]
    Limit --> DB[("SQLite")]
    Open --> DB
    Stats --> DB
```

The dashboard and Swagger UI call the public API. Route functions translate HTTP inputs and errors. The service controls each unit of work. Connections have a short lifetime and each request receives its own connection. Synchronous route handlers run blocking SQLite work off the async event loop. Time and code generation are injected into the service for deterministic tests.

## Data model

| Relation | Key and relevant index | Reason |
| --- | --- | --- |
| `links(code, destination, created_us)` | Primary key on code | The generated and custom aliases share one namespace. The database arbitrates collisions. |
| `visits(id, link_code, visited_us)` | Foreign key to links. Index on code, descending visit time and descending id | A row is one successful GET. The index supports recent opens and date ranges. ID breaks timestamp ties. |
| `creation_events(client_ip, created_us)` | Composite index on client IP and descending creation time. Separate expiry index | Read at most five active events. Remove expired records efficiently as new links are created. |

Integers store UTC Unix time in microseconds. Responses use RFC 3339 UTC timestamps ending in `Z`. No visitor IP is stored in the analytics table. The limiter needs a creator IP while its events are active. Expired quota rows are pruned on the next successful creation. An idle database can retain old rows until then.

## Create and rate-limit atomically

1. Validate the body and destination. Select the client address supplied by the ASGI server.
2. Start `BEGIN IMMEDIATE` and then read the clock. SQLite serializes writes before a competing request can inspect the last quota slot.
3. Select the newest five events with `created_us > now - 60 seconds` for that client. If there are five, the wait is the oldest active event's expiry minus the current time. Round up to whole seconds and respond with 429.
4. Insert the code with a uniqueness conflict target. A custom collision becomes 409. A generated collision is retried with a fresh cryptographically random eight-character code. A bounded retry limit produces a temporary 503.
5. Append the quota event and commit both records together. If either write fails, both roll back. A quota rejection takes precedence over alias conflicts when the client is already full.

An event precisely 60 seconds old has expired. A rejected duplicate, invalid request or failed database transaction uses zero slots. Two app processes pointed at the same SQLite file share state. The creation lock is held only for database work. Busy connections wait up to five seconds and can return 503 with a one-second retry delay.

## Record visits and calculate insights

A redirect starts a short write transaction, checks the link, appends one visit, commits, and returns 302 with `Cache-Control: no-store`. A server-side visit is still counted if the destination site fails to load. A missing code raises 404 before insertion. The creation limiter is absent from this route. Heavy write contention can still affect availability.

A read transaction captures a consistent snapshot for the lifetime count, the ten newest visits and the seven-day chart. Daily aggregation uses integer UTC-day boundaries. The service returns all seven dates, including days with zero visits. The dashboard never estimates totals in the browser. A lifetime count scans that link's visit index. For very hot links, a later version could maintain rollups in the same write transaction and keep raw events for reconciliation.

## Key tradeoffs

- **SQLite and WAL.** A reviewer can run the project without provisioning a database. Readers can coexist with a writer. All writes still share the file's writer lock.
- **Per-IP identity.** A shared office gateway can group multiple users under one quota. The default launch ignores forwarded headers. An operator introducing a trusted proxy must configure the server's trusted upstreams and ensure the proxy overwrites the forwarded address. A port-forward is a local demo transport.
- **Access to insights.** An optional shared key protects stats. The dashboard prompts for it in memory and sends it in `X-Team-Key`. For a public multi-team product, add authenticated users, team ownership, and per-link authorization.
- **Public URL.** The service uses an explicitly configured origin to build shareable links, independent of request Host headers. Localhost is appropriate for a local demo. Set an externally reachable HTTPS origin before sharing with other machines.
- **Scaling.** Keep the example on one node with local, durable SQLite storage. To scale to multiple API replicas across nodes, move links, visits and limiter state to PostgreSQL and serialize quota decisions per IP inside a transaction. A database change alone does not solve the last-slot race.

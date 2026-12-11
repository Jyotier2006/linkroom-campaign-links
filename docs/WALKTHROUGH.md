# Demo and interview notes

## Four-minute recording

Keep the dashboard, API docs, source, and terminal ready. Use a fresh local database or the isolated demo command. A second browser tab is sufficient for opening a short link. The sample destination may be any ordinary HTTP(S) page.

| Time | Show | Explain |
| --- | --- | --- |
| 0:00–0:35 | Create a named campaign URL, then submit the same name again | The service preserves tracking parameters. A unique database key protects the alias. A duplicate returns 409 and uses no creation slot. |
| 0:35–1:15 | Open the link twice. Refresh stats. Show last opened, recent timestamps and daily bins. | A committed GET records one visit. Reading the stats page adds zero. The API returns a lifetime count and only the ten most recent timestamps. |
| 1:15–2:00 | Generate more links from the same IP until the sixth is denied. Show the HTTP wait and UI countdown. Open the original again. | The rolling window only applies to creation. The existing link redirects and its total advances from two to three. |
| 2:00–3:15 | Show the request handlers, `LinkService.create`, the transaction helper and the Python limiter. | Two concurrent clients on one IP can race for a remaining slot. The writer lock, commit and rollback handle it. Expiry uses a strict cutoff with a ceiling for retry seconds. |
| 3:15–4:15 | Run the tests, show the Docker quick start and single-replica Kubernetes config. | State survives process replacement on the same persistent store. Explain the local SQLite tradeoff and the shared database design you would use to scale. |

The included `python scripts/demo.py` runs the API sequence independently in under a minute on a typical local machine. Use it to rehearse responses. For an existing database, new creations during rehearsal count toward that IP's rolling quota. Wait for the server's reported time before recording a new take.

## Questions to practise

**Why use an immediate transaction?** The quota query and insert share one write transaction. A second writer waits, then reads the first writer's committed creation event. With four events and two simultaneous attempts, one succeeds and the other gets 429.

**Why store visits as individual rows?** The brief asks for both totals and recent timestamps. A single event table supplies both, so a stored counter cannot drift away from history. The tradeoff is the cost of counting a very hot link. Daily aggregates are a later optimization.

**Why a temporary redirect?** The application wants repeat GET visits to reach its tracking endpoint. A 302 with a no-store cache directive supports that goal. It counts requests arriving here, including automated previews. Browser history behavior and destination page completion are outside the measurement.

**What if the generator picks an existing code?** The database rejects the collision and the service retries with another random code. An explicit custom name collision gets a clear 409. Neither failed attempt creates a quota event.

**How did you test time without sleeping?** Each test can inject a clock. One test advances from one microsecond before expiry to exactly sixty seconds. The expected results change from a one-second retry to a successful creation.

**Why one Kubernetes replica?** SQLite coordinates local file access. One replica and a persistent volume keep local state clear across pod replacements. For a multi-node service, move to a shared relational store and protect the per-IP quota decision transactionally.

**What should an operator know about access?** Without a team key, anyone with a code can read its stats. A configured key limits analytics to people who know it. A multi-tenant service would need team identities, link ownership and individual authorization.

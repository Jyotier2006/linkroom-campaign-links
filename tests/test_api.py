"""Exercise the ASGI API, its real file database, and its concurrent request paths."""

import asyncio
import os
import sqlite3
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
from linkroom.config import Settings
from linkroom.database import connect
from linkroom.limiter import SECOND, WINDOW, client_key
from linkroom.main import create_app
from linkroom.service import MICROS_PER_DAY

DESTINATION = "https://example.org/sale?utm_source=instagram&tag=a%2Fb&tag=b#offer"
START = 1_794_960_000 * SECOND  # Midnight UTC.
IP = "192.0.2.10"
OTHER_IP = "192.0.2.11"


class LinkroomTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Debug-mode asyncio flags any step over 0.1 s, which a cold first setup can exceed.
        asyncio.get_running_loop().slow_callback_duration = 1
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.settings = Settings(Path(directory) / "app.db", "https://links.example")
        self.now = START
        self.app = await self.application()
        self.client = await self.client_for(self.app)

    async def application(self, *, settings=None, **options):
        app = create_app(settings or self.settings, clock=lambda: self.now, **options)
        await self.stack.enter_async_context(app.router.lifespan_context(app))
        return app

    async def client_for(self, app, ip=IP):
        transport = httpx.ASGITransport(app=app, client=(ip, 55000))
        return await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=transport, base_url="http://testserver", follow_redirects=False
            )
        )

    async def create(self, code=None, *, client=None, url=DESTINATION):
        payload = {"url": url}
        if code is not None:
            payload["custom_code"] = code
        return await (client or self.client).post("/api/links", json=payload)

    async def full_quota(self):
        for i in range(5):
            self.assertEqual((await self.create(f"link-{i}")).status_code, 201)

    async def test_generated_code_and_public_origin(self):
        first = await self.create()
        second = await self.create()
        self.assertEqual(first.status_code, 201)
        self.assertRegex(first.json()["code"], r"^[a-z0-9]{8}$")
        self.assertNotEqual(first.json()["code"], second.json()["code"])
        url = "https://links.example/r/" + first.json()["code"]
        self.assertEqual(first.headers["location"], url)
        self.assertEqual(first.json()["short_url"], url)

    async def test_custom_duplicate_preserves_destination_and_quota(self):
        await self.create("winter-sale")
        conflict = await self.create("winter-sale", url="https://example.net/")
        self.assertEqual(conflict.status_code, 409)
        redirect = await self.client.get("/r/winter-sale")
        self.assertEqual(redirect.headers["location"], DESTINATION)
        for i in range(4):
            self.assertEqual((await self.create(f"new-{i}")).status_code, 201)

    async def test_invalid_destinations_and_codes_do_not_consume_quota(self):
        for url in (
            "",
            "example.com",
            "ftp://example.org/a",
            "javascript:void(0)",
            "https:///path",
            "http://user:password@example.com/",
            "http://a:b",
            "https://a.test:65536",
            "https://a.test/a b",
            "https://a.test/\npath",
            "https://links.example/r/loop",  # The service's own public origin.
            "http://testserver/r/loop",  # The host this request arrived on.
        ):
            with self.subTest(url=url):
                self.assertEqual((await self.create(url=url)).status_code, 422)
        for code in ("a/b", "a b", "", "x" * 49, "café", "\u212a"):
            with self.subTest(code=code):
                self.assertEqual((await self.create(code)).status_code, 422)
        await self.full_quota()

    async def test_generated_collision_retries_and_exhaustion_rolls_back(self):
        await self.create("taken")
        sequence = iter(["taken", "unused"])
        app = await self.application(code_factory=sequence.__next__)
        retry_client = await self.client_for(app)
        self.assertEqual((await self.create(client=retry_client)).json()["code"], "unused")
        blocked = await self.client_for(await self.application(code_factory=lambda: "taken"))
        self.assertEqual((await self.create(client=blocked)).status_code, 503)
        with connect(self.settings.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM creation_events").fetchone()[0], 2)

    async def test_new_link_and_unknown_codes(self):
        await self.create("new")
        stats = (await self.client.get("/api/links/new/stats")).json()
        self.assertEqual(stats["total_clicks"], 0)
        self.assertIsNone(stats["last_accessed_at"])
        self.assertEqual(stats["recent_accesses"], [])
        self.assertEqual([d["clicks"] for d in stats["daily_clicks"]], [0] * 7)
        for path in ("/r/missing", "/api/links/missing/stats"):
            self.assertEqual((await self.client.get(path)).status_code, 404)
        with connect(self.settings.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)

    async def test_redirect_is_temporarily_uncached_and_preserves_query_fragment(self):
        await self.create("winter")
        response = await self.client.get("/r/winter")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], DESTINATION)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_international_host_redirect_and_original_url(self):
        address = "https://bücher.example/angebote?aktion=frühling"
        await self.create("book", url=address)
        location = (await self.client.get("/r/book")).headers["location"]
        self.assertIn("xn--bcher-kva.example", location)
        self.assertEqual(
            (await self.client.get("/api/links/book/stats")).json()["original_url"], address
        )

    async def test_recent_ten_newest_and_lifetime_count(self):
        await self.create("counts")
        for _ in range(13):
            self.now += SECOND
            await self.client.get("/r/counts")
        for _ in range(2):
            stats = (await self.client.get("/api/links/counts/stats")).json()
            times = stats["recent_accesses"]
            self.assertEqual(len(times), 10)
            self.assertEqual(times, sorted(times, reverse=True))
            self.assertEqual(stats["total_clicks"], 13)
            self.assertEqual(stats["last_accessed_at"], times[0])
            self.assertEqual(stats["daily_clicks"][-1]["clicks"], 13)

    async def test_seven_utc_dates_including_midnight_and_zero_days(self):
        await self.create("days")
        self.now = (self.now // MICROS_PER_DAY) * MICROS_PER_DAY
        await self.client.get("/r/days")
        self.now += MICROS_PER_DAY
        await self.client.get("/r/days")
        self.now += 6 * MICROS_PER_DAY - 1
        await self.client.get("/r/days")
        self.now += 1
        await self.client.get("/r/days")
        stats = (await self.client.get("/api/links/days/stats")).json()
        self.assertEqual(stats["total_clicks"], 4)
        self.assertEqual([day["clicks"] for day in stats["daily_clicks"]], [1, 0, 0, 0, 0, 1, 1])
        dates = [day["date"] for day in stats["daily_clicks"]]
        self.assertEqual(dates, sorted(set(dates)))

    async def test_sliding_window_rounds_up_and_expires_at_exact_boundary(self):
        for i in range(5):
            await self.create(f"a{i}")
            self.now += 5 * SECOND
        self.now = START + 45 * SECOND + 100
        denied = await self.create()
        self.assertEqual(denied.status_code, 429)
        self.assertEqual(denied.json()["retry_after_seconds"], 15)
        self.assertEqual(denied.headers["retry-after"], "15")
        self.now = START + WINDOW - 1
        self.assertEqual((await self.create()).headers["retry-after"], "1")
        self.now += 1
        self.assertEqual((await self.create()).status_code, 201)
        self.assertEqual((await self.create()).headers["retry-after"], "5")

    async def test_limit_is_per_ip_and_creation_only(self):
        await self.full_quota()
        denied = await self.create()
        self.assertEqual(denied.status_code, 429)
        self.assertEqual(denied.json()["limit"], "creations")
        self.assertEqual((await self.client.get("/r/link-0")).status_code, 302)
        self.assertEqual(
            (await self.client.get("/api/links/link-0/stats")).json()["total_clicks"], 1
        )
        other = await self.client_for(self.app, OTHER_IP)
        self.assertEqual((await self.create(client=other)).status_code, 201)

    async def test_two_connections_compete_for_one_remaining_slot(self):
        for i in range(4):
            await self.create(f"existing-{i}")
        peer = await self.client_for(await self.application())
        responses = await asyncio.gather(self.create("first"), self.create("second", client=peer))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 429])
        with connect(self.settings.database) as db:
            for table in ("links", "creation_events"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 5)

    async def test_simultaneous_custom_code_and_visits(self):
        peer = await self.client_for(await self.application(), OTHER_IP)
        responses = await asyncio.gather(self.create("shared"), self.create("shared", client=peer))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        visits = await asyncio.gather(*(peer.get("/r/shared") for _ in range(8)))
        self.assertTrue(all(r.status_code == 302 for r in visits))
        self.assertEqual((await peer.get("/api/links/shared/stats")).json()["total_clicks"], 8)

    async def test_rollback_when_quota_write_fails(self):
        with connect(self.settings.database) as db:
            db.execute("""CREATE TRIGGER forced_error BEFORE INSERT ON creation_events
                         BEGIN SELECT RAISE(ABORT, 'simulated storage failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            await self.create("rollback")
        with connect(self.settings.database) as db:
            for table in ("links", "creation_events", "creation_attempts"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    async def test_state_survives_a_new_application_instance(self):
        await self.full_quota()
        await self.client.get("/r/link-1")
        reopened = await self.client_for(await self.application())
        self.assertEqual((await self.create(client=reopened)).status_code, 429)
        self.assertEqual((await reopened.get("/api/links/link-1/stats")).json()["total_clicks"], 1)

    async def test_optional_team_key_guards_only_stats(self):
        secured = Settings(
            self.settings.database, self.settings.public_base_url, team_key="demo-test-key"
        )
        client = await self.client_for(await self.application(settings=secured))
        self.assertEqual((await self.create("private", client=client)).status_code, 201)
        self.assertEqual((await client.get("/r/private")).status_code, 302)
        path = "/api/links/private/stats"
        for headers in ({}, {"X-Team-Key": "wrong"}):
            self.assertEqual((await client.get(path, headers=headers)).status_code, 401)
        self.assertEqual(
            (await client.get(path, headers={"X-Team-Key": "demo-test-key"})).status_code, 200
        )

    async def test_health_dashboard_and_local_docs(self):
        for path in (
            "/health/live",
            "/health/ready",
            "/",
            "/assets/app.js",
            "/docs",
            "/openapi.json",
            "/swagger-assets/swagger-ui.css",
        ):
            with self.subTest(path=path):
                self.assertEqual((await self.client.get(path)).status_code, 200)
        schema = (await self.client.get("/openapi.json")).json()
        self.assertIn("429", schema["paths"]["/api/links"]["post"]["responses"])

    async def test_expired_events_are_cleaned_on_next_creation(self):
        await self.full_quota()
        self.now += WINDOW
        self.assertEqual((await self.create("later")).status_code, 201)
        with connect(self.settings.database) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM creation_events").fetchone()[0], 1)

    def test_base_url_must_be_an_origin(self):
        for value in (
            "localhost:8000",
            "https://user:p@site.example",
            "https://example.org/app",
            "https://example.org/?id=1",
            "https://example.org/#hash",
            "http://xn--a.example",  # Not valid punycode.
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Settings(public_base_url=value)
        with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://example.org/"}):
            self.assertEqual(Settings.from_env().public_base_url, "https://example.org")
        for value, origin in (
            ("https://Bücher.example:443/", "https://xn--bcher-kva.example"),
            ("http://测试.example:8000", "http://xn--0zwm56d.example:8000"),
            ("https://links.example?", "https://links.example"),
            ("https://links.example/#", "https://links.example"),
            ("http://links.example:80/?", "http://links.example"),
            ("http://[::1]:8000", "http://[::1]:8000"),
        ):
            with self.subTest(value=value):
                self.assertEqual(Settings(public_base_url=value).public_base_url, origin)

    async def test_codes_are_case_insensitive(self):
        created = await self.create("Winter-Sale")
        self.assertEqual(created.json()["code"], "winter-sale")
        self.assertEqual(created.json()["short_url"], "https://links.example/r/winter-sale")
        self.assertEqual((await self.client.get("/r/WINTER-SALE")).status_code, 302)
        stats = (await self.client.get("/api/links/Winter-Sale/stats")).json()
        self.assertEqual((stats["code"], stats["total_clicks"]), ("winter-sale", 1))
        self.assertEqual((await self.create("WINTER-sale")).status_code, 409)
        schema = (await self.client.get("/openapi.json")).json()
        field = schema["components"]["schemas"]["CreateLink"]["properties"]["custom_code"]
        advertised = next(option["pattern"] for option in field["anyOf"] if "pattern" in option)
        self.assertRegex("Winter-Sale", advertised)  # The published schema accepts it too.

    async def test_head_returns_redirect_without_counting_a_visit(self):
        await self.create("checked")
        response = await self.client.head("/r/Checked")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["location"], DESTINATION)
        self.assertEqual((await self.client.head("/r/missing")).status_code, 404)
        stats = (await self.client.get("/api/links/checked/stats")).json()
        self.assertEqual(stats["total_clicks"], 0)

    async def test_links_cannot_point_back_to_the_service(self):
        local = Settings(self.settings.database, "http://localhost:8000")
        client = await self.client_for(await self.application(settings=local))
        for url in (
            "http://localhost:8000/r/loop",
            "https://LOCALHOST.:8000/r/loop",
            "http://127.0.0.1:8000/r/loop",
            "http://[::1]:8000/r/loop",
            "http://0.0.0.0:8000/r/loop",
            "http://app.localhost:8000/r/loop",
            "http://0x7f.0.0.1:8000/r/loop",  # 127.0.0.1 written in hex.
            "http://2130706433:8000/r/loop",  # 127.0.0.1 as one decimal number.
            "http://localhost:8000/%72/loop",  # %72 is r.
            "http://localhost:8000/docs/../r/loop",
            "http://localhost:8000//r/loop",
            "http://localhost:8000/r/loop/",
        ):
            with self.subTest(url=url):
                response = await self.create(url=url, client=client)
                self.assertEqual(response.status_code, 422)
                self.assertIn("cannot point back", response.json()["detail"])
        # Other pages on the same host can't loop, so they are allowed.
        for url in ("http://localhost:8000/docs", "http://localhost:8000/?code=winter"):
            with self.subTest(url=url):
                self.assertEqual((await self.create(url=url, client=client)).status_code, 201)
        # Another port is another site, and standard ports on the public host are one site.
        other_port = await self.create(url="http://localhost:3000/r/x", client=client)
        self.assertEqual(other_port.status_code, 201)
        self.assertEqual((await self.create(url="http://links.example/r/x")).status_code, 422)
        self.assertEqual((await self.create(url="https://links.example.org/r/x")).status_code, 201)

    async def test_failed_attempts_have_their_own_limit(self):
        self.assertEqual((await self.create("taken")).status_code, 201)
        for _ in range(29):
            self.assertEqual((await self.create("taken")).status_code, 409)
        denied = await self.create("taken")
        self.assertEqual(denied.status_code, 429)
        self.assertEqual(denied.json()["limit"], "attempts")
        self.assertEqual(denied.headers["retry-after"], "60")
        self.assertEqual((await self.client.get("/r/taken")).status_code, 302)
        other = await self.client_for(self.app, OTHER_IP)
        self.assertEqual((await self.create("taken", client=other)).status_code, 409)
        self.now += WINDOW
        self.assertEqual((await self.create("free")).status_code, 201)

    async def test_ipv6_clients_share_a_64_block(self):
        first = await self.client_for(self.app, "2001:db8::1")
        for i in range(5):
            self.assertEqual((await self.create(f"v6-{i}", client=first)).status_code, 201)
        neighbour = await self.client_for(self.app, "2001:db8::ffff:1")
        self.assertEqual((await self.create(client=neighbour)).status_code, 429)
        elsewhere = await self.client_for(self.app, "2001:db8:0:1::1")
        self.assertEqual((await self.create(client=elsewhere)).status_code, 201)

    def test_client_keys(self):
        self.assertEqual(client_key("192.0.2.1"), "192.0.2.1")
        self.assertEqual(client_key("::ffff:192.0.2.1"), "192.0.2.1")
        self.assertEqual(client_key("2001:db8::abcd:1"), "2001:db8::/64")
        self.assertEqual(client_key("testclient"), "testclient")

    async def test_international_public_origin_creates_valid_links(self):
        idn = Settings(self.settings.database, "http://测试.example")
        client = await self.client_for(await self.application(settings=idn))
        created = await self.create("idn", client=client)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.headers["location"], "http://xn--0zwm56d.example/r/idn")
        self.assertEqual(created.json()["short_url"], created.headers["location"])
        for url in ("http://测试.example/r/idn", "http://XN--0ZWM56D.example/r/idn"):
            with self.subTest(url=url):
                self.assertEqual((await self.create(url=url, client=client)).status_code, 422)

    async def test_connections_are_reused(self):
        await self.create("reused")
        for _ in range(20):
            self.assertEqual((await self.client.head("/r/reused")).status_code, 302)
        self.assertEqual(len(self.app.state.database._opened), 1)

    async def test_waiting_for_a_write_turn_is_bounded(self):
        database = self.app.state.database
        database.busy_timeout = 0.05
        with database.transaction(write=True):  # Hold the writer's turn from the test.
            blocked = await self.create("blocked")
        self.assertEqual(blocked.status_code, 503)
        self.assertEqual(blocked.headers["retry-after"], "1")
        self.assertEqual((await self.create("blocked")).status_code, 201)

    async def test_short_links_open_for_every_spelling_of_the_origin(self):
        spellings = ("http://testserver/", "http://testserver?", "http://testserver#")
        for i, base in enumerate(spellings):
            with self.subTest(base=base):
                client = await self.client_for(
                    await self.application(settings=Settings(self.settings.database, base))
                )
                created = await self.create(f"origin-{i}", client=client)
                self.assertEqual(created.json()["short_url"], f"http://testserver/r/origin-{i}")
                opened = await client.get(created.json()["short_url"])
                self.assertEqual(opened.status_code, 302)
                self.assertEqual(opened.headers["location"], DESTINATION)

"""Run a repeatable live HTTP walkthrough. With no arguments it owns a temporary server."""

import argparse
import http.client
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


class Api:
    def __init__(self, base: str):
        self.base = urlsplit(base)
        if (
            self.base.scheme not in {"http", "https"}
            or not self.base.hostname
            or self.base.path.strip("/")
        ):
            raise ValueError("Pass an HTTP(S) origin without a path.")

    def request(self, method: str, path: str, payload=None):
        connection = (
            http.client.HTTPSConnection
            if self.base.scheme == "https"
            else http.client.HTTPConnection
        )
        client = connection(self.base.hostname, self.base.port, timeout=10)
        headers = {}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if path.endswith("/stats") and os.getenv("TEAM_API_KEY"):
            headers["X-Team-Key"] = os.environ["TEAM_API_KEY"]
        try:
            client.request(
                method, path, json.dumps(payload).encode() if payload is not None else None, headers
            )
            response = client.getresponse()
            raw = response.read()
            result = (
                json.loads(raw) if raw and "json" in response.getheader("content-type", "") else {}
            )
            return response.status, {k.lower(): v for k, v in response.getheaders()}, result
        finally:
            client.close()


@contextmanager
def local_demo_server():
    # Late imports allow the remote walkthrough to run with the standard library alone.
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from linkroom.config import Settings
    from linkroom.main import create_app

    with (
        tempfile.TemporaryDirectory(prefix="linkroom-demo-") as directory,
        socket.socket() as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        app = create_app(Settings(Path(directory) / "demo.db", base, os.getenv("TEAM_API_KEY", "")))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", proxy_headers=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                if not thread.is_alive():
                    raise RuntimeError("Demo server exited during startup.")
                time.sleep(0.05)
            else:
                raise RuntimeError("Demo server did not become ready.")
            yield base
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def expect(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def walkthrough(api: Api) -> dict:
    code = "demo-" + secrets.token_hex(4)
    url = "https://example.org/offers?utm_source=instagram&campaign=winter"
    payload = {"url": url, "custom_code": code}

    def step(method, path, expected, payload=None):
        status, headers, body = api.request(method, path, payload)
        print(f"{method:4} {path:<39} {status}", flush=True)
        allowed = expected if isinstance(expected, tuple) else (expected,)
        expect(status in allowed, f"Expected {expected}, received {status}: {body}")
        return status, headers, body

    print("Create a custom link and reject the duplicate.")
    status, headers, _ = step("POST", "/api/links", (201, 429), payload)
    if status == 429:
        raise RuntimeError(
            "This IP created five links in the last minute. "
            f"Run the walkthrough again in {headers['retry-after']} seconds."
        )
    status, _, _ = step("POST", "/api/links", (409, 429), {"url": url, "custom_code": code.upper()})
    if status == 429:
        print("     The quota is already full, so the limit applies before the name check.")
    print("Reject a link that points back to this service.")
    step("POST", "/api/links", 422, {"url": f"{api.base.geturl()}/r/{code}"})
    print("Check the link with HEAD (not counted), then open it twice in any letter case.")
    step("HEAD", f"/r/{code.upper()}", 302)
    for path in (f"/r/{code}", f"/r/{code.upper()}"):
        _, headers, _ = step("GET", path, 302)
        expect(headers["location"] == url, "The destination changed.")
    _, _, before = step("GET", f"/api/links/{code}/stats", 200)
    expect(before["total_clicks"] == 2, "Expected two visits.")
    print("Total clicks: 2. Create generated links until this IP's quota runs out.")
    for _ in range(5):  # The custom link already used one of the five slots.
        status, headers, body = step("POST", "/api/links", (201, 429), {"url": url})
        if status == 429:
            break
        print("     Generated:", body["code"])
    expect(status == 429, "Six links were created within one minute.")
    wait = int(headers["retry-after"])
    expect(1 <= wait <= 60 and wait == body["retry_after_seconds"], "Invalid retry timing.")
    print(f"Retry-After: {wait}s. Open the existing link while creation is blocked.")
    step("GET", f"/r/{code}", 302)
    _, _, after = step("GET", f"/api/links/{code}/stats", 200)
    expect(
        after["total_clicks"] == 3 and len(after["recent_accesses"]) == 3, "Expected three visits."
    )
    step("GET", "/r/missing-" + secrets.token_hex(8), 404)
    print("PASS · quota enforced, redirects available, 3 visits recorded.")
    return {"code": code, "original_url": url, "total_clicks": 3}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", help="Use a running app, e.g. http://127.0.0.1:8000.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--receipt", type=Path, help="Save the expected persisted state as JSON.")
    group.add_argument(
        "--verify", type=Path, help="Read-only check of a prior receipt after restart."
    )
    args = parser.parse_args()
    if args.verify and not args.base_url:
        parser.error("--verify requires --base-url for the original server.")
    with nullcontext(args.base_url) if args.base_url else local_demo_server() as base:
        api = Api(base)
        if args.verify:
            old = json.loads(args.verify.read_text())
            status, _, stats = api.request("GET", f"/api/links/{old['code']}/stats")
            expect(
                status == 200 and all(stats.get(k) == v for k, v in old.items()),
                "Persistence check failed.",
            )
            print("PASS · original destination and click count survived replacement.")
        else:
            receipt = walkthrough(api)
            if args.receipt:
                args.receipt.write_text(json.dumps(receipt) + "\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"Demo failed: {error}")

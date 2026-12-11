"""Optional real-browser checks. Run directly after installing Playwright Chromium."""

import os
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.demo import Api, local_demo_server


class Landing(BaseHTTPRequestHandler):
    """A stand-in campaign page. Short links may not point back to Linkroom itself."""

    def do_GET(self):
        body = b"<!doctype html><title>Campaign landing page</title><h1>Winter sale</h1>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@contextmanager
def landing_page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Landing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def exercise(browser, origin: str, landing: str, *, width: int, height: int):
    errors = []
    destination = landing + "/winter?utm_source=browser"
    with browser.new_context(viewport={"width": width, "height": height}) as context:
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(origin)
        expect(page).to_have_title("Linkroom · Campaign links")
        expect(page.get_by_role("heading", name="Choose a link")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_label("Destination URL").fill(origin + "/r/loop")
        page.get_by_label("Custom code").fill("loop")
        page.get_by_role("button", name="Create link").click()
        expect(page.locator("#create-message")).to_contain_text("cannot point back")
        page.get_by_label("Destination URL").fill(destination)
        page.get_by_label("Custom code").fill("Browser-Demo")
        page.get_by_role("button", name="Create link").click()
        if os.getenv("TEAM_API_KEY"):
            page.get_by_label("Team key").fill(os.environ["TEAM_API_KEY"])
            page.get_by_role("button", name="Unlock").click()
        expect(page.locator("#selected-code")).to_have_text("browser-demo")
        expect(page.locator("#total")).to_have_text("0")
        with page.expect_popup() as popup:
            page.get_by_role("link", name="Open").click()
        popup.value.wait_for_url("**/winter?utm_source=browser")
        popup.value.close()
        page.get_by_role("button", name="Refresh stats").click()
        expect(page.locator("#total")).to_have_text("1")
        page.get_by_role("button", name="Create link").click()
        expect(page.locator("#create-message")).to_contain_text("already in use")
        for i in range(4):
            assert (
                Api(origin).request(
                    "POST", "/api/links", {"url": destination, "custom_code": f"fill-{i}"}
                )[0]
                == 201
            )
        page.get_by_label("Custom code").fill("sixth")
        page.get_by_role("button", name="Create link").click()
        expect(page.locator("#create-button")).to_be_disabled()
        expect(page.locator("#create-button")).to_contain_text("Try again")
        expect(page.locator("#create-message")).to_contain_text("Existing links keep working")
        with page.expect_popup() as popup:
            page.get_by_role("link", name="Open").click()
        popup.value.wait_for_url("**/winter?utm_source=browser")
        popup.value.close()
        page.get_by_role("button", name="Refresh stats").click()
        expect(page.locator("#total")).to_have_text("2")
        expect(page.locator("#visit-list li")).to_have_count(2)
        expect(page.locator("#chart-values li")).to_have_count(7)
        page.get_by_label("Short code to look up").fill("unknown")
        page.get_by_role("button", name="Look up").click()
        expect(page.locator("#stats-message")).to_contain_text("No link was found")
        page.goto(origin + "/docs")
        expect(page.locator(".swagger-ui .info h2")).to_contain_text("Linkroom API")
        assert not errors, errors
    print(f"PASS · {width}×{height} create, self-link, redirect, duplicate, quota, insights, docs")


if __name__ == "__main__":
    with sync_playwright() as playwright, landing_page() as landing:
        browser = playwright.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE"))
        try:
            for viewport in ({"width": 1536, "height": 1024}, {"width": 390, "height": 844}):
                with local_demo_server() as base:
                    exercise(browser, base, landing, **viewport)
        finally:
            browser.close()

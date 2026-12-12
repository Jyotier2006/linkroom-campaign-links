"""HTTP adapter and application composition. Business rules live in service and limiter."""

import hmac
import sqlite3
from collections.abc import Callable
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .database import Database, connect, initialize
from .errors import CodeGenerationBusy, CodeTaken, CreationLimited, LinkMissing
from .models import (
    WEB_URL,
    CreatedLink,
    CreateLink,
    LinkStats,
    loops_back,
    normalize_code,
    site_key,
)
from .service import LinkService, now_us, random_code

ASSETS = Path(__file__).with_name("static")
NO_STORE = {"Cache-Control": "no-store"}
TEAM_KEY = APIKeyHeader(
    name="X-Team-Key",
    auto_error=False,
    description="For insights if the operator has enabled a team key.",
)


def problem(status: int, detail: str, *, wait: int | None = None, **fields) -> JSONResponse:
    body = {"detail": detail, **fields}
    headers = dict(NO_STORE)
    if wait is not None:
        body["retry_after_seconds"] = wait
        headers["Retry-After"] = str(wait)
    return JSONResponse(body, status_code=status, headers=headers)


def create_app(
    settings: Settings | None = None,
    *,
    clock: Callable[[], int] = now_us,
    code_factory: Callable[[], str] = random_code,
) -> FastAPI:
    settings = settings or Settings.from_env()
    database = Database(settings.database)
    links = LinkService(database, clock, code_factory)
    public_site = site_key(settings.public_base_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        initialize(settings.database)
        try:
            yield
        finally:
            database.close()

    app = FastAPI(
        title="Linkroom API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        description="Campaign short links and UTC visit analytics.",
    )
    app.state.database = database  # For tests and diagnostics.
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")
    swagger_files = files("swagger_ui").joinpath("static")
    app.mount("/swagger-assets", StaticFiles(directory=str(swagger_files)), name="swagger-assets")

    @app.exception_handler(LinkMissing)
    async def missing_handler(request: Request, error: LinkMissing):
        return problem(404, "No link was found for that code.")

    @app.exception_handler(CodeTaken)
    async def conflict_handler(request: Request, error: CodeTaken):
        return problem(409, "That custom code is already in use.")

    @app.exception_handler(CreationLimited)
    async def limit_handler(request: Request, error: CreationLimited):
        return problem(429, str(error), wait=error.retry_after, limit=error.limit)

    @app.exception_handler(CodeGenerationBusy)
    async def generation_handler(request: Request, error: CodeGenerationBusy):
        return problem(503, "Could not allocate a unique code. Please retry.", wait=1)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request: Request, error: sqlite3.OperationalError):
        code = getattr(error, "sqlite_errorcode", 0) or 0
        if code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return problem(503, "The database is busy. Please retry.", wait=1)
        raise error

    def with_short_url(record: dict) -> dict:
        return {**record, "short_url": f"{settings.public_base_url}/r/{record['code']}"}

    def redirect_to(destination: str) -> RedirectResponse:
        # Normalize international hostnames for the outgoing Location header only.
        if not destination.isascii():
            destination = str(WEB_URL.validate_python(destination))
        return RedirectResponse(destination, status_code=302, headers=NO_STORE)

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(ASSETS / "index.html", headers=NO_STORE)

    @app.get("/docs", include_in_schema=False)
    def developer_docs():
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="Linkroom · API docs",
            swagger_js_url="/swagger-assets/swagger-ui-bundle.js",
            swagger_css_url="/swagger-assets/swagger-ui.css",
            swagger_favicon_url="/assets/mark.svg",
            swagger_ui_parameters={"defaultModelsExpandDepth": -1, "validatorUrl": None},
        )

    @app.post(
        "/api/links",
        status_code=201,
        response_model=CreatedLink,
        tags=["Links"],
        responses={
            409: {"description": "Custom code already used"},
            422: {"description": "Invalid input, or a link to another short link here"},
            429: {"description": "Creation or attempt quota used up. See Retry-After."},
            503: {"description": "Temporary storage or code-allocation failure"},
        },
    )
    def create_link(payload: CreateLink, request: Request, response: Response):
        """Create a custom or generated code. Codes are case-insensitive and stored in lowercase.

        Each client may create 5 links and make 30 attempts (including duplicates) per minute.
        """
        if request.client is None:
            return problem(503, "Client address unavailable.")
        # A link to another short link here would loop forever, counting a click on every hop.
        # Other pages on this host, such as /docs, are fine.
        if loops_back(payload.url, {public_site, site_key(str(request.base_url))}):
            return problem(422, "A short link cannot point back to a Linkroom short link.")
        record = with_short_url(links.create(payload.url, payload.custom_code, request.client.host))
        response.headers["Location"] = record["short_url"]
        response.headers.update(NO_STORE)
        return record

    @app.get(
        "/r/{code}",
        tags=["Links"],
        status_code=302,
        response_class=RedirectResponse,
        responses={
            302: {"description": "Recorded visit and redirect to the destination"},
            404: {"description": "Unknown code"},
        },
    )
    def open_link(code: str):
        """Record one GET visit, then redirect. Visits have no creation quota."""
        return redirect_to(links.open(normalize_code(code)))

    @app.head(
        "/r/{code}",
        tags=["Links"],
        status_code=302,
        response_class=RedirectResponse,
        responses={
            302: {"description": "The redirect a GET would return. No visit is recorded."},
            404: {"description": "Unknown code"},
        },
    )
    def check_link(code: str):
        """Answer link checkers and previews with the redirect, without counting a visit."""
        return redirect_to(links.peek(normalize_code(code)))

    @app.get(
        "/api/links/{code}/stats",
        response_model=LinkStats,
        tags=["Insights"],
        responses={
            401: {"description": "A configured team key is required"},
            404: {"description": "Unknown code"},
        },
    )
    def get_stats(code: str, response: Response, supplied_key: str | None = Depends(TEAM_KEY)):
        """Return lifetime clicks, ten latest visits, and seven UTC calendar days."""
        if settings.team_key and not hmac.compare_digest(
            (supplied_key or "").encode(), settings.team_key.encode()
        ):
            return problem(401, "Enter the team key to view insights.")
        response.headers.update(NO_STORE)
        return with_short_url(links.stats(normalize_code(code)))

    @app.get("/health/live", tags=["Health"])
    def live():
        return {"status": "ok"}

    @app.get(
        "/health/ready", tags=["Health"], responses={503: {"description": "Storage unavailable"}}
    )
    def ready():
        try:
            with connect(settings.database) as db:
                db.execute("SELECT code FROM links LIMIT 1").fetchone()
        except sqlite3.Error:
            return problem(503, "Storage is unavailable.")
        return {"status": "ready"}

    return app


app = create_app()

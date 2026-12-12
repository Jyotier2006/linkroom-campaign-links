"""Runtime configuration shared by the CLI, container, and tests."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .models import WEB_URL

ORIGIN_HELP = "PUBLIC_BASE_URL must be an HTTP(S) origin, such as http://localhost:8000"
DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True)
class Settings:
    database: Path = Path("data/linkroom.sqlite3")
    public_base_url: str = "http://localhost:8000"
    team_key: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        url = urlsplit(self.public_base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path.strip("/")
        ):
            raise ValueError(ORIGIN_HELP)
        try:
            _ = url.port  # Reject malformed ports at startup.
            parsed = WEB_URL.validate_python(self.public_base_url)
        except ValueError:
            raise ValueError(ORIGIN_HELP) from None
        # Rebuild the origin from its parts, so nothing else, not even a bare "?" or "#", can
        # reach a short link. Location headers must be ASCII, so the host is in the punycode
        # form browsers use: bücher.example becomes xn--bcher-kva.example.
        origin = f"{parsed.scheme}://{parsed.host}"
        if parsed.port != DEFAULT_PORTS[parsed.scheme]:
            origin += f":{parsed.port}"
        object.__setattr__(self, "public_base_url", origin)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database=Path(os.environ.get("DATABASE_PATH", "data/linkroom.sqlite3")),
            public_base_url=os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000"),
            team_key=os.environ.get("TEAM_API_KEY", ""),
        )

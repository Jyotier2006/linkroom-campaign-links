"""Runtime configuration shared by the CLI, container, and tests."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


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
            raise ValueError(
                "PUBLIC_BASE_URL must be an HTTP(S) origin, such as http://localhost:8000"
            )
        _ = url.port  # Reject malformed ports at startup.
        object.__setattr__(self, "public_base_url", self.public_base_url.rstrip("/"))

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database=Path(os.environ.get("DATABASE_PATH", "data/linkroom.sqlite3")),
            public_base_url=os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000"),
            team_key=os.environ.get("TEAM_API_KEY", ""),
        )

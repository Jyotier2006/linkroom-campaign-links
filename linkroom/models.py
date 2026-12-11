"""The public API contract. Preserve the submitted campaign URL for analytics."""

from typing import Annotated
from urllib.parse import urlsplit

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
)

Code = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,48}$", min_length=1, max_length=48)]
WEB_URL = TypeAdapter(AnyHttpUrl)


def normalize_code(value: str) -> str:
    """Codes are case-insensitive. Only ASCII is folded, so no other text can become a code."""
    return value.lower() if value.isascii() else value


class CreateLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(
        min_length=1, max_length=4096, examples=["https://example.org/sale?utm_source=email"]
    )
    custom_code: Code | None = Field(default=None, examples=["winter-sale"])

    @field_validator("custom_code", mode="before")
    @classmethod
    def lowercase_code(cls, value: object) -> object:
        return normalize_code(value) if isinstance(value, str) else value

    @field_validator("url")
    @classmethod
    def web_destination(cls, value: str) -> str:
        if (
            any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
            or "\\" in value
        ):
            raise ValueError("Use an absolute HTTP or HTTPS URL without spaces or backslashes.")
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Use an absolute URL beginning with http:// or https://.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("Remove embedded credentials from the URL.")
        _ = parsed.port
        WEB_URL.validate_python(value)
        return value


class CreatedLink(BaseModel):
    code: str
    short_url: str
    original_url: str
    created_at: str


class DailyClicks(BaseModel):
    date: str
    clicks: int


class LinkStats(CreatedLink):
    total_clicks: int
    last_accessed_at: str | None
    recent_accesses: list[str]
    daily_clicks: list[DailyClicks]

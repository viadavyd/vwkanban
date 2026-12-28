from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

_DEFAULT_PORTS = {"http": 80, "https": 443}


class Settings(BaseSettings):
    """App settings, read from the environment (compose passes `.env`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    public_url: str = "http://localhost"
    postgres_user: str = "vwkanban"
    postgres_password: str = ""
    postgres_db: str = "vwkanban"
    postgres_host: str = "db"
    postgres_port: int = 5432
    # Full URL override, e.g. for tests and local dev.
    database_url_override: str | None = Field(default=None, alias="DATABASE_URL")

    allow_signup: bool = False
    # First admin, created on start when the users table is empty.
    admin_username: str | None = None
    admin_password: str | None = None
    # Override only; by default the cookie's Secure flag follows PUBLIC_URL's scheme.
    cookie_secure: bool | None = None

    @field_validator("public_url")
    @classmethod
    def _public_url(cls, v: str) -> str:
        """Refused at start: with no origin to compare to, the CSRF check would let through
        any `Origin` that doesn't parse, `null` included."""
        if not normalize_origin(v).startswith(("http://", "https://")):
            raise ValueError("must be the address people open, like https://kanban.example.com")
        return v

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        return URL.create(  # escapes `@ : / %` in the password
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return urlsplit(self.public_url).scheme.lower() == "https"

    @property
    def public_origin(self) -> str:
        return normalize_origin(self.public_url)


def normalize_origin(url: str) -> str:
    """`scheme://host[:port]`, lowercased, default port dropped. '' if unparseable."""
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if not scheme or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS.get(scheme):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


@lru_cache
def get_settings() -> Settings:
    return Settings()

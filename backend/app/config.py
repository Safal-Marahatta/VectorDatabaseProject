"""Application settings, read from environment variables and the repo-root .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed configuration. Real environment variables take priority over .env."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str
    test_database_url: str | None = None
    model_name: str = "ViT-B-32"
    model_pretrained: str = "openai"
    embed_dim: int = 512
    model_id: int = 1
    media_root: Path = REPO_ROOT / "media"
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings object."""
    return Settings()

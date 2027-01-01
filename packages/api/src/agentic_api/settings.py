from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables."""

    # An empty variable (compose passes `${X:-}`) means unset.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_ignore_empty=True, validate_by_name=True
    )

    database_url: str = "postgresql+asyncpg://agentic:agentic@localhost:5432/agentic"
    redis_url: str = "redis://localhost:6379/0"
    readiness_timeout_s: float = 2.0
    # A run queued with no worker holding it for this long is stalled (`queue_stalled_at`); the
    # workers read the same variable to announce it again (12.1).
    queue_stale_s: float = Field(default=60.0, gt=0)
    # Browser origins allowed to call the API (the web app). Env: a JSON list.
    cors_origins: list[str] = ["http://localhost:3000"]
    # The master key that encrypts stored secrets (a 32-byte file). Unset, keys cannot be
    # stored.
    master_key_file: Path | None = None
    # The platform's GitHub App. With no id or slug, the GitHub endpoints answer 503.
    github_app_id: int | None = None
    github_app_slug: str | None = None
    github_app_private_key_file: Path | None = None
    # The secret the GitHub App signs its webhook deliveries with (7.6). Unset,
    # `POST /github/webhooks` answers 503.
    github_webhook_secret: SecretStr | None = None
    # The deployment's Atlassian OAuth 2.0 (3LO) app, for Jira (7.1). Its callback URL is
    # `<API_BASE_URL>/jira/callback`. With no client id, the Jira endpoints answer 503.
    atlassian_client_id: str | None = None
    atlassian_client_secret_file: Path | None = None
    # The deployment's OAuth app for personal GitHub connections, for Copilot (8.2): a GitHub
    # OAuth app or a GitHub App's user-token flow. Its callback URL is
    # `<API_BASE_URL>/github-user/callback`. With no client id, those endpoints answer 503.
    # `github_user_scopes` is space separated.
    github_user_client_id: str | None = None
    github_user_client_secret_file: Path | None = None
    github_user_scopes: str = ""
    # Where the web app is served: GitHub's install redirect sends the browser back there.
    web_base_url: str = "http://localhost:3000"
    # Where the browser reaches this API; the fake GitHub install flow redirects back to it.
    api_base_url: str = "http://localhost:8000"
    # Where Jira posts webhook deliveries (7.3): `<this>/jira/webhooks`; unset, `api_base_url`.
    # Jira must reach it from the internet (a tunnel in development).
    jira_webhook_base_url: str | None = None
    # `production` refuses the fakes (`claude_key_check`, `github`, `jira`) (env `AGENTIC_ENV`).
    env: Literal["development", "production"] = Field(
        default="development", validation_alias="agentic_env"
    )
    # How a Claude key is checked before it is stored: one call to Anthropic, or (`fake`, for
    # dev and e2e tests) by its prefix, `sk-ant-test-`.
    claude_key_check: Literal["anthropic", "fake"] = "anthropic"
    # `fake` stands in a local GitHub App for dev and e2e tests (env `AGENTIC_GITHUB`).
    github: Literal["app", "fake"] = Field(default="app", validation_alias="agentic_github")
    # `fake` stands in a local Atlassian for dev and e2e tests (env `AGENTIC_JIRA`).
    jira: Literal["app", "fake"] = Field(default="app", validation_alias="agentic_jira")
    # The folder of the built-in templates' recording histories (17.4),
    # `<evals_dir>/<template>/history.json` (env `EVALS_DIR`, set in the image). By default the
    # checkout's `evals/`.
    evals_dir: Path = Path(__file__).resolve().parents[4] / "evals"
    # Where the fake GitHub App keeps its bare repos (the worker's `SANDBOX_LOCAL_ROOT`), so the
    # API sees the repos it creates. Unset, it knows only its fixed repos.
    fake_github_root: Path | None = None

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agentic_api.architect.routes import router as architect_router
from agentic_api.architect.routes import threads_router as architect_threads_router
from agentic_api.custom_tools.explorer import ExplorerRegistry
from agentic_api.custom_tools.explorer_routes import router as explorer_router
from agentic_api.custom_tools.models import (
    ExplorerClosedFrame,
    ExplorerExchangeFrame,
    ExplorerNotificationFrame,
    ExplorerStreamFrame,
)
from agentic_api.custom_tools.routes import connections_router as tool_connections_router
from agentic_api.custom_tools.routes import router as tools_router
from agentic_api.definitions.routes import router as definitions_router
from agentic_api.edit_share import router as edit_share_router
from agentic_api.evals.routes import router as evals_router
from agentic_api.github.routes import router as github_router
from agentic_api.github.webhooks import router as github_webhooks_router
from agentic_api.github_user.routes import router as github_user_router
from agentic_api.health import router as health_router
from agentic_api.jira.fields import router as jira_fields_router
from agentic_api.jira.routes import router as jira_router
from agentic_api.jira.triggers import router as jira_triggers_router
from agentic_api.jira.webhooks import router as jira_webhooks_router
from agentic_api.node_types.routes import router as node_types_router
from agentic_api.prompts.capture import router as prompt_captures_router
from agentic_api.prompts.routes import router as prompts_router
from agentic_api.runs.listener import RunEventListener
from agentic_api.runs.questions import router as questions_router
from agentic_api.runs.questions import spend_router as question_spend_router
from agentic_api.runs.routes import router as runs_router
from agentic_api.settings import Settings
from agentic_api.skills.routes import router as skills_router
from agentic_api.templates.routes import router as templates_router
from agentic_api.templates.routes import workspace_templates_router
from agentic_api.workflows.evaluation_routes import router as evaluations_router
from agentic_api.workflows.routes import router as workflows_router
from agentic_api.workspaces.claude_keys import (
    AnthropicKeyVerifier,
    ClaudeKeyVerifier,
    FakeKeyVerifier,
)
from agentic_api.workspaces.repo_profiles import router as repo_profiles_router
from agentic_api.workspaces.routes import router as workspaces_router
from agentic_engine.events import RunEvent
from agentic_github import (
    FakeGithubApp,
    FakeGithubUserAuth,
    GithubApp,
    GithubAppConfig,
    GithubConfigError,
    GithubPlatform,
    GithubUserAuth,
    GithubUserOAuth,
    GithubUserOAuthConfig,
)
from agentic_jira import (
    AtlassianApp,
    AtlassianAppConfig,
    FakeAtlassian,
    JiraConfigError,
    JiraPlatform,
)
from agentic_secrets import LocalKeyProvider, install_redaction

# Loggers with their own handlers when uvicorn serves the app; the rest propagate to root.
_LOGGERS_WITH_HANDLERS = ("", "uvicorn", "uvicorn.error", "uvicorn.access")


class FakeInProductionError(RuntimeError):
    """A fake meant for dev and tests is configured with `AGENTIC_ENV=production`."""


def create_app(
    settings: Settings | None = None, *, claude_keys: ClaudeKeyVerifier | None = None
) -> FastAPI:
    """Tests pass `claude_keys`; otherwise the settings choose how Claude keys are checked."""
    settings = settings or Settings()
    _refuse_fakes_in_production(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        for name in _LOGGERS_WITH_HANDLERS:
            install_redaction(logging.getLogger(name))
        db = create_async_engine(settings.database_url, pool_pre_ping=True)
        redis = Redis.from_url(  # pyright: ignore[reportUnknownMemberType]
            settings.redis_url,
            socket_connect_timeout=settings.readiness_timeout_s,
            socket_timeout=settings.readiness_timeout_s,
        )
        run_events = RunEventListener(settings.database_url)
        listening = asyncio.create_task(run_events.run())
        app.state.db = db
        app.state.sessions = async_sessionmaker(db, expire_on_commit=False)
        app.state.redis = redis
        app.state.run_events = run_events
        sweeping = asyncio.create_task(app.state.explorer.run())
        try:
            yield
        finally:
            sweeping.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweeping
            await app.state.explorer.aclose()
            listening.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listening
            await redis.aclose()
            await db.dispose()
            if app.state.github is not None:
                app.state.github.close()
            if app.state.jira is not None:
                await app.state.jira.aclose()
            if app.state.github_user is not None:
                await app.state.github_user.aclose()

    app = FastAPI(title="Agentic Dev Platform API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.explorer = ExplorerRegistry()
    # A configured but unreadable master key fails here, at startup, not on a request.
    app.state.keys = (
        LocalKeyProvider.from_file(settings.master_key_file) if settings.master_key_file else None
    )
    app.state.github = _github_app(settings)
    app.state.jira = _jira_app(settings)
    app.state.github_user = _github_user_auth(settings)
    app.state.claude_keys = claude_keys or (
        FakeKeyVerifier() if settings.claude_key_check == "fake" else AnthropicKeyVerifier()
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["content-type", "last-event-id"],
    )
    app.include_router(health_router)
    app.include_router(runs_router)
    app.include_router(edit_share_router)
    app.include_router(workspaces_router)
    app.include_router(repo_profiles_router)
    app.include_router(github_router)
    app.include_router(github_webhooks_router)
    app.include_router(github_user_router)
    app.include_router(jira_router)
    app.include_router(jira_fields_router)
    app.include_router(jira_triggers_router)
    app.include_router(jira_webhooks_router)
    app.include_router(templates_router)
    app.include_router(workspace_templates_router)
    app.include_router(workflows_router)
    app.include_router(evaluations_router)
    app.include_router(evals_router)
    app.include_router(skills_router)
    app.include_router(prompts_router)
    app.include_router(prompt_captures_router)
    app.include_router(architect_router)
    app.include_router(architect_threads_router)
    app.include_router(node_types_router)
    app.include_router(questions_router)
    app.include_router(question_spend_router)
    app.include_router(tool_connections_router)
    app.include_router(tools_router)
    app.include_router(explorer_router)
    app.include_router(definitions_router)
    app.add_exception_handler(RequestValidationError, _validation_error)
    _add_schema_components(
        app,
        RunEvent,
        ExplorerExchangeFrame,
        ExplorerNotificationFrame,
        ExplorerStreamFrame,
        ExplorerClosedFrame,
    )
    return app


def _refuse_fakes_in_production(settings: Settings) -> None:
    if settings.env != "production":
        return
    for name, fake in (
        ("AGENTIC_GITHUB", settings.github == "fake"),
        ("AGENTIC_JIRA", settings.jira == "fake"),
        ("CLAUDE_KEY_CHECK", settings.claude_key_check == "fake"),
    ):
        if fake:
            raise FakeInProductionError(f"{name}=fake is not allowed with AGENTIC_ENV=production")


def _github_app(settings: Settings) -> GithubPlatform | None:
    """The GitHub App, if its id and slug are set (or the fake one). A missing or unreadable
    private key then fails here, at startup."""
    if settings.github == "fake":
        return FakeGithubApp(settings.api_base_url, fixtures_root=settings.fake_github_root)
    if settings.github_app_id is None or settings.github_app_slug is None:
        return None
    if settings.github_app_private_key_file is None:
        raise GithubConfigError("GITHUB_APP_PRIVATE_KEY_FILE must be set with GITHUB_APP_ID")
    return GithubApp(
        GithubAppConfig.from_file(
            settings.github_app_id, settings.github_app_slug, settings.github_app_private_key_file
        )
    )


def _github_user_auth(settings: Settings) -> GithubUserAuth | None:
    """The OAuth app for personal GitHub connections (8.2), if its client id is set (or the fake
    one with the fake GitHub App). A missing or unreadable client secret then fails here, at
    startup."""
    if settings.github == "fake":
        return FakeGithubUserAuth(settings.api_base_url)
    if settings.github_user_client_id is None:
        return None
    if settings.github_user_client_secret_file is None:
        raise GithubConfigError(
            "GITHUB_USER_CLIENT_SECRET_FILE must be set with GITHUB_USER_CLIENT_ID"
        )
    return GithubUserOAuth(
        GithubUserOAuthConfig.from_file(
            settings.github_user_client_id,
            settings.github_user_client_secret_file,
            f"{settings.api_base_url.rstrip('/')}/github-user/callback",
            settings.github_user_scopes.split(),
        )
    )


def _jira_app(settings: Settings) -> JiraPlatform | None:
    """The Atlassian OAuth app, if its client id is set (or the fake one). A missing or
    unreadable client secret then fails here, at startup."""
    if settings.jira == "fake":
        return FakeAtlassian(settings.api_base_url)
    if settings.atlassian_client_id is None:
        return None
    if settings.atlassian_client_secret_file is None:
        raise JiraConfigError("ATLASSIAN_CLIENT_SECRET_FILE must be set with ATLASSIAN_CLIENT_ID")
    return AtlassianApp(
        AtlassianAppConfig.from_file(
            settings.atlassian_client_id,
            settings.atlassian_client_secret_file,
            f"{settings.api_base_url.rstrip('/')}/jira/callback",
        )
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    """FastAPI's 422 echoes each invalid value back. Bodies under /workspaces carry
    secrets, and a definition draft's body a file nothing has redacted yet (15.5), so their errors
    keep only where and why."""
    assert isinstance(exc, RequestValidationError)
    if not request.url.path.startswith(("/workspaces", "/definition-drafts")):
        return await request_validation_exception_handler(request, exc)
    errors = [
        {k: v for k, v in error.items() if k not in ("input", "ctx")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


def _add_schema_components(app: FastAPI, *models: type[BaseModel]) -> None:
    """Add `models` to the OpenAPI components. FastAPI only collects models from request
    and response bodies, but SSE frames reference `RunEvent` and the web client needs its type."""
    build = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schemas = build().setdefault("components", {}).setdefault("schemas", {})
            for model in models:
                schema = model.model_json_schema(
                    mode="serialization", ref_template="#/components/schemas/{model}"
                )
                schemas.update(schema.pop("$defs", {}))
                schemas[model.__name__] = schema
        return build()

    app.openapi = openapi

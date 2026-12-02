from __future__ import annotations

import asyncio
import os
import time
import traceback
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import Response

from downcroc.api import errors
from downcroc.api.auth import ApiAuthMiddleware
from downcroc.api.middleware import RequestLogMiddleware
from downcroc.api.openapi import install as install_openapi
from downcroc.api.routes import (
    accounts,
    attempts,
    backfill,
    backups,
    batch_recipients,
    batch_test_send,
    batch_thread,
    batches,
    config,
    doctor,
    drafts,
    events,
    failed,
    followups,
    health,
    jobs,
    logs,
    mail,
    messages,
    oauth_clients,
    policy,
    providers,
    service,
    stats,
    templates,
    transports,
    vault,
)
from downcroc.core.bootstrap import build
from downcroc.drafts import DraftRepo
from downcroc.extensions.api import router as extension_router
from downcroc.runtime.config.schema import Settings
from downcroc.runtime.logging.setup import EventLogger
from downcroc.runtime.paths import Paths
from downcroc.store.db.migrate import MigrationFailed
from downcroc.store.repositories.thread_state import ThreadStateRepo
from downcroc.uploads.api import router as uploads_router
from downcroc.version import API_VERSION, __version__
from downcroc.web import hosting
from downcroc.web.api import router as web_router
from downcroc.web.session import WebSessions


def create_app(
    settings: Settings,
    paths: Paths,
    log: EventLogger,
    token: str = "",
) -> FastAPI:
    boot = time.monotonic()
    started_at = time.time()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            services = build(settings, paths, log)
        except MigrationFailed as error:
            # Keep startup failures short and structured. A raw alembic
            # traceback here made the real cause invisible in the JSONL log.
            log.error(
                "daemon.start_failed",
                reason="db_migration_failed",
                detail=error.message,
                hint=error.hint or "",
            )
            raise SystemExit(error.message) from None
        except Exception as error:
            log.error(
                "daemon.start_failed",
                reason="bootstrap_failed",
                error=type(error).__name__,
                detail=str(error)[:300],
                traceback=traceback.format_exc()[-4000:],
            )
            raise
        app.state.services = services
        app.state.config = services.config
        app.state.drafts = DraftRepo(services.sessions)
        app.state.thread_state = ThreadStateRepo(services.sessions)
        loop = asyncio.get_running_loop()
        services.bus.start(loop)
        host = services.extensions
        pump: asyncio.Task[None] | None = None
        if host is not None:
            host.broker.loop = loop
            host.start()
            pump = asyncio.create_task(host.pump())
        services.dispatcher.start()
        services.retention.start()
        services.config.start()
        services.backfill.start()
        services.uploads.start()
        log.info(
            "daemon.ready",
            port=settings.daemon.port,
            boot_ms=round((time.monotonic() - boot) * 1000),
        )
        try:
            yield
        finally:
            if pump is not None:
                pump.cancel()
            if host is not None:
                host.stop()
            await services.config.stop()
            await services.retention.stop()
            await services.dispatcher.stop()
            await services.backfill.stop()
            await services.uploads.stop()
            await services.auth_preflight.stop()
            await services.outbound.close_sessions("shutdown")
            services.inbound.stop_all("shutdown")
            services.accounts.close_flows("daemon_stopped")
            services.vault.lock("shutdown")
            services.bus.close_all("shutdown")
            services.close()

    app = FastAPI(
        title="downcroc",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    web_sessions = WebSessions(
        session_ttl_s=settings.web.session_ttl_s,
        nonce_ttl_s=settings.web.nonce_ttl_s,
    )
    app.add_middleware(
        ApiAuthMiddleware,
        token=token,
        settings=settings,
        log=log,
        sessions=web_sessions,
    )
    app.add_middleware(RequestLogMiddleware, log=log)
    app.state.settings = settings
    app.state.paths = paths
    app.state.log = log
    app.state.request_shutdown = lambda: None
    app.state.pid = os.getpid()
    app.state.started = boot
    app.state.started_at = started_at
    app.state.api_version = API_VERSION
    app.state.web_sessions = web_sessions
    app.state.web_dist = hosting.bundle_root()
    errors.install(app)
    install_openapi(app)
    app.include_router(service.router)
    app.include_router(health.router)
    app.include_router(vault.router)
    app.include_router(config.router)
    app.include_router(accounts.router)
    app.include_router(policy.router)
    app.include_router(transports.router)
    app.include_router(oauth_clients.router)
    app.include_router(attempts.router)
    app.include_router(backfill.router)
    app.include_router(doctor.router)
    app.include_router(providers.router)
    app.include_router(messages.router)
    app.include_router(jobs.router)
    app.include_router(batches.router)
    app.include_router(batch_thread.router)
    app.include_router(batch_test_send.router)
    app.include_router(batch_recipients.router)
    app.include_router(followups.router)
    app.include_router(followups.outlook_router)
    app.include_router(failed.router)
    app.include_router(failed.aliases)
    app.include_router(stats.router)
    app.include_router(backups.router)
    app.include_router(events.router)
    app.include_router(extension_router)
    app.include_router(drafts.router)
    app.include_router(logs.router)
    app.include_router(templates.router)
    app.include_router(mail.router)
    app.include_router(web_router)
    app.include_router(uploads_router)

    @app.get("/{full_path:path}", include_in_schema=False)
    def web_shell(full_path: str, request: Request) -> Response:
        return hosting.web_response(app.state.web_dist, full_path)

    return app

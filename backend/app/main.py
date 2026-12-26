"""FastAPI application entrypoint."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes_auth import router as auth_router
from app.api.routes_cart import router as cart_router
from app.api.routes_catalog import router as catalog_router
from app.api.routes_genie import router as genie_router
from app.api.routes_orders import router as orders_router
from app.api.routes_profile import router as profile_router
from app.auth.rate_limit import ProcessLocalRateLimiter
from app.config import Settings, get_settings
from app.db.session import check_database_readiness, dispose_engine, get_session_factory
from app.errors import DomainError
from app.genie.token_store import GenieTokenStore
from app.logging_config import configure_logging
from app.mcp_server.server import MCPExactASGIRoute, create_mcp_bundle
from app.services.simulator_service import OrderEventBus, OrderSimulatorService

logger = logging.getLogger(__name__)


async def _simulator_loop(
    application: FastAPI,
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """Background single-worker order status simulator loop."""
    bus: OrderEventBus = application.state.order_event_bus
    while not stop_event.is_set():
        try:
            factory = get_session_factory()
            if factory is not None:
                async with factory() as session:
                    await OrderSimulatorService.advance_due_orders(
                        session,
                        event_bus=bus,
                        step_seconds=settings.order_simulator_step_seconds,
                    )
        except Exception:
            logger.exception("Order simulator tick failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.order_simulator_poll_seconds)
        except TimeoutError:
            continue


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Initialize logging, MCP session manager, single-worker simulator, and DB teardown."""
    settings: Settings = getattr(application.state, "settings", None) or get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting %s in %s mode", settings.app_name, settings.app_env)

    stop_event = asyncio.Event()
    simulator_task: asyncio.Task[None] | None = None
    session_manager = getattr(application.state, "mcp_session_manager", None)

    async with AsyncExitStack() as stack:
        if session_manager is not None:
            await stack.enter_async_context(session_manager.run())
        if settings.order_simulator_enabled and settings.database_url:
            simulator_task = asyncio.create_task(_simulator_loop(application, settings, stop_event))

        try:
            yield
        finally:
            stop_event.set()
            if simulator_task is not None:
                simulator_task.cancel()
                try:
                    await simulator_task
                except asyncio.CancelledError:
                    pass
            await dispose_engine()
            logger.info("Shutdown complete")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    application = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.order_event_bus = OrderEventBus()
    application.state.genie_token_store = GenieTokenStore()
    application.state.rate_limiter = ProcessLocalRateLimiter(
        max_requests=resolved_settings.auth_rate_limit_max_requests,
        window_seconds=resolved_settings.auth_rate_limit_window_seconds,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = jsonable_encoder(
            [{k: v for k, v in err.items() if k != "input"} for err in exc.errors()]
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": {"errors": sanitized_errors},
                }
            },
        )

    @application.get("/health", tags=["health"])
    async def health_check() -> JSONResponse:
        """Liveness and optional database readiness probe."""
        db_status = await check_database_readiness()
        if db_status == "unavailable":
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "degraded", "database": db_status},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "database": db_status},
        )

    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(catalog_router)
    application.include_router(cart_router)
    application.include_router(orders_router)
    application.include_router(genie_router)

    mcp_bundle = create_mcp_bundle(app_state_getter=lambda: application.state)
    application.state.mcp_server = mcp_bundle.server
    application.state.mcp_session_manager = mcp_bundle.session_manager
    application.router.routes.append(MCPExactASGIRoute(mcp_bundle.asgi_app, path="/mcp"))

    return application


app = create_app()

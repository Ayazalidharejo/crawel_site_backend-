import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.services.job_service import (
    recover_interrupted_jobs,
    shutdown_job_executor,
)
from app.services.auto_discovery_service import auto_discovery_engine
from app.services.monitoring_service import monitoring_service
from app.core.security import SESSION_SECRET_KEY
from app.core.config import settings
from app.api.v1.router import api_router


# Configure application-wide logging.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

@asynccontextmanager
async def lifespan(application: FastAPI):
    recover_interrupted_jobs()
    auto_discovery_engine.start_thread()
    try:
        yield
    finally:
        auto_discovery_engine.stop_thread()
        shutdown_job_executor()


# Create the main Get Idea FastAPI application.
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    description="Backend API for the Get Idea platform",
    lifespan=lifespan,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET_KEY,
    session_cookie=settings.SESSION_COOKIE_NAME,
    max_age=settings.SESSION_MAX_AGE_SECONDS,
    same_site=settings.SESSION_COOKIE_SAME_SITE,
    https_only=settings.SESSION_COOKIE_SECURE or not settings.DEBUG,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(
        {
            settings.FRONTEND_ORIGIN,
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        }
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def monitor_requests_middleware(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000.0
        monitoring_service.record_request(
            path=request.url.path,
            method=request.method,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response
    except Exception as exc:
        duration_ms = (time.perf_counter() - start) * 1000.0
        monitoring_service.record_incident(
            severity="critical",
            source="Unhandled Exception",
            title=f"Crash on {request.method} {request.url.path}",
            reason=f"{type(exc).__name__}: {exc} (after {round(duration_ms)}ms)",
        )
        raise


@app.get("/")
async def root():
    """
    Return basic information about the Get Idea API.
    """
    return {
        "success": True,
        "message": "Welcome to Get Idea API",
        "version": settings.APP_VERSION,
    }


# Register all version 1 API endpoints under /api/v1.
app.include_router(
    api_router,
    prefix="/api/v1",
)
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from app.database.connection import Base, engine, SessionLocal
from app.models.user import User
from app.core.config import settings
from app.core.logging import setup_logging

# Initialize logging
setup_logging()

# Create FastAPI application
app = FastAPI(


    title=settings.APP_NAME,
    version=settings.APP_VERSION,
)

import re

# Parse CORS origins from environment variable
# Format: comma-separated list, e.g. http://localhost:3000,http://127.0.0.1:3000
_cors_origins_env = os.getenv("CORS_ORIGINS", "")
if _cors_origins_env:
    allow_origins = [origin.strip() for origin in _cors_origins_env.split(",") if origin.strip()]
else:
    # Development default
    allow_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]

# In production (DEBUG=False), ensure no wildcard origins
if not settings.DEBUG and "*" in allow_origins:
    raise ValueError("Wildcard CORS origin not allowed in production")

allow_origin_regex = None
if not settings.DEBUG:
    # In production, reject malformed/origin configs
    pass

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_origin_regex=allow_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Requested-With",
        "apikey",
    ],)


from app.routes.auth import router as auth_router
app.include_router(auth_router)


from app.models.preference import UserPreference
from app.models.phone_region_usage import PhoneRegionUsage  # noqa: F401 - ensure table is created
from app.models.phone_digest_preference import PhoneDigestPreference  # noqa: F401 - ensure table is created

# Root endpoint
@app.get("/")
def root():
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "version": settings.APP_VERSION,
    }

# Health check endpoint
@app.get("/health")
def health():
    db_health = "unknown"
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        db_health = "healthy"
    except Exception:
        db_health = "unhealthy"
    return {
        "status": "healthy" if db_health == "healthy" else "unhealthy",
        "debug": settings.DEBUG,
        "database": db_health,
    }

from app.routes.user import router as user_router
app.include_router(user_router)
from app.models import task

from app.routers import tasks
app.include_router(tasks.router)
from app.routers import notes
app.include_router(notes.router)
from app.routers import memory
app.include_router(memory.router)
from app.routers import assistant
app.include_router(assistant.router)
from app.routers import chat
app.include_router(chat.router)
from app.routers import documents
app.include_router(documents.router)
from app.routers import productivity
app.include_router(productivity.router)
from app.search.search_router import router as search_router
app.include_router(search_router)


from app.automation import automation_router
app.include_router(automation_router.router)

from app.embeddings.embedding_router import router as embedding_router
app.include_router(embedding_router)

from app.vector_db.vector_router import router as vector_router
app.include_router(vector_router)

from app.rag.rag_router import router as rag_router
app.include_router(rag_router)

from app.llm.llm_router_api import router as llm_router
app.include_router(llm_router)

from app.routers import dashboard
app.include_router(dashboard.router)

from app.routers import agents as agents_router
app.include_router(agents_router.router)

from app.routes.google_auth import router as google_auth_router
app.include_router(google_auth_router)

from app.routes.phone_auth import router as phone_auth_router
app.include_router(phone_auth_router)

from app.routers.notifications import router as notifications_router
from app.models.push_subscription import PushSubscription  # ensure table created
app.include_router(notifications_router)

# Jarvis Personal Assistant / Reminder Agent API
from app.routers import assistant_v2
app.include_router(assistant_v2.router)
from app.models.reminder import Reminder  # noqa: F401 - ensure table is created
from app.models.reminder_preference import ReminderPreference  # noqa: F401

from app.services.phone_digest_scheduler import daily_digest_scheduler
from app.services.reminder_engine import get_reminder_engine

# Create every table after all routers (and their models) are imported. Doing
# this earlier left tables out of a fresh database, which broke chat with
# "no such table: user_profiles".
Base.metadata.create_all(bind=engine)


@app.on_event("startup")
async def _start_background_services():
    daily_digest_scheduler.start()
    get_reminder_engine().start()


@app.on_event("shutdown")
async def _stop_background_services():
    try:
        get_reminder_engine().stop()
    finally:
        daily_digest_scheduler.stop()

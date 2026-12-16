import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from project.jobs.revoked_tokens import (
    prune_expired_revoked_tokens,
    run_revoked_token_cleanup_loop,
)

__all__ = [
    "app_lifespan",
    "prune_expired_revoked_tokens",
    "run_revoked_token_cleanup_loop",
]


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    """Start and gracefully stop periodic background jobs for the FastAPI app."""
    stop_event = asyncio.Event()
    cleanup_task = asyncio.create_task(run_revoked_token_cleanup_loop(app, stop_event))
    app.state.periodic_jobs = [cleanup_task]
    try:
        yield
    finally:
        stop_event.set()
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass

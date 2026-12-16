import asyncio
from datetime import datetime, timezone
import logging

from fastapi import FastAPI
from sqlalchemy import delete
from sqlalchemy.orm import Session

from project.config import settings
from project.database import SessionLocal, get_db
from project.main.models import RevokedToken

logger = logging.getLogger(__name__)


def prune_expired_revoked_tokens(db: Session, now: datetime | None = None) -> int:
    """Delete revoked-token rows whose expiration timestamp has passed."""
    cutoff = now or datetime.now(timezone.utc)
    result = db.execute(delete(RevokedToken).where(RevokedToken.expires_at <= cutoff))
    db.commit()
    return int(result.rowcount or 0)


def _run_cleanup_once(app: FastAPI) -> int:
    override = app.dependency_overrides.get(get_db)
    if override is not None:
        gen = override()
        db = next(gen)
        try:
            return prune_expired_revoked_tokens(db)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass

    with SessionLocal() as db:
        return prune_expired_revoked_tokens(db)


async def run_revoked_token_cleanup_loop(
    app: FastAPI,
    stop_event: asyncio.Event,
    interval_seconds: int | None = None,
) -> None:
    """Periodically prune expired revoked tokens until stop_event is set."""
    interval = interval_seconds or settings.REVOKED_TOKEN_CLEANUP_INTERVAL_SECONDS
    while not stop_event.is_set():
        try:
            removed = await asyncio.to_thread(_run_cleanup_once, app)
            if removed:
                logger.info("Pruned %d expired revoked token(s).", removed)
        except Exception:
            logger.exception("Failed to prune expired revoked tokens.")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue

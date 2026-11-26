"""Rate limits backed by the database, so every API instance shares the same counts."""

from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .models import RateEvent
from .services import now


def check(db: Session, key: str, window: timedelta, allowed: int, message: str) -> None:
    """Refuse when `allowed` events for this key already fall inside the window."""
    since = now() - window
    n = db.scalar(select(func.count(RateEvent.id)).where(RateEvent.key == key, RateEvent.created_at > since)) or 0
    if n >= allowed:
        oldest = db.scalar(select(func.min(RateEvent.created_at)).where(RateEvent.key == key, RateEvent.created_at > since))
        wait = max(60, int(((oldest or now()) + window - now()).total_seconds()))
        raise HTTPException(429, f"{message} — try again in about {max(1, wait // 60)} min", headers={"Retry-After": str(wait)})


def hit(db: Session, key: str) -> None:
    db.add(RateEvent(key=key[:160], created_at=now()))
    db.commit()


def purge(db: Session, older_than: timedelta = timedelta(days=2)) -> None:
    db.execute(delete(RateEvent).where(RateEvent.created_at < now() - older_than))

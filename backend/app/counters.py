"""Atomic running numbers. The UPDATE … RETURNING takes a row lock, so concurrent requests on any number of API
instances each get a distinct value (tokens never repeat, patient IDs never collide)."""

from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.orm import Session

from .models import Counter


def next_value(db: Session, scope: str, start: Callable[[], int]) -> int:
    """Increment and return the counter for `scope`; `start()` gives its current value the first time it is used."""
    if db.get(Counter, scope) is None:
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        db.execute(insert(Counter).values(scope=scope, value=start()).on_conflict_do_nothing(index_elements=["scope"]))
    return db.execute(update(Counter).where(Counter.scope == scope).values(value=Counter.value + 1).returning(Counter.value)).scalar_one()

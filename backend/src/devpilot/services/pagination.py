import base64
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import Select, tuple_
from sqlalchemy.orm import InstrumentedAttribute

from devpilot.core.errors import AppError


class _Timestamped(Protocol):
    @property
    def id(self) -> Any: ...
    @property
    def created_at(self) -> Any: ...


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


def newest_first[S: Select[*tuple[Any, ...]]](
    query: S,
    created_at: InstrumentedAttribute[datetime],
    id_: InstrumentedAttribute[uuid.UUID],
    *,
    limit: int,
    cursor: str | None,
) -> S:
    if cursor is not None:
        query = query.where(tuple_(created_at, id_) < _decode(cursor))
    # one extra row tells us whether there is a next page
    return query.order_by(created_at.desc(), id_.desc()).limit(limit + 1)


def next_cursor(rows: Sequence[_Timestamped], limit: int) -> str | None:
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    raw = f"{last.created_at.isoformat()}|{last.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created_at, id_ = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        parsed = datetime.fromisoformat(created_at)
        if parsed.tzinfo is None:
            raise ValueError("cursor timestamp has no timezone")
        return parsed, uuid.UUID(id_)
    except ValueError:
        raise AppError(
            400, "invalid-cursor", "Invalid cursor", "The pagination cursor is not valid."
        ) from None

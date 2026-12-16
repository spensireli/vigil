"""Unit-of-work seam for the case data layer.

The ``case_*`` services each hand-roll the same session-management dance::

    should_close_session = session is None
    if session is None:
        session = get_db_session()
    try:
        ...
    finally:
        if should_close_session:
            session.close()

That pattern appears 57 times and only ever *closes* the session — it never
commits or rolls back, so a write's durability depends on scattered inline
``session.commit()`` calls and a failure mid-method leaves partial state.

``unit_of_work`` replaces the dance with one context manager that owns session
lifecycle and gives writes a real transaction boundary.
"""

import logging
from collections.abc import Callable
from contextlib import contextmanager
from typing import Generator, Optional

from sqlalchemy.orm import Session

from core.storage.connection import get_db_session

logger = logging.getLogger(__name__)
_AFTER_ROLLBACK = "unit_of_work_after_rollback"


def defer_until_rollback(session: Session, callback: Callable[[], None]) -> bool:
    """Queue best-effort work after the owning unit rolls back and closes."""
    callbacks = session.info.get(_AFTER_ROLLBACK)
    if callbacks is None:
        return False
    callbacks.append(callback)
    return True


@contextmanager
def unit_of_work(
    session: Optional[Session] = None,
) -> Generator[Session, None, None]:
    """Provide a transactional scope for a series of case operations.

    Usage::

        with unit_of_work() as session:
            session.add(obj)
            # committed on success, rolled back on exception

    If ``session`` is passed the caller already owns a transaction — we yield it
    unchanged and do **not** commit or close, so a method called with a caller's
    session simply joins that transaction (this preserves the existing
    ``session`` keyword on the case services). If ``session`` is ``None`` we open
    one, commit on success, roll back on any exception, and always close.

    Args:
        session: An existing session to join, or ``None`` to own a new one.

    Yields:
        The active SQLAlchemy session.
    """
    if session is not None:
        # Caller owns the session/transaction; just hand it back.
        yield session
        return

    session = get_db_session()
    callbacks: list[Callable[[], None]] = []
    session.info[_AFTER_ROLLBACK] = callbacks
    rolled_back = False
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        rolled_back = True
        raise
    finally:
        session.info.pop(_AFTER_ROLLBACK, None)
        session.close()
        if rolled_back:
            for callback in callbacks:
                try:
                    callback()
                except Exception:  # noqa: BLE001 - keep the original error
                    logger.exception("unit of work callback after rollback failed")

from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from neurotlon_server.config import Settings
from neurotlon_server.errors import conflict

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
    "PRAGMA synchronous=NORMAL",
    # Deleted content (participant photos) is overwritten with zeros, not just unlinked.
    "PRAGMA secure_delete=ON",
)


def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    for pragma in _PRAGMAS:
        cursor.execute(pragma)
    cursor.close()


def create_engine_from_settings(settings: Settings) -> Engine:
    engine = create_engine(settings.database_url)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def begin_immediate(db: Session) -> None:
    """Take the SQLite write lock before any read, so that what is checked cannot change
    before it is written. Call first in a handler that decides on what it reads."""
    try:
        db.execute(text("BEGIN IMMEDIATE"))
    except OperationalError as exc:  # another writer held the lock past busy_timeout
        db.rollback()
        raise conflict("The database is busy. Try again") from exc

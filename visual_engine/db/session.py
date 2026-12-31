"""SQLAlchemy engine and session factory for Visual Intelligence Engine."""
from __future__ import annotations

from contextlib import contextmanager
import threading
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from visual_engine.config import get_config

_LOCK = threading.Lock()
_ENGINE: Engine | None = None
_SESSION_FACTORY: sessionmaker[Session] | None = None
_CURRENT_URL: str | None = None


def get_engine(database_url: str | None = None) -> Engine:
    global _ENGINE, _SESSION_FACTORY, _CURRENT_URL
    url = database_url or get_config().postgres_url
    with _LOCK:
        if _ENGINE is None or _CURRENT_URL != url:
            if _ENGINE is not None:
                _ENGINE.dispose()
            _ENGINE = create_engine(url, pool_pre_ping=True, future=True)
            _SESSION_FACTORY = sessionmaker(bind=_ENGINE, expire_on_commit=False, future=True)
            _CURRENT_URL = url
        return _ENGINE


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    get_engine(database_url)
    assert _SESSION_FACTORY is not None
    return _SESSION_FACTORY


@contextmanager
def session_scope(database_url: str | None = None) -> Iterator[Session]:
    factory = get_session_factory(database_url)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def db_healthcheck(database_url: str | None = None) -> bool:
    try:
        eng = get_engine(database_url)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False

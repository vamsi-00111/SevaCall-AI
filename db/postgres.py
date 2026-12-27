from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

from psycopg2.extensions import connection as PgConnection
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from config import settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

_pool: Optional[ThreadedConnectionPool] = None


def get_pool() -> ThreadedConnectionPool:
    """Lazily create and return a reusable threaded connection pool for Neon DB."""
    global _pool
    if _pool is None or _pool.closed:
        _pool = ThreadedConnectionPool(
            minconn=settings.POSTGRES_POOL_MIN,
            maxconn=settings.POSTGRES_POOL_MAX,
            dsn=settings.POSTGRES_URI,
        )
    return _pool


@contextmanager
def get_conn() -> Generator[PgConnection, None, None]:
    """Borrow a connection from the pool, commit on success, rollback on error."""
    pool = get_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


@contextmanager
def get_cursor(dict_rows: bool = True):
    """Convenience context manager yielding a cursor inside a managed transaction."""
    cursor_factory = RealDictCursor if dict_rows else None
    with get_conn() as conn:
        with conn.cursor(cursor_factory=cursor_factory) as cur:
            yield cur


def init_db(schema_path: Path = SCHEMA_PATH) -> None:
    """Execute schema.sql idempotently to initialize all PostgreSQL tables."""
    sql = schema_path.read_text(encoding="utf-8")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
    print(f"PostgreSQL schema initialized from {schema_path}")


def close_pool() -> None:
    """Cleanly close all pooled connections on shutdown."""
    global _pool
    if _pool is not None and not _pool.closed:
        _pool.closeall()
        _pool = None


if __name__ == "__main__":
    try:
        init_db()
    finally:
        close_pool()
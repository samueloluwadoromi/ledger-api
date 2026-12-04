"""SQLite connection handling, schema creation and the write-transaction helper."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

DEFAULT_DB_PATH = "./ledger.db"
# How long a write waits for another write to finish before giving up.
BUSY_TIMEOUT_MS = 5000

# STRICT makes SQLite enforce column types, so a fractional amount can never be stored.
SCHEMA = """
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS accounts (
    id             TEXT PRIMARY KEY NOT NULL,
    name           TEXT NOT NULL,
    currency       TEXT NOT NULL DEFAULT 'USD',
    allow_negative INTEGER NOT NULL DEFAULT 0 CHECK (allow_negative IN (0, 1)),
    created_at     TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS transfers (
    id           TEXT PRIMARY KEY NOT NULL,
    from_account TEXT NOT NULL REFERENCES accounts (id),
    to_account   TEXT NOT NULL REFERENCES accounts (id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    description  TEXT,
    created_at   TEXT NOT NULL,
    CHECK (from_account <> to_account)
) STRICT;

CREATE TABLE IF NOT EXISTS entries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_id  TEXT NOT NULL REFERENCES transfers (id),
    account_id   TEXT NOT NULL REFERENCES accounts (id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents <> 0),
    created_at   TEXT NOT NULL,
    UNIQUE (transfer_id, account_id)
) STRICT;

-- Serves both the balance SUM and the newest-first history of one account.
CREATE INDEX IF NOT EXISTS entries_by_account ON entries (account_id, id, amount_cents);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    key           TEXT PRIMARY KEY NOT NULL,
    request_hash  TEXT NOT NULL,
    response_json TEXT NOT NULL,
    status_code   INTEGER NOT NULL,
    created_at    TEXT NOT NULL
) STRICT;

COMMIT;
"""


def connect() -> sqlite3.Connection:
    """Open a connection to the database named by LEDGER_DB_PATH."""
    connection = sqlite3.connect(
        os.environ.get("LEDGER_DB_PATH", DEFAULT_DB_PATH),
        # Autocommit: transactions start only where transaction() says so.
        isolation_level=None,
        # FastAPI may open, use and close one request's connection on different worker
        # threads. Each connection still belongs to a single request.
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Run a block as one atomic write.

    BEGIN IMMEDIATE takes the write lock before the first read, so a balance checked inside
    the block cannot change before the block commits.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        connection.rollback()
        raise


def init_db() -> None:
    """Create any missing tables. Safe to run on every startup."""
    with closing(connect()) as connection:
        connection.executescript(SCHEMA)

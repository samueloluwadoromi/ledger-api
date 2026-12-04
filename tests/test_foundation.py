"""Startup, schema constraints and the transaction helper."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import connect, init_db, transaction

NOW = "2026-01-01T00:00:00+00:00"
INSERT_ACCOUNT = "INSERT INTO accounts (id, name, created_at) VALUES (?, ?, ?)"
INSERT_TRANSFER = (
    "INSERT INTO transfers (id, from_account, to_account, amount_cents, created_at) "
    "VALUES (?, ?, ?, ?, ?)"
)


@pytest.fixture
def connection() -> Iterator[sqlite3.Connection]:
    init_db()
    with closing(connect()) as open_connection:
        open_connection.execute(INSERT_ACCOUNT, ("alice", "Alice", NOW))
        open_connection.execute(INSERT_ACCOUNT, ("bob", "Bob", NOW))
        yield open_connection


def count_accounts(connection: sqlite3.Connection) -> int:
    return connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]


def test_health_and_database_created_on_startup(client: TestClient, database_path: Path) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert database_path.exists()


def test_init_db_keeps_existing_data(connection: sqlite3.Connection) -> None:
    init_db()
    assert count_accounts(connection) == 2


def test_connection_settings(connection: sqlite3.Connection) -> None:
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("from_account", "to_account", "amount_cents"),
    [
        ("alice", "bob", 0),
        ("alice", "bob", -1),
        ("alice", "bob", 10.5),
        ("alice", "alice", 100),
        ("alice", "missing", 100),
    ],
)
def test_schema_rejects_invalid_transfers(
    connection: sqlite3.Connection, from_account: str, to_account: str, amount_cents: float
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(INSERT_TRANSFER, ("t1", from_account, to_account, amount_cents, NOW))


def test_schema_accepts_valid_transfer(connection: sqlite3.Connection) -> None:
    connection.execute(INSERT_TRANSFER, ("t1", "alice", "bob", 100, NOW))


def test_transaction_commits(connection: sqlite3.Connection) -> None:
    with transaction(connection):
        connection.execute(INSERT_ACCOUNT, ("carol", "Carol", NOW))
    with closing(connect()) as other_connection:
        assert count_accounts(other_connection) == 3


def test_transaction_rolls_back_on_error(connection: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(connection):
        connection.execute(INSERT_ACCOUNT, ("carol", "Carol", NOW))
        raise RuntimeError("boom")
    assert not connection.in_transaction
    assert count_accounts(connection) == 2


def test_transaction_takes_write_lock_immediately(connection: sqlite3.Connection) -> None:
    with closing(connect()) as other_connection:
        other_connection.execute("PRAGMA busy_timeout = 0")
        with transaction(connection):
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other_connection.execute("BEGIN IMMEDIATE")

"""Core ledger rules. Knows about SQL and money, not about HTTP requests."""

import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

from app.models import Account, Entry, Invariants, Transfer

# Money enters the system by moving out of this account, so its balance goes negative.
EXTERNAL_FUNDING_ID = "external_funding"

# Balances are always derived from entries and never stored.
SELECT_ACCOUNTS = """
SELECT accounts.*, (
    SELECT COALESCE(SUM(entries.amount_cents), 0)
    FROM entries WHERE entries.account_id = accounts.id
) AS balance_cents
FROM accounts
"""


class LedgerError(Exception):
    """A request the ledger refuses, with the HTTP status that best describes why."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def current_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def ensure_external_funding(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO accounts (id, name, allow_negative, created_at) VALUES (?, ?, 1, ?) "
        "ON CONFLICT (id) DO NOTHING",
        (EXTERNAL_FUNDING_ID, "External Funding", current_timestamp()),
    )


def create_account(
    connection: sqlite3.Connection, name: str, currency: str, account_id: str | None = None
) -> Account:
    """Create an account. Only the demo data chooses its own ids."""
    account_id = account_id or f"acc_{uuid4().hex}"
    connection.execute(
        "INSERT INTO accounts (id, name, currency, created_at) VALUES (?, ?, ?, ?)",
        (account_id, name, currency, current_timestamp()),
    )
    return get_account(connection, account_id)


def get_account(connection: sqlite3.Connection, account_id: str) -> Account:
    row = connection.execute(f"{SELECT_ACCOUNTS} WHERE accounts.id = ?", (account_id,)).fetchone()
    if row is None:
        raise LedgerError(404, "account_not_found", f"Account '{account_id}' does not exist.")
    return Account(**row)


def list_accounts(connection: sqlite3.Connection, limit: int, offset: int) -> list[Account]:
    """Accounts in creation order."""
    rows = connection.execute(
        f"{SELECT_ACCOUNTS} ORDER BY accounts.rowid LIMIT ? OFFSET ?", (limit, offset)
    )
    return [Account(**row) for row in rows]


def list_entries(
    connection: sqlite3.Connection, account_id: str, limit: int, before_id: int | None
) -> list[Entry]:
    """One account's entries, newest first, optionally only those older than before_id."""
    get_account(connection, account_id)
    older_than = "" if before_id is None else "AND entries.id < :before_id"
    # Both joins are by primary key, so the history still reads one index range of entries.
    rows = connection.execute(
        "SELECT entries.*, transfers.description, counterparty.id AS counterparty_account, "
        "counterparty.name AS counterparty_name "
        "FROM entries "
        "JOIN transfers ON transfers.id = entries.transfer_id "
        "JOIN accounts AS counterparty ON counterparty.id = CASE "
        "WHEN entries.amount_cents < 0 THEN transfers.to_account ELSE transfers.from_account END "
        f"WHERE entries.account_id = :account_id {older_than} "
        "ORDER BY entries.id DESC LIMIT :limit",
        {"account_id": account_id, "before_id": before_id, "limit": limit},
    )
    return [Entry(**row) for row in rows]


def create_transfer(
    connection: sqlite3.Connection,
    from_account: str,
    to_account: str,
    amount_cents: int,
    description: str | None,
) -> Transfer:
    """Move money between two accounts. Must run inside db.transaction().

    Every LedgerError is raised before the first write, because the caller commits refusals
    to remember them for retries.
    """
    if not connection.in_transaction:
        # Without the write lock, two requests could both pass the balance check.
        raise RuntimeError("create_transfer must run inside a transaction")

    if from_account == to_account:
        raise LedgerError(400, "same_account", "from_account and to_account must be different.")
    sender = get_account(connection, from_account)
    receiver = get_account(connection, to_account)
    if sender.currency != receiver.currency:
        raise LedgerError(
            400,
            "currency_mismatch",
            f"Cannot transfer from a {sender.currency} account to a {receiver.currency} account.",
        )
    if sender.balance_cents < amount_cents and not sender.allow_negative:
        raise LedgerError(
            409,
            "insufficient_funds",
            f"Account '{sender.id}' has {sender.balance_cents} cents available, "
            f"but the transfer needs {amount_cents}.",
        )

    transfer = Transfer(
        id=f"txn_{uuid4().hex}",
        from_account=from_account,
        to_account=to_account,
        amount_cents=amount_cents,
        description=description,
        created_at=current_timestamp(),
    )
    connection.execute(
        "INSERT INTO transfers "
        "(id, from_account, to_account, amount_cents, description, created_at) "
        "VALUES (:id, :from_account, :to_account, :amount_cents, :description, :created_at)",
        transfer.model_dump(),
    )
    connection.executemany(
        "INSERT INTO entries (transfer_id, account_id, amount_cents, created_at) "
        "VALUES (?, ?, ?, ?)",
        [
            (transfer.id, from_account, -amount_cents, transfer.created_at),
            (transfer.id, to_account, amount_cents, transfer.created_at),
        ],
    )
    return transfer


def get_transfer(connection: sqlite3.Connection, transfer_id: str) -> Transfer:
    row = connection.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
    if row is None:
        raise LedgerError(404, "transfer_not_found", f"Transfer '{transfer_id}' does not exist.")
    return Transfer(**row)


def check_invariants(connection: sqlite3.Connection) -> Invariants:
    total = connection.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM entries").fetchone()[0]
    return Invariants(sum_of_all_entries=total, ok=total == 0)

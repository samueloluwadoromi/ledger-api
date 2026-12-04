"""Demo data, so the public API is not empty when someone opens it."""

import sqlite3

from app.db import transaction
from app.ledger import EXTERNAL_FUNDING_ID, create_account, create_transfer

# Fixed, readable ids let the examples in the docs page and README work as written.
DEMO_ACCOUNTS = [
    ("alice", "Alice"),
    ("bob", "Bob"),
    ("carol", "Carol"),
    ("merchant_co", "Merchant Co"),
    ("city_utilities", "City Utilities"),
]
DEMO_TRANSFERS = [
    (EXTERNAL_FUNDING_ID, "alice", 50_000, "Opening deposit"),
    (EXTERNAL_FUNDING_ID, "bob", 25_000, "Opening deposit"),
    (EXTERNAL_FUNDING_ID, "carol", 40_000, "Opening deposit"),
    ("alice", "merchant_co", 2_500, "Coffee beans"),
    ("bob", "alice", 2_000, "Dinner split"),
    ("bob", "merchant_co", 4_500, "Groceries"),
    (EXTERNAL_FUNDING_ID, "alice", 120_000, "Salary"),
    ("carol", "alice", 30_000, "Rent share"),
    ("alice", "city_utilities", 8_500, "Electricity bill"),
    ("carol", "merchant_co", 3_200, "Groceries"),
    ("alice", "bob", 1_500, "Concert ticket"),
    ("bob", "city_utilities", 6_000, "Water bill"),
    ("merchant_co", "city_utilities", 4_000, "Shop electricity"),
    ("carol", "bob", 1_800, "Taxi share"),
    ("alice", "merchant_co", 5_400, "Birthday gift"),
]


def seed_demo_data(connection: sqlite3.Connection) -> None:
    """Add the demo data unless the ledger already has accounts of its own."""
    with transaction(connection):
        has_accounts = connection.execute(
            "SELECT EXISTS (SELECT 1 FROM accounts WHERE id <> ?)", (EXTERNAL_FUNDING_ID,)
        ).fetchone()[0]
        if has_accounts:
            return
        for account_id, name in DEMO_ACCOUNTS:
            create_account(connection, name, "USD", account_id)
        for from_account, to_account, amount_cents, description in DEMO_TRANSFERS:
            create_transfer(connection, from_account, to_account, amount_cents, description)

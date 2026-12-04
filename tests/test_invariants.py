import random
from collections import Counter
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from helpers import balance, create_account, deposit, transfer

from app.db import connect
from app.ledger import EXTERNAL_FUNDING_ID


@pytest.mark.parametrize("seed", range(5))
def test_random_activity_keeps_the_ledger_balanced(client: TestClient, seed: int) -> None:
    """Compare the ledger with a simple independent model after 200 random requests."""
    generator = random.Random(seed)
    accounts = [create_account(client, f"Account {number}") for number in range(4)]
    expected = dict.fromkeys([EXTERNAL_FUNDING_ID, *accounts], 0)
    outcomes: Counter[str] = Counter()

    for step in range(200):
        amount_cents = generator.randint(1, 5_000)
        if generator.random() < 0.2:
            sender, receiver = EXTERNAL_FUNDING_ID, generator.choice(accounts)
            responses = [deposit(client, receiver, amount_cents, f"step-{step}")]
        else:
            sender, receiver = generator.sample(accounts, 2)
            responses = [transfer(client, sender, receiver, amount_cents, f"step-{step}")]
            if generator.random() < 0.2:
                responses.append(transfer(client, sender, receiver, amount_cents, f"step-{step}"))
                outcomes["retried"] += 1

        allowed = sender == EXTERNAL_FUNDING_ID or expected[sender] >= amount_cents
        assert {response.status_code for response in responses} == {201 if allowed else 409}
        outcomes["allowed" if allowed else "refused"] += 1
        if allowed:
            expected[sender] -= amount_cents
            expected[receiver] += amount_cents

    # Guard against a sequence so one-sided that it proves nothing.
    assert min(outcomes["allowed"], outcomes["refused"], outcomes["retried"]) >= 10

    listed = client.get("/accounts").json()
    assert {account["id"]: account["balance_cents"] for account in listed} == expected
    assert all(account["balance_cents"] >= 0 or account["allow_negative"] for account in listed)
    assert client.get("/invariants").json() == {"sum_of_all_entries": 0, "ok": True}
    with closing(connect()) as connection:
        unbalanced = connection.execute(
            "SELECT transfers.id FROM transfers "
            "LEFT JOIN entries ON entries.transfer_id = transfers.id "
            "GROUP BY transfers.id HAVING COUNT(entries.id) <> 2 OR SUM(entries.amount_cents) <> 0"
        ).fetchall()
    assert unbalanced == []


def test_invariants_endpoint_detects_a_corrupted_ledger(client: TestClient) -> None:
    alice = create_account(client, "Alice")
    deposit(client, alice, 1000)
    with closing(connect()) as connection:
        connection.execute("UPDATE entries SET amount_cents = 1001 WHERE account_id = ?", (alice,))
    assert balance(client, alice) == 1001
    assert client.get("/invariants").json() == {"sum_of_all_entries": 1, "ok": False}

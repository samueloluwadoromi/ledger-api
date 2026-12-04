from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
from helpers import balance, count_rows, create_account, deposit, transfer

REQUESTS = 50


def test_concurrent_transfers_cannot_overdraw(client: TestClient) -> None:
    """$100.00 covers exactly 20 of 50 simultaneous $5.00 transfers."""
    alice = create_account(client, "Alice")
    bob = create_account(client, "Bob")
    assert deposit(client, alice, 10_000).status_code == 201
    start_together = Barrier(REQUESTS, timeout=30)

    def send(number: int) -> str:
        start_together.wait()
        response = transfer(client, alice, bob, 500, f"race-{number}")
        return "created" if response.status_code == 201 else response.json()["error"]["code"]

    with ThreadPoolExecutor(max_workers=REQUESTS) as executor:
        outcomes = Counter(executor.map(send, range(REQUESTS)))

    assert outcomes == {"created": 20, "insufficient_funds": 30}
    assert balance(client, alice) == 0
    assert balance(client, bob) == 10_000
    assert count_rows("transfers") == 21  # the opening deposit and 20 transfers
    assert client.get("/invariants").json() == {"sum_of_all_entries": 0, "ok": True}

from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from helpers import (
    assert_error,
    balance,
    count_rows,
    create_account,
    deposit,
    key_header,
    transfer,
)

from app import db, ledger
from app.ledger import EXTERNAL_FUNDING_ID
from app.main import app
from app.models import MAX_AMOUNT_CENTS


def test_deposit_comes_from_external_funding(client: TestClient, bob: str) -> None:
    response = deposit(client, bob, 2500)
    assert response.status_code == 201
    assert response.json()["from_account"] == EXTERNAL_FUNDING_ID
    assert balance(client, bob) == 2500
    assert balance(client, EXTERNAL_FUNDING_ID) == -2500


def test_transfer_moves_money_with_two_opposite_entries(
    client: TestClient, alice: str, bob: str
) -> None:
    body = {
        "from_account": alice,
        "to_account": bob,
        "amount_cents": 400,
        "description": "Lunch",
    }
    response = client.post("/transfers", json=body, headers=key_header())
    assert response.status_code == 201
    created = response.json()
    assert {field: created[field] for field in body} == body
    assert client.get(f"/transfers/{created['id']}").json() == created

    assert balance(client, alice) == 600
    assert balance(client, bob) == 400
    with closing(db.connect()) as connection:
        rows = connection.execute(
            "SELECT account_id, amount_cents FROM entries WHERE transfer_id = ?", (created["id"],)
        ).fetchall()
    assert sorted(tuple(row) for row in rows) == sorted([(alice, -400), (bob, 400)])
    assert client.get("/invariants").json() == {"sum_of_all_entries": 0, "ok": True}


@pytest.mark.parametrize(
    "amount_cents", [0, -1, 10.5, 5.0, "5", True, None, MAX_AMOUNT_CENTS + 1, 2**64]
)
def test_invalid_amounts(client: TestClient, alice: str, bob: str, amount_cents: object) -> None:
    assert_error(transfer(client, alice, bob, amount_cents), 422, "validation_error")
    assert_error(deposit(client, bob, amount_cents), 422, "validation_error")
    assert balance(client, alice) == 1000
    assert balance(client, bob) == 0


def test_same_account(client: TestClient, alice: str) -> None:
    assert_error(transfer(client, alice, alice, 100), 400, "same_account")
    assert_error(deposit(client, EXTERNAL_FUNDING_ID, 100), 400, "same_account")


def test_unknown_accounts(client: TestClient, alice: str) -> None:
    assert_error(transfer(client, "missing", alice, 100), 404, "account_not_found")
    assert_error(transfer(client, alice, "missing", 100), 404, "account_not_found")
    assert_error(deposit(client, "missing", 100), 404, "account_not_found")


def test_unknown_transfer(client: TestClient) -> None:
    assert_error(client.get("/transfers/missing"), 404, "transfer_not_found")


def test_currency_mismatch(client: TestClient, alice: str) -> None:
    euro_account = create_account(client, "Euro", "EUR")
    assert_error(transfer(client, alice, euro_account, 100), 400, "currency_mismatch")
    assert_error(deposit(client, euro_account, 100), 400, "currency_mismatch")


def test_overdraft_is_refused_and_saves_nothing(client: TestClient, alice: str, bob: str) -> None:
    assert_error(transfer(client, alice, bob, 1001), 409, "insufficient_funds")
    assert balance(client, alice) == 1000
    assert balance(client, bob) == 0
    assert count_rows("transfers") == 1  # only Alice's opening deposit


def test_whole_balance_can_be_spent(client: TestClient, alice: str, bob: str) -> None:
    assert transfer(client, alice, bob, 1000).status_code == 201
    assert balance(client, alice) == 0
    assert_error(transfer(client, alice, bob, 1), 409, "insufficient_funds")


def test_failure_between_the_two_entries_undoes_everything(
    client: TestClient, alice: str, bob: str
) -> None:
    with closing(db.connect()) as connection:
        connection.execute(
            "CREATE TRIGGER fail_credit BEFORE INSERT ON entries WHEN NEW.amount_cents = 250 "
            "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
        )
    quiet_client = TestClient(app, raise_server_exceptions=False)
    response = transfer(quiet_client, alice, bob, 250)
    assert_error(response, 500, "internal_error")
    assert "simulated" not in response.text
    assert balance(client, alice) == 1000
    assert count_rows("transfers") == 1
    assert count_rows("entries") == 2


def test_create_transfer_requires_a_transaction(client: TestClient, alice: str, bob: str) -> None:
    with closing(db.connect()) as connection:
        with pytest.raises(RuntimeError, match="inside a transaction"):
            ledger.create_transfer(connection, alice, bob, 100, None)


def test_busy_database(
    client: TestClient, alice: str, bob: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db, "BUSY_TIMEOUT_MS", 0)
    quiet_client = TestClient(app, raise_server_exceptions=False)
    with closing(db.connect()) as connection, db.transaction(connection):
        assert_error(transfer(quiet_client, alice, bob, 100), 503, "database_busy")
    assert balance(client, alice) == 1000


def test_framework_errors_use_the_same_shape(client: TestClient) -> None:
    assert_error(client.get("/nowhere"), 404, "not_found")
    assert_error(client.delete("/accounts"), 405, "method_not_allowed")
    malformed = client.post(
        "/transfers", content="{not json", headers={"Content-Type": "application/json"}
    )
    assert_error(malformed, 422, "validation_error")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/accounts", r'{"name": "\ud800"}'),
        ("/accounts", r'{"name": "Alice", "\ud800": 1}'),
        ("/deposits", r'{"to_account": "\ud800", "amount_cents": 1}'),
        (
            "/transfers",
            r'{"from_account": "\ud800", "to_account": "external_funding", "amount_cents": 1}',
        ),
        (
            "/deposits",
            r'{"to_account": "external_funding", "amount_cents": 1, "description": "\ud800"}',
        ),
    ],
)
def test_broken_unicode_is_a_client_error(client: TestClient, path: str, body: str) -> None:
    headers = {"Content-Type": "application/json", **key_header()}
    response = client.post(path, content=body, headers=headers)
    assert_error(response, 422, "validation_error")

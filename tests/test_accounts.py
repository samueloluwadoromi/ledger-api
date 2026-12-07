import pytest
from fastapi.testclient import TestClient
from helpers import assert_error, create_account, deposit, key_header, transfer

from app.ledger import EXTERNAL_FUNDING_ID


def test_create_and_get_account(client: TestClient) -> None:
    response = client.post("/accounts", json={"name": "  Alice  "})
    assert response.status_code == 201
    account = response.json()
    assert account["id"]
    assert account["name"] == "Alice"
    assert account["currency"] == "USD"
    assert account["allow_negative"] is False
    assert account["balance_cents"] == 0
    assert client.get(f"/accounts/{account['id']}").json() == account


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "a" * 101},
        {"name": 5},
        {"name": "Alice", "currency": "usd"},
        {"name": "Alice", "currency": "USDT"},
        {"name": "Alice", "curency": "EUR"},
        {"name": "Alice", "allow_negative": True},
    ],
)
def test_create_account_rejects_invalid_body(client: TestClient, body: dict) -> None:
    assert_error(client.post("/accounts", json=body), 422, "validation_error")


def test_list_accounts_with_balances_in_creation_order(client: TestClient) -> None:
    alice = create_account(client, "Alice")
    bob = create_account(client, "Bob")
    deposit(client, bob, 700)
    accounts = client.get("/accounts").json()
    assert [(account["id"], account["balance_cents"]) for account in accounts] == [
        (EXTERNAL_FUNDING_ID, -700),
        (alice, 0),
        (bob, 700),
    ]
    page = client.get("/accounts", params={"limit": 1, "offset": 1}).json()
    assert [account["id"] for account in page] == [alice]


def test_unknown_account(client: TestClient) -> None:
    assert_error(client.get("/accounts/missing"), 404, "account_not_found")
    assert_error(client.get("/accounts/missing/entries"), 404, "account_not_found")


def test_entries_newest_first_with_paging(client: TestClient) -> None:
    alice = create_account(client, "Alice")
    bob = create_account(client, "Bob")
    deposit(client, alice, 1000)
    transfer(client, alice, bob, 300)
    transfer(client, alice, bob, 200)
    url = f"/accounts/{alice}/entries"

    entries = client.get(url).json()
    assert [entry["amount_cents"] for entry in entries] == [-200, -300, 1000]
    assert {entry["account_id"] for entry in entries} == {alice}

    first_page = client.get(url, params={"limit": 2}).json()
    assert first_page == entries[:2]
    second_page = client.get(url, params={"limit": 2, "before_id": first_page[-1]["id"]}).json()
    assert second_page == entries[2:]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"before_id": 2**63}])
def test_entries_rejects_invalid_paging(client: TestClient, params: dict) -> None:
    response = client.get(f"/accounts/{EXTERNAL_FUNDING_ID}/entries", params=params)
    assert_error(response, 422, "validation_error")


def test_entries_name_the_other_side_and_the_note(client: TestClient) -> None:
    alice = create_account(client, "Alice")
    bob = create_account(client, "Bob")
    deposit(client, alice, 1000)
    response = client.post(
        "/transfers",
        json={"from_account": alice, "to_account": bob, "amount_cents": 300, "description": "Tea"},
        headers=key_header(),
    )
    assert response.status_code == 201, response.text

    sent, deposited = client.get(f"/accounts/{alice}/entries").json()
    assert (sent["counterparty_account"], sent["counterparty_name"]) == (bob, "Bob")
    assert sent["description"] == "Tea"
    assert deposited["counterparty_account"] == EXTERNAL_FUNDING_ID
    assert deposited["counterparty_name"] == "External Funding"
    assert deposited["description"] is None

    [received] = client.get(f"/accounts/{bob}/entries").json()
    assert (received["counterparty_account"], received["amount_cents"]) == (alice, 300)

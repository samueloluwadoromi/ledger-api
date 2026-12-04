"""The demo data and the docs page, which together are the public demo."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from helpers import balance, count_rows, key_header

from app.db import connect
from app.docs import TRANSFER_EXAMPLES
from app.main import app
from app.seed import DEMO_TRANSFERS, seed_demo_data


def test_empty_ledger_is_seeded(seeded_client: TestClient) -> None:
    accounts = seeded_client.get("/accounts").json()
    assert {account["id"]: account["balance_cents"] for account in accounts} == {
        "external_funding": -235_000,
        "alice": 184_100,
        "bob": 15_800,
        "carol": 5_000,
        "merchant_co": 11_600,
        "city_utilities": 18_500,
    }
    assert seeded_client.get("/invariants").json()["ok"] is True


def test_restart_does_not_seed_twice(seeded_client: TestClient) -> None:
    with TestClient(app):
        assert count_rows("transfers") == len(DEMO_TRANSFERS)


def test_ledger_with_its_own_accounts_is_not_seeded(client: TestClient, bob: str) -> None:
    with closing(connect()) as connection:
        seed_demo_data(connection)
    assert count_rows("accounts") == 2  # external_funding and Bob


@pytest.mark.parametrize(
    ("example", "status_code"),
    [
        ("success", 201),
        ("insufficient_funds", 409),
        ("same_account", 400),
        ("fractional_amount", 422),
    ],
)
def test_docs_examples_do_what_they_say(
    seeded_client: TestClient, example: str, status_code: int
) -> None:
    body = TRANSFER_EXAMPLES[example]["value"]
    response = seeded_client.post("/transfers", json=body, headers=key_header())
    assert response.status_code == status_code
    assert balance(seeded_client, "alice") == (183_600 if status_code == 201 else 184_100)


def test_every_route_is_documented() -> None:
    schema = app.openapi()
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            assert operation["summary"] and operation["description"], (method, path)
            assert operation["tags"], (method, path)
    # FastAPI's default error shape must not appear, because this API never returns it.
    assert "HTTPValidationError" not in schema["components"]["schemas"]


def test_docs_page_and_redirect(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    redirect = client.get("/", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["location"] == "/docs"

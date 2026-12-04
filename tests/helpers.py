"""Short wrappers around the API calls that most tests need."""

import re
from contextlib import closing
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response

from app.db import connect
from app.main import app

# Errors that any URL can return, so they are not listed per route.
UNDOCUMENTED_CODES = {"not_found", "method_not_allowed", "internal_error"}


def create_account(client: TestClient, name: str = "Alice", currency: str = "USD") -> str:
    response = client.post("/accounts", json={"name": name, "currency": currency})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def key_header(key: str | None = None) -> dict[str, str]:
    """An Idempotency-Key header, unique unless a key is given."""
    return {"Idempotency-Key": key or str(uuid4())}


def deposit(
    client: TestClient, to_account: str, amount_cents: object, key: str | None = None
) -> Response:
    return client.post(
        "/deposits",
        json={"to_account": to_account, "amount_cents": amount_cents},
        headers=key_header(key),
    )


def transfer(
    client: TestClient,
    from_account: str,
    to_account: str,
    amount_cents: object,
    key: str | None = None,
) -> Response:
    return client.post(
        "/transfers",
        json={
            "from_account": from_account,
            "to_account": to_account,
            "amount_cents": amount_cents,
        },
        headers=key_header(key),
    )


def count_rows(table: str) -> int:
    with closing(connect()) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def balance(client: TestClient, account_id: str) -> int:
    return client.get(f"/accounts/{account_id}").json()["balance_cents"]


def documented_error_codes(path: str, method: str, status_code: int) -> set[str]:
    """The error codes that the docs page lists for a request."""
    for template, operations in app.openapi()["paths"].items():
        if re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", template), path):
            response = operations[method.lower()]["responses"].get(str(status_code), {})
            content = response.get("content", {}).get("application/json", {})
            return set(content.get("examples", {}))
    return set()


def assert_error(response: Response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body == {"error": {"code": code, "message": body["error"]["message"]}}
    assert body["error"]["message"]
    if code not in UNDOCUMENTED_CODES:
        request = response.request
        assert code in documented_error_codes(request.url.path, request.method, status_code)

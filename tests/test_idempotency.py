from concurrent.futures import ThreadPoolExecutor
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

from app.db import connect
from app.idempotency import hash_request
from app.main import app
from app.models import DepositCreate


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": ""}])
def test_key_is_required(client: TestClient, alice: str, bob: str, headers: dict) -> None:
    transfer_body = {"from_account": alice, "to_account": bob, "amount_cents": 100}
    deposit_body = {"to_account": bob, "amount_cents": 100}
    for path, body in [("/transfers", transfer_body), ("/deposits", deposit_body)]:
        response = client.post(path, json=body, headers=headers)
        assert_error(response, 400, "idempotency_key_missing")
    assert balance(client, bob) == 0


def test_key_length_limit(client: TestClient, alice: str, bob: str) -> None:
    assert_error(transfer(client, alice, bob, 100, "k" * 256), 422, "validation_error")
    assert transfer(client, alice, bob, 100, "k" * 255).status_code == 201


def test_retried_transfer_returns_original_and_moves_money_once(
    client: TestClient, alice: str, bob: str
) -> None:
    first = transfer(client, alice, bob, 300, "pay-1")
    retry = transfer(client, alice, bob, 300, "pay-1")
    assert first.status_code == retry.status_code == 201
    assert retry.content == first.content
    assert "Idempotent-Replayed" not in first.headers
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert balance(client, alice) == 700
    assert balance(client, bob) == 300


def test_retried_deposit_moves_money_once(client: TestClient, bob: str) -> None:
    first = deposit(client, bob, 500, "deposit-1")
    retry = deposit(client, bob, 500, "deposit-1")
    assert first.status_code == retry.status_code == 201
    assert retry.content == first.content
    assert balance(client, bob) == 500


def test_different_keys_are_different_transfers(client: TestClient, alice: str, bob: str) -> None:
    transfer(client, alice, bob, 300, "pay-1")
    transfer(client, alice, bob, 300, "pay-2")
    assert balance(client, bob) == 600


def test_same_request_in_another_json_layout_is_a_retry(
    client: TestClient, alice: str, bob: str
) -> None:
    first = transfer(client, alice, bob, 300, "pay-1")
    reordered = (
        f'{{ "description": null, "amount_cents": 300, '
        f'"to_account": "{bob}", "from_account": "{alice}" }}'
    )
    headers = {"Content-Type": "application/json", **key_header("pay-1")}
    retry = client.post("/transfers", content=reordered, headers=headers)
    assert retry.status_code == 201
    assert retry.content == first.content


def test_key_reused_for_a_different_request(client: TestClient, alice: str, bob: str) -> None:
    first = transfer(client, alice, bob, 300, "pay-1")
    assert_error(transfer(client, alice, bob, 301, "pay-1"), 422, "idempotency_key_reused")
    assert balance(client, bob) == 300
    # The mistake does not disturb the original record.
    assert transfer(client, alice, bob, 300, "pay-1").content == first.content


def test_key_reused_on_the_other_endpoint(client: TestClient, bob: str) -> None:
    deposit(client, bob, 500, "shared")
    response = transfer(client, "external_funding", bob, 500, "shared")
    assert_error(response, 422, "idempotency_key_reused")
    assert balance(client, bob) == 500


def test_identical_bodies_for_different_operations_do_not_match() -> None:
    body = DepositCreate(to_account="bob", amount_cents=500)
    assert hash_request("deposit", body) == hash_request("deposit", body)
    assert hash_request("deposit", body) != hash_request("withdrawal", body)


def test_refusal_is_replayed_even_after_funds_arrive(
    client: TestClient, alice: str, bob: str
) -> None:
    first = transfer(client, alice, bob, 5000, "pay-1")
    assert_error(first, 409, "insufficient_funds")
    deposit(client, alice, 9000)

    retry = transfer(client, alice, bob, 5000, "pay-1")
    assert_error(retry, 409, "insufficient_funds")
    assert retry.content == first.content
    assert balance(client, bob) == 0

    assert transfer(client, alice, bob, 5000, "pay-2").status_code == 201


def test_invalid_request_does_not_use_up_the_key(client: TestClient, alice: str, bob: str) -> None:
    assert_error(transfer(client, alice, bob, -1, "pay-1"), 422, "validation_error")
    assert transfer(client, alice, bob, 100, "pay-1").status_code == 201


def test_transfer_is_undone_if_its_key_cannot_be_saved(
    client: TestClient, alice: str, bob: str
) -> None:
    with closing(connect()) as connection:
        connection.execute(
            "CREATE TRIGGER fail_key BEFORE INSERT ON idempotency_keys "
            "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
        )
        quiet_client = TestClient(app, raise_server_exceptions=False)
        failed = transfer(quiet_client, alice, bob, 300, "pay-1")
        assert_error(failed, 500, "internal_error")
        assert balance(client, alice) == 1000
        assert count_rows("transfers") == 1  # only Alice's opening deposit
        connection.execute("DROP TRIGGER fail_key")

    # The failure was not stored, so the same key can be retried safely.
    assert transfer(client, alice, bob, 300, "pay-1").status_code == 201
    assert balance(client, bob) == 300


def test_simultaneous_retries_move_money_once(client: TestClient, alice: str) -> None:
    carol = create_account(client, "Carol")
    with ThreadPoolExecutor(max_workers=20) as executor:
        responses = list(
            executor.map(lambda _: transfer(client, alice, carol, 100, "pay-1"), range(20))
        )
    assert {response.status_code for response in responses} == {201}
    assert len({response.content for response in responses}) == 1
    replayed = [response for response in responses if "Idempotent-Replayed" in response.headers]
    assert len(replayed) == 19
    assert balance(client, carol) == 100

"""Makes a money-moving request safe to retry.

The first request with a given Idempotency-Key runs and its response is stored. Any retry
gets that stored response back and moves no money.
"""

import hashlib
import sqlite3
from collections.abc import Callable

from fastapi import Response
from pydantic import BaseModel

from app.db import transaction
from app.ledger import LedgerError, current_timestamp
from app.models import ErrorDetail, ErrorResponse


def hash_request(operation: str, body: BaseModel) -> str:
    """Identify what was asked for, ignoring JSON spacing and field order.

    The operation is included so that a key used for a deposit cannot match a transfer.
    """
    return hashlib.sha256(f"{operation}\n{body.model_dump_json()}".encode()).hexdigest()


def run_once(
    connection: sqlite3.Connection,
    key: str,
    operation: str,
    body: BaseModel,
    action: Callable[[], BaseModel],
) -> Response:
    """Run action and store its response, or replay the response already stored for key.

    Everything happens in one write transaction. Two simultaneous requests with the same key
    therefore run one after the other, and the second finds the first one's response.

    A refusal (LedgerError) is stored too, so action must raise it before writing anything.
    Any other failure rolls everything back and leaves the key unused.
    """
    request_hash = hash_request(operation, body)
    with transaction(connection):
        stored = connection.execute(
            "SELECT * FROM idempotency_keys WHERE key = ?", (key,)
        ).fetchone()
        if stored is not None:
            if stored["request_hash"] != request_hash:
                raise LedgerError(
                    422,
                    "idempotency_key_reused",
                    "This Idempotency-Key was already used for a different request.",
                )
            return json_response(stored["status_code"], stored["response_json"], replayed=True)

        try:
            status_code, result = 201, action()
        except LedgerError as error:
            status_code = error.status_code
            result = ErrorResponse(error=ErrorDetail(code=error.code, message=error.message))
        response_json = result.model_dump_json()
        connection.execute(
            "INSERT INTO idempotency_keys "
            "(key, request_hash, response_json, status_code, created_at) VALUES (?, ?, ?, ?, ?)",
            (key, request_hash, response_json, status_code, current_timestamp()),
        )
    return json_response(status_code, response_json, replayed=False)


def json_response(status_code: int, response_json: str, replayed: bool) -> Response:
    return Response(
        response_json,
        status_code=status_code,
        media_type="application/json",
        headers={"Idempotent-Replayed": "true"} if replayed else None,
    )

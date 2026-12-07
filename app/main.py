"""FastAPI application and routes."""

import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import Body, Depends, FastAPI, Header, Path, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import docs, ledger
from app.db import connect, init_db
from app.errors import IDEMPOTENCY_HEADER, register_error_handlers
from app.idempotency import run_once
from app.models import (
    MAX_ID_LENGTH,
    Account,
    AccountCreate,
    DepositCreate,
    Entry,
    HealthResponse,
    Invariants,
    Transfer,
    TransferCreate,
)
from app.seed import seed_demo_data


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    with closing(connect()) as connection:
        ledger.ensure_external_funding(connection)
        seed_demo_data(connection)
    yield


app = FastAPI(
    title="Ledger API",
    summary="Double-entry accounts, transfers, balances and history.",
    description=docs.API_DESCRIPTION,
    version="1.2.0",
    openapi_tags=docs.TAGS,
    swagger_ui_parameters={"tryItOutEnabled": True},
    lifespan=lifespan,
)
register_error_handlers(app)

STATIC_DIRECTORY = FilePath(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), name="static")
# The page loads only its own files and talks only to this API. The /docs page loads its
# scripts from a CDN, so this policy is set on the page alone, not on every response.
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def get_connection() -> Iterator[sqlite3.Connection]:
    """One database connection per request."""
    with closing(connect()) as connection:
        yield connection


Connection = Annotated[sqlite3.Connection, Depends(get_connection)]
# No example value: the docs page would pre-fill it, and visitors would share one key.
IdempotencyKey = Annotated[
    str,
    Header(
        alias=IDEMPOTENCY_HEADER,
        min_length=1,
        max_length=255,
        description=docs.IDEMPOTENCY_KEY_DESCRIPTION,
    ),
]
AccountIdPath = Annotated[
    str, Path(max_length=MAX_ID_LENGTH, description="The account's id.", examples=["alice"])
]
TransferIdPath = Annotated[
    str,
    Path(
        max_length=MAX_ID_LENGTH,
        description="Copy one from a transfer response or from an account's history.",
    ),
]
PageLimit = Annotated[int, Query(ge=1, le=200, description="Most items to return.")]
# Upper bound: the largest integer SQLite can hold.
MAX_POSITION = 2**63 - 1


# HEAD too, so link checkers and uptime monitors that send it see the page exists.
@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def web_page() -> FileResponse:
    """The web page for people. Programs use the API below, documented at /docs."""
    return FileResponse(STATIC_DIRECTORY / "index.html", headers=PAGE_HEADERS)


@app.get(
    "/accounts",
    tags=["Accounts"],
    summary="List accounts with balances",
    description="Accounts in the order they were created. `external_funding` is where deposits "
    "come from, so its balance is negative.",
    responses=docs.error_responses(docs.INVALID_REQUEST),
)
def list_accounts(
    connection: Connection,
    limit: PageLimit = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_POSITION, description="Accounts to skip.")] = 0,
) -> list[Account]:
    return ledger.list_accounts(connection, limit, offset)


@app.post(
    "/accounts",
    status_code=201,
    tags=["Accounts"],
    summary="Create an account",
    description="The new account starts at 0. Use the returned `id` in deposits and transfers.",
    responses=docs.error_responses(docs.INVALID_REQUEST, docs.DATABASE_BUSY),
)
def create_account(body: AccountCreate, connection: Connection) -> Account:
    return ledger.create_account(connection, body.name, body.currency)


@app.get(
    "/accounts/{account_id}",
    tags=["Accounts"],
    summary="Get one account and its balance",
    description="The balance is calculated from the account's entries on every request.",
    responses=docs.error_responses(docs.ACCOUNT_NOT_FOUND, docs.INVALID_REQUEST),
)
def get_account(account_id: AccountIdPath, connection: Connection) -> Account:
    return ledger.get_account(connection, account_id)


@app.get(
    "/accounts/{account_id}/entries",
    tags=["Accounts"],
    summary="Get an account's history, newest first",
    description="To get the next page, pass the last `id` you received as `before_id`.",
    responses=docs.error_responses(docs.ACCOUNT_NOT_FOUND, docs.INVALID_REQUEST),
)
def list_entries(
    account_id: AccountIdPath,
    connection: Connection,
    limit: PageLimit = 50,
    before_id: Annotated[
        int | None,
        Query(ge=0, le=MAX_POSITION, description="Return only entries older than this id."),
    ] = None,
) -> list[Entry]:
    return ledger.list_entries(connection, account_id, limit, before_id)


@app.post(
    "/transfers",
    status_code=201,
    response_model=Transfer,
    tags=["Transfers"],
    summary="Move money between two accounts",
    description="The balance check and both entries happen in one database transaction, so "
    "simultaneous transfers can never overdraw an account." + docs.IDEMPOTENCY_NOTES,
    responses=docs.REPLAYED_HEADER
    | docs.error_responses(docs.INSUFFICIENT_FUNDS, *docs.MOVE_MONEY_ERRORS),
)
def create_transfer(
    body: Annotated[TransferCreate, Body(openapi_examples=docs.TRANSFER_EXAMPLES)],
    idempotency_key: IdempotencyKey,
    connection: Connection,
) -> Response:
    return run_once(
        connection,
        idempotency_key,
        "transfer",
        body,
        lambda: ledger.create_transfer(connection, **body.model_dump()),
    )


@app.get(
    "/transfers/{transfer_id}",
    tags=["Transfers"],
    summary="Get one transfer",
    description="Deposits are transfers too, so they can also be looked up here.",
    responses=docs.error_responses(docs.TRANSFER_NOT_FOUND, docs.INVALID_REQUEST),
)
def get_transfer(transfer_id: TransferIdPath, connection: Connection) -> Transfer:
    return ledger.get_transfer(connection, transfer_id)


@app.post(
    "/deposits",
    status_code=201,
    response_model=Transfer,
    tags=["Transfers"],
    summary="Add money to an account",
    description="A shortcut for a transfer from `external_funding`, the one account that may go "
    "below zero." + docs.IDEMPOTENCY_NOTES,
    responses=docs.REPLAYED_HEADER | docs.error_responses(*docs.MOVE_MONEY_ERRORS),
)
def create_deposit(
    body: DepositCreate, idempotency_key: IdempotencyKey, connection: Connection
) -> Response:
    return run_once(
        connection,
        idempotency_key,
        "deposit",
        body,
        lambda: ledger.create_transfer(
            connection, from_account=ledger.EXTERNAL_FUNDING_ID, **body.model_dump()
        ),
    )


@app.get(
    "/invariants",
    tags=["System"],
    summary="Prove that the ledger balances",
    description="Adds up every entry in the system. Money only ever moves between accounts, so "
    "the answer must be 0.",
)
def get_invariants(connection: Connection) -> Invariants:
    return ledger.check_invariants(connection)


@app.get(
    "/health",
    tags=["System"],
    summary="Check that the service is running",
    description="Used by the hosting platform to see whether the service is up.",
)
def get_health() -> HealthResponse:
    return HealthResponse()

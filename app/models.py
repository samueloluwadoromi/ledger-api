"""Pydantic request and response models."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# $1,000,000.00. Keeps every balance far below SQLite's 64-bit integer limit.
MAX_AMOUNT_CENTS = 100_000_000
MAX_ID_LENGTH = 64

# strict: 5.0, "5" and true are rejected instead of being converted to an integer.
AmountCents = Annotated[
    int,
    Field(
        strict=True,
        gt=0,
        le=MAX_AMOUNT_CENTS,
        description="Whole cents, so 500 means $5.00. At most $1,000,000.00.",
        examples=[500],
    ),
]
AccountName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    Field(description="Display name.", examples=["Dave"]),
]
AccountId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_ID_LENGTH)]
CurrencyCode = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Z]{3}$"),
    Field(
        description="Three-letter code. Only USD accounts can receive deposits.", examples=["USD"]
    ),
]
Description = Annotated[
    str,
    StringConstraints(max_length=200),
    Field(description="Optional note.", examples=["Lunch"]),
]
Timestamp = Annotated[
    str, Field(description="UTC, ISO 8601.", examples=["2026-01-15T09:30:00.000000+00:00"])
]
TransferId = Annotated[str, Field(examples=["txn_3f2b8c1d9e7a4f60b5c2d8e1a9f04b76"])]
SignedCents = Annotated[
    int, Field(description="Negative when money leaves the account.", examples=[-500])
]


class RequestModel(BaseModel):
    # A misspelled optional field must fail loudly, not fall back to its default.
    model_config = ConfigDict(extra="forbid")


class AccountCreate(RequestModel):
    name: AccountName
    currency: CurrencyCode = "USD"


class DepositCreate(RequestModel):
    to_account: Annotated[AccountId, Field(description="Receives it.", examples=["alice"])]
    amount_cents: AmountCents
    description: Description | None = None


class TransferCreate(DepositCreate):
    from_account: Annotated[AccountId, Field(description="Pays it.", examples=["bob"])]


class Account(BaseModel):
    id: Annotated[str, Field(examples=["alice"])]
    name: Annotated[str, Field(examples=["Alice"])]
    currency: Annotated[str, Field(examples=["USD"])]
    allow_negative: Annotated[
        bool, Field(description="True only for `external_funding`.", examples=[False])
    ]
    balance_cents: Annotated[
        int, Field(description="The sum of the account's entries.", examples=[184100])
    ]
    created_at: Timestamp


class Transfer(BaseModel):
    id: TransferId
    from_account: Annotated[str, Field(examples=["alice"])]
    to_account: Annotated[str, Field(examples=["bob"])]
    amount_cents: Annotated[int, Field(examples=[500])]
    description: Annotated[str | None, Field(examples=["Lunch"])]
    created_at: Timestamp


class Entry(BaseModel):
    id: Annotated[int, Field(examples=[31])]
    transfer_id: TransferId
    account_id: Annotated[str, Field(examples=["alice"])]
    amount_cents: SignedCents
    counterparty_account: Annotated[
        str,
        Field(
            description="The other side: who was paid, or who paid. `external_funding` for a "
            "deposit.",
            examples=["merchant_co"],
        ),
    ]
    counterparty_name: Annotated[str, Field(examples=["Merchant Co"])]
    description: Annotated[
        str | None, Field(description="The transfer's note.", examples=["Lunch"])
    ]
    created_at: Timestamp


class Invariants(BaseModel):
    sum_of_all_entries: Annotated[int, Field(description="Always 0.", examples=[0])]
    ok: Annotated[bool, Field(description="True when the sum is 0.", examples=[True])]


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ErrorDetail(BaseModel):
    code: Annotated[str, Field(description="Stable name for programs to check.")]
    message: Annotated[str, Field(description="Explanation for people.")]


class ErrorResponse(BaseModel):
    error: ErrorDetail

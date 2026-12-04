"""Text and examples for the Swagger page at /docs, which is the public demo."""

from http import HTTPStatus
from typing import Any

from app.models import MAX_AMOUNT_CENTS, ErrorResponse

API_DESCRIPTION = """
A small **double-entry ledger**. Every transfer writes two entries, one negative and one
positive, so all entries in the system always add up to zero.

### Try it in one minute
1. **GET /accounts**: see the demo accounts, such as `alice`, `bob` and `merchant_co`.
2. **POST /transfers**: type any unique text as the `Idempotency-Key` and execute.
3. Execute again without changing anything. You get the *same* transfer back, and no more
   money moves.
4. Pick the *not enough money* example, use a new key, and see the transfer refused.
5. **GET /invariants**: the ledger still adds up to zero.

### Good to know
- Amounts are whole **cents**: `500` means $5.00.
- Every error looks like `{"error": {"code": "...", "message": "..."}}`.
- This is a shared public demo, so please don't enter personal information.
  Demo data resets and reseeds on restart.
"""

TAGS = [
    {"name": "Accounts", "description": "Create accounts and read balances and history."},
    {"name": "Transfers", "description": "Move money. Every request here is safe to retry."},
    {"name": "System", "description": "Service health and the proof that the ledger balances."},
]

IDEMPOTENCY_KEY_DESCRIPTION = (
    "Any text that is unique to this request, up to 255 characters, such as `your-name-1`. "
    "Reuse it only to retry the same request."
)

IDEMPOTENCY_NOTES = """

**Retries:** repeating a request with the same `Idempotency-Key` returns the original response,
marked with an `Idempotent-Replayed: true` header, and moves no money. This includes refusals:
to try a refused request again, use a new key. Using a key for a *different* request is an error.
"""

TRANSFER_EXAMPLES: dict[str, Any] = {
    "success": {
        "summary": "Alice pays Bob $5.00",
        "value": {
            "from_account": "alice",
            "to_account": "bob",
            "amount_cents": 500,
            "description": "Lunch",
        },
    },
    "insufficient_funds": {
        "summary": "Refused: not enough money (409)",
        "value": {
            "from_account": "bob",
            "to_account": "alice",
            "amount_cents": MAX_AMOUNT_CENTS,
        },
    },
    "same_account": {
        "summary": "Refused: sender and receiver are the same (400)",
        "value": {"from_account": "alice", "to_account": "alice", "amount_cents": 500},
    },
    "fractional_amount": {
        "summary": "Refused: cents must be a whole number (422)",
        "value": {"from_account": "alice", "to_account": "bob", "amount_cents": 10.5},
    },
}

ErrorExample = tuple[int, str, str]

ACCOUNT_NOT_FOUND: ErrorExample = (
    404,
    "account_not_found",
    "Account 'dave' does not exist.",
)
TRANSFER_NOT_FOUND: ErrorExample = (
    404,
    "transfer_not_found",
    "Transfer 'txn_123' does not exist.",
)
INVALID_REQUEST: ErrorExample = (
    422,
    "validation_error",
    "body.amount_cents: Input should be greater than 0",
)
DATABASE_BUSY: ErrorExample = (
    503,
    "database_busy",
    "The ledger is busy and nothing was saved. Please retry.",
)
MOVE_MONEY_ERRORS: list[ErrorExample] = [
    (
        400,
        "idempotency_key_missing",
        "This request needs an Idempotency-Key header with a unique value.",
    ),
    (400, "same_account", "from_account and to_account must be different."),
    (400, "currency_mismatch", "Cannot transfer from a USD account to a EUR account."),
    ACCOUNT_NOT_FOUND,
    INVALID_REQUEST,
    (
        422,
        "idempotency_key_reused",
        "This Idempotency-Key was already used for a different request.",
    ),
    DATABASE_BUSY,
]
INSUFFICIENT_FUNDS: ErrorExample = (
    409,
    "insufficient_funds",
    "Account 'bob' has 15800 cents available, but the transfer needs 100000000.",
)

REPLAYED_HEADER: dict[int | str, dict[str, Any]] = {
    201: {
        "headers": {
            "Idempotent-Replayed": {
                "description": "`true` when this is the stored response to an earlier request.",
                "schema": {"type": "string"},
            }
        }
    }
}


def error_responses(*errors: ErrorExample) -> dict[int | str, dict[str, Any]]:
    """Document errors in this API's own shape, with one example per error code."""
    responses: dict[int | str, dict[str, Any]] = {}
    for status_code, code, message in errors:
        response = responses.setdefault(
            status_code,
            {
                "model": ErrorResponse,
                "description": HTTPStatus(status_code).phrase,
                "content": {"application/json": {"examples": {}}},
            },
        )
        response["content"]["application/json"]["examples"][code] = {
            "summary": code,
            "value": {"error": {"code": code, "message": message}},
        }
    return responses

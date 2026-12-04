"""Turns every failure into the same {"error": {"code", "message"}} shape."""

import sqlite3
from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.ledger import LedgerError
from app.models import ErrorDetail, ErrorResponse

IDEMPOTENCY_HEADER = "Idempotency-Key"


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status_code, headers=headers)


def handle_ledger_error(_: Request, error: LedgerError) -> JSONResponse:
    return error_response(error.status_code, error.code, error.message)


def handle_validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    for problem in error.errors():
        if problem["loc"] == ("header", IDEMPOTENCY_HEADER) and problem["type"] in (
            "missing",
            "string_too_short",
        ):
            return error_response(
                400,
                "idempotency_key_missing",
                f"This request needs an {IDEMPOTENCY_HEADER} header with a unique value.",
            )
    problems = [
        f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
        for problem in error.errors()
    ]
    return error_response(422, "validation_error", "; ".join(problems))


def handle_http_error(_: Request, error: HTTPException) -> JSONResponse:
    """Errors raised by the framework itself, such as an unknown URL."""
    code = HTTPStatus(error.status_code).name.lower()
    return error_response(error.status_code, code, str(error.detail), error.headers)


def handle_unexpected_error(_: Request, error: Exception) -> JSONResponse:
    """The server log gets the traceback. The caller gets no internal details."""
    if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
        return error_response(
            503, "database_busy", "The ledger is busy and nothing was saved. Please retry."
        )
    return error_response(500, "internal_error", "Something went wrong on the server.")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(LedgerError, handle_ledger_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(HTTPException, handle_http_error)
    app.add_exception_handler(Exception, handle_unexpected_error)

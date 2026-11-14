"""Application errors and the handlers that render them as {"error": {"code", "message"}}.

The database enforces the data rules. Any violation that reaches the API is translated into
a clean HTTP response here.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas import ErrorBody, ErrorResponse

_HTTP_ERROR_CODES = {
    404: "not_found",
    405: "method_not_allowed",
}

# SQLSTATE -> (HTTP status, error code, message)
_SQLSTATE_ERRORS: dict[str, tuple[int, str, str]] = {
    "23505": (409, "conflict", "This record already exists"),
    "23503": (409, "invalid_reference", "This record refers to something that does not exist"),
    "23514": (422, "constraint_violation", "A value is not allowed"),
    "23502": (422, "missing_value", "A required value is missing"),
}


class AppError(Exception):
    """An expected failure that should reach the client as a clean JSON error."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """Document the given error statuses in OpenAPI with the shared error model."""
    return {status_code: {"model": ErrorResponse} for status_code in status_codes}


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(status_code=status_code, content=body.model_dump())


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return _error_response(exc.status_code, exc.code, exc.message)


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_ERROR_CODES.get(exc.status_code, "http_error")
    return _error_response(exc.status_code, code, str(exc.detail))


def _describe_validation_error(error: dict[str, Any]) -> str:
    """Name the field and the problem. Never include the submitted value."""
    location = [str(part) for part in error["loc"] if part not in ("body", "query", "path")]
    field = ".".join(location)
    return f"{field}: {error['msg']}" if field else str(error["msg"])


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    message = "; ".join(_describe_validation_error(error) for error in exc.errors())
    return _error_response(422, "validation_error", message)


def describe_integrity_error(exc: DBAPIError) -> tuple[int, str, str]:
    """Translate a constraint violation into (HTTP status, error code, message)."""
    sqlstate = getattr(exc.orig, "sqlstate", None)
    return _SQLSTATE_ERRORS.get(sqlstate, (409, "conflict", "The request conflicts with saved data"))


async def _handle_integrity_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, IntegrityError)
    return _error_response(*describe_integrity_error(exc))


async def _handle_data_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DataError)
    return _error_response(422, "invalid_value", "A value is out of range or badly formatted")


async def _handle_database_down(_: Request, exc: Exception) -> JSONResponse:
    return _error_response(503, "database_unavailable", "The database is unavailable")


async def _handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    return _error_response(500, "internal_error", "Something went wrong")


def register_error_handlers(app: FastAPI) -> None:
    """Attach the JSON error handlers to the application."""
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(IntegrityError, _handle_integrity_error)
    app.add_exception_handler(DataError, _handle_data_error)
    app.add_exception_handler(OperationalError, _handle_database_down)
    app.add_exception_handler(Exception, _handle_unexpected_error)

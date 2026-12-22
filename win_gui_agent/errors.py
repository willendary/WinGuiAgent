# -*- coding: utf-8 -*-
"""Standardized error hierarchy and machine-readable error serialization for WinGuiAgent."""
from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    INTERNAL_ERROR = "INTERNAL_ERROR"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    UNAUTHORIZED = "UNAUTHORIZED"
    POLICY_DENIED = "POLICY_DENIED"
    PATH_NOT_ALLOWED = "PATH_NOT_ALLOWED"
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_LIMIT_EXCEEDED = "SESSION_LIMIT_EXCEEDED"
    WINDOW_NOT_FOUND = "WINDOW_NOT_FOUND"
    ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
    PROCESS_NOT_RUNNING = "PROCESS_NOT_RUNNING"
    TIMEOUT = "TIMEOUT"
    UIPI_BLOCKED = "UIPI_BLOCKED"
    CAPTURE_FAILED = "CAPTURE_FAILED"
    CRASH_DETECTED = "CRASH_DETECTED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    TASK_CANCELLED = "TASK_CANCELLED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    PROMPT_INJECTION_BLOCKED = "PROMPT_INJECTION_BLOCKED"
    PLUGIN_ERROR = "PLUGIN_ERROR"


class WinGuiError(Exception):
    """Base structured exception carrying semantic code, HTTP status, retryability, and agent hints."""

    default_code: ErrorCode = ErrorCode.INTERNAL_ERROR
    default_http_status: int = 500
    default_retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode | None = None,
        http_status: int | None = None,
        retryable: bool | None = None,
        hint: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = code or self.default_code
        self.http_status = int(http_status if http_status is not None else self.default_http_status)
        self.retryable = bool(self.default_retryable if retryable is None else retryable)
        self.hint = hint
        self.details = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "error": self.message,
            "error_type": type(self).__name__,
            "error_code": str(self.code),
            "http_status": self.http_status,
            "retryable": self.retryable,
        }
        if self.hint:
            out["hint"] = self.hint
        if self.details:
            out["details"] = self.details
        return out


class InvalidArgumentError(WinGuiError, ValueError):
    default_code = ErrorCode.INVALID_ARGUMENT
    default_http_status = 400


class UnauthorizedError(WinGuiError, PermissionError):
    default_code = ErrorCode.UNAUTHORIZED
    default_http_status = 401


class PolicyDeniedError(WinGuiError, PermissionError):
    default_code = ErrorCode.POLICY_DENIED
    default_http_status = 403


class PathNotAllowedError(WinGuiError, PermissionError):
    default_code = ErrorCode.PATH_NOT_ALLOWED
    default_http_status = 403


class SessionNotFoundError(WinGuiError, KeyError):
    default_code = ErrorCode.SESSION_NOT_FOUND
    default_http_status = 404

    def __str__(self) -> str:
        return self.message


class SessionLimitError(WinGuiError, RuntimeError):
    default_code = ErrorCode.SESSION_LIMIT_EXCEEDED
    default_http_status = 429
    default_retryable = True


class WindowNotFoundError(WinGuiError, RuntimeError):
    default_code = ErrorCode.WINDOW_NOT_FOUND
    default_http_status = 404
    default_retryable = True


class ElementNotFoundError(WinGuiError, RuntimeError):
    default_code = ErrorCode.ELEMENT_NOT_FOUND
    default_http_status = 404
    default_retryable = True


class ProcessNotRunningError(WinGuiError, RuntimeError):
    default_code = ErrorCode.PROCESS_NOT_RUNNING
    default_http_status = 409


class ActionTimeoutError(WinGuiError, TimeoutError):
    default_code = ErrorCode.TIMEOUT
    default_http_status = 408
    default_retryable = True


class UipiBlockedError(WinGuiError, PermissionError):
    default_code = ErrorCode.UIPI_BLOCKED
    default_http_status = 403


class CaptureFailedError(WinGuiError, RuntimeError):
    default_code = ErrorCode.CAPTURE_FAILED
    default_http_status = 500
    default_retryable = True


class CrashDetectedError(WinGuiError, RuntimeError):
    default_code = ErrorCode.CRASH_DETECTED
    default_http_status = 409


class PayloadTooLargeError(WinGuiError, ValueError):
    default_code = ErrorCode.PAYLOAD_TOO_LARGE
    default_http_status = 413


class UnsupportedMediaTypeError(WinGuiError, ValueError):
    default_code = ErrorCode.UNSUPPORTED_MEDIA_TYPE
    default_http_status = 415


class ApprovalRequiredError(WinGuiError, PermissionError):
    default_code = ErrorCode.APPROVAL_REQUIRED
    default_http_status = 403


class PromptInjectionError(WinGuiError, PermissionError):
    default_code = ErrorCode.PROMPT_INJECTION_BLOCKED
    default_http_status = 403


class ProviderError(WinGuiError, RuntimeError):
    default_code = ErrorCode.PROVIDER_ERROR
    default_http_status = 502
    default_retryable = True


class PluginError(WinGuiError, RuntimeError):
    default_code = ErrorCode.PLUGIN_ERROR
    default_http_status = 500


def serialize_error(exc: BaseException) -> tuple[int, dict[str, Any]]:
    """Convert any exception into a consistent (http_status, ErrorPayload) pair."""
    if isinstance(exc, WinGuiError):
        return exc.http_status, exc.to_dict()
    if isinstance(exc, TimeoutError):
        e = ActionTimeoutError(str(exc))
        return e.http_status, e.to_dict()
    if isinstance(exc, FileNotFoundError):
        return 404, {
            "error": str(exc),
            "error_type": type(exc).__name__,
            "error_code": str(ErrorCode.INVALID_ARGUMENT),
            "http_status": 404,
            "retryable": False,
        }
    if isinstance(exc, PermissionError):
        return 403, {
            "error": str(exc),
            "error_type": type(exc).__name__,
            "error_code": str(ErrorCode.POLICY_DENIED),
            "http_status": 403,
            "retryable": False,
        }
    if isinstance(exc, ValueError):
        return 400, {
            "error": str(exc),
            "error_type": type(exc).__name__,
            "error_code": str(ErrorCode.INVALID_ARGUMENT),
            "http_status": 400,
            "retryable": False,
        }
    if isinstance(exc, KeyError):
        return 400, {
            "error": f"Campo obrigatorio ausente: {exc}",
            "error_type": type(exc).__name__,
            "error_code": str(ErrorCode.INVALID_ARGUMENT),
            "http_status": 400,
            "retryable": False,
        }
    return 500, {
        "error": str(exc),
        "error_type": type(exc).__name__,
        "error_code": str(ErrorCode.INTERNAL_ERROR),
        "http_status": 500,
        "retryable": False,
    }

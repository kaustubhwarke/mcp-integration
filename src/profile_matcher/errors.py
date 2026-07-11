"""Typed error hierarchy and JSON-RPC 2.0 error mapping.

The MCP transport is JSON-RPC 2.0, whose error object requires an integer ``code`` and
a human ``message`` (`spec §5.1 <https://www.jsonrpc.org/specification#error_object>`_).
We map every domain error to the correct code so clients can branch programmatically
instead of string-matching messages — the same principle applied to the agent side.

JSON-RPC reserved codes:
  -32700 parse error, -32600 invalid request, -32601 method not found,
  -32602 invalid params, -32603 internal error, -32000..-32099 server-defined.
"""

from __future__ import annotations

from dataclasses import dataclass

# --- JSON-RPC standard codes ------------------------------------------------ #
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603

# --- Server-defined codes (in the -32000..-32099 reserved band) ------------- #
ERR_PATH_NOT_ALLOWED = -32001  # path escapes the sandbox root
ERR_NOT_FOUND = -32002  # file/dir does not exist
ERR_TOO_LARGE = -32003  # payload exceeds a configured guardrail
ERR_UNSUPPORTED = -32004  # unsupported file type / operation
ERR_TIMEOUT = -32005  # watch/operation timed out
ERR_UPSTREAM = -32010  # a downstream provider (LLM/embedding/store) failed


class ProfileMatcherError(Exception):
    """Base class for all domain errors.

    Carries a JSON-RPC ``code`` so the MCP layer can serialise it faithfully, and an
    optional ``data`` payload for structured client-side handling.
    """

    code: int = JSONRPC_INTERNAL_ERROR

    def __init__(self, message: str, *, data: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.data = data or {}

    def to_jsonrpc(self) -> dict:
        """Serialise to a JSON-RPC 2.0 error object."""

        return {"code": self.code, "message": self.message, "data": self.data}


class InvalidParamsError(ProfileMatcherError):
    code = JSONRPC_INVALID_PARAMS


class PathNotAllowedError(ProfileMatcherError):
    """Requested path resolves outside the configured sandbox root."""

    code = ERR_PATH_NOT_ALLOWED


class NotFoundError(ProfileMatcherError):
    code = ERR_NOT_FOUND


class PayloadTooLargeError(ProfileMatcherError):
    code = ERR_TOO_LARGE


class UnsupportedError(ProfileMatcherError):
    code = ERR_UNSUPPORTED


class OperationTimeoutError(ProfileMatcherError):
    code = ERR_TIMEOUT


class UpstreamProviderError(ProfileMatcherError):
    """A retryable failure from an external dependency (LLM, embeddings, store)."""

    code = ERR_UPSTREAM


@dataclass(frozen=True)
class ToolError:
    """Structured, serialisable tool-error payload returned inside tool results.

    MCP tools return their errors as *content* (with ``isError=True``) rather than
    raising across the RPC boundary, so the agent sees a first-class, inspectable
    object instead of an opaque transport fault.
    """

    code: int
    message: str
    kind: str

    @classmethod
    def from_exc(cls, exc: Exception) -> "ToolError":
        if isinstance(exc, ProfileMatcherError):
            return cls(code=exc.code, message=exc.message, kind=type(exc).__name__)
        return cls(code=JSONRPC_INTERNAL_ERROR, message=str(exc), kind=type(exc).__name__)

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "kind": self.kind}}

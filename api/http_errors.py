"""Client-safe HTTP error shaping shared by the FastAPI routers.

Four rules are enforced here (S0-2B, tightened in S0-2C):

1. A deliberate :class:`fastapi.HTTPException` is never re-wrapped as a 500.
   Starlette's ``HTTPException`` derives from ``Exception``, so a bare
   ``except Exception`` swallows it unless it is re-raised first.
2. An unexpected exception never hands its ``str()`` — paths, DSNs, upstream
   payloads, credentials — back to the client. The caller gets a stable
   message; the diagnostic detail stays server-side.
3. The server log records the operation name, the exception *type* and the
   call chain (``module.py:line:function``). It deliberately does **not**
   record the exception message, the upstream response, request headers or
   local variables: provider SDKs routinely embed base URLs and auth headers
   in their error strings, and a regex is not a sufficient guarantee for
   arbitrary text.
4. :func:`redact_secrets` remains available as a defence-in-depth helper for
   the rare places that must log a first-party message. It covers both
   ``key=value`` and JSON / Python-dict forms (``"api_key": "..."``).

This module intentionally has no FastAPI app dependency (only
``HTTPException``) so routers, services and tests can share it.
"""
from __future__ import annotations

import logging
import os
import re
import traceback
from typing import NoReturn, Pattern, Sequence, Tuple

from fastapi import HTTPException

#: Stable, non-revealing text for unexpected internal failures.
INTERNAL_ERROR_MESSAGE = "服务器内部错误，操作未完成；详情已记录在服务端日志。"

#: Stable text for a missing runtime dependency (kept verbatim from the
#: original endpoints so existing clients and docs stay accurate).
RUNTIME_DEPENDENCY_TEMPLATE = (
    "运行依赖未安装: {name}. 请先执行 pip install -r requirements.txt"
)

#: Credential-shaped field names. Kept as one fragment so the quoted
#: (JSON / dict) and unquoted (env / query / prose) rules stay in sync.
_CREDENTIAL_KEY = (
    r"(?:api[_-]?key|apikey|x-api-key|access[_-]?token|auth[_-]?token|"
    r"refresh[_-]?token|id[_-]?token|session[_-]?token|token|"
    r"client[_-]?secret|secret|password|passwd|pwd|credential)"
)

#: Ordered ``(pattern, replacement)`` pairs applied before anything is logged.
#: Replacement keeps the field *name* so the log still says which value was
#: stripped without publishing the value itself.
_REDACTIONS: Sequence[Tuple[Pattern[str], str]] = (
    # JSON / Python-dict form, with optional quotes on either side:
    #   {"api_key": "sk-..."}   {'password': 'hunter2'}
    (
        re.compile(
            rf"""(?i)(["']?{_CREDENTIAL_KEY}["']?\s*[:=]\s*)(["'])([^"'\r\n]*)\2"""
        ),
        r"\1\2***\2",
    ),
    # Unquoted form: env line, query string, prose.
    (
        re.compile(rf"(?i)\b({_CREDENTIAL_KEY})\b\s*[:=]\s*\S+"),
        r"\1=***",
    ),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{4,}"), "Bearer ***"),
    # NOTE: ``Basic <blob>`` is deliberately not matched: ordinary prose such
    # as "Basic authentication" would be masked, and the fixed client text /
    # message-free log already keep such headers out of responses and logs.
    # Any scheme with inline credentials: https://user:pw@, postgres://u:p@, ...
    (re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s/@:]+:[^\s/@]+@"), "***://***:***@"),
    (re.compile(r"\b(?:sk-|ghp_|gho_|ghs_|AIza|xox[baprs]-)[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"\b(?:neo4j\+s|neo4j|bolt)://[^\s\"']+"), "***://***"),
)


def redact_secrets(text: str) -> str:
    """Return ``text`` with credential-shaped substrings masked.

    Pure function; safe to call on log lines, first-party error messages and
    model-provider error strings. It is a defence-in-depth helper, not the
    primary guarantee: unexpected exception text is never sent to clients and
    is never written to the log (see :func:`log_exception`).
    """
    if not text:
        return ""
    redacted = text
    for pattern, replacement in _REDACTIONS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def _call_chain(exc: BaseException, limit: int = 8) -> str:
    """Compact ``file.py:line:function`` chain; no paths, no messages.

    Only the basename is kept so an operator still sees the failing seam
    without the account name baked into an absolute Windows/macOS path.
    """
    frames = traceback.extract_tb(exc.__traceback__)[-limit:]
    if not frames:
        return "(no frames)"
    return " <- ".join(
        f"{os.path.basename(frame.filename)}:{frame.lineno}:{frame.name}"
        for frame in frames
    )


def log_exception(logger: logging.Logger, context: str, exc: BaseException) -> None:
    """Log operation, exception type and call chain — never the message.

    ``context`` should name the operation (for example
    ``"POST /api/posts/generate"``) so one log line identifies the failing
    seam without echoing the request body.
    """
    logger.error(
        "%s failed: %s | chain: %s",
        context,
        type(exc).__name__,
        _call_chain(exc),
    )


def fail_internal(
    exc: BaseException, *, logger: logging.Logger, context: str
) -> NoReturn:
    """Log ``exc`` server-side and raise a stable 500.

    Always raises, so call sites use it as the final ``except`` branch and do
    not need a following ``raise``. The client never sees ``str(exc)``.
    """
    log_exception(logger, context, exc)
    raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE) from exc


def dependency_unavailable(exc: ModuleNotFoundError) -> HTTPException:
    """Build the 503 for a missing import, naming only the missing module."""
    name = (exc.name or "").strip() or "unknown"
    return HTTPException(
        status_code=503,
        detail=RUNTIME_DEPENDENCY_TEMPLATE.format(name=name),
    )

"""Short bounded retries for idempotent public GETs. Respect upstream limits and access decisions."""
from __future__ import annotations

from http.client import IncompleteRead
import ssl
from time import sleep
from urllib.error import HTTPError, URLError


def retryable(error):
    if isinstance(error, HTTPError):
        # Service-level backoff, access limits, 304, and gone responses are handled by the caller.
        return error.code in {408, 500, 502, 504} and not (error.headers or {}).get("Retry-After")
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False
    return isinstance(reason, (ConnectionError, TimeoutError, ssl.SSLEOFError, EOFError, IncompleteRead)) or (
        isinstance(error, URLError) and isinstance(reason, OSError))


def public_get(operation, delays=(1,), *, on_retry=None):
    """Retry a broken connection or transient gateway error only, including a partial read."""
    for attempt in range(len(delays) + 1):
        try:
            return operation()
        except (OSError, EOFError, IncompleteRead) as exc:
            if attempt == len(delays) or not retryable(exc):
                if isinstance(exc, (EOFError, IncompleteRead)):
                    raise OSError("incomplete public response") from exc
                raise
            if on_retry:
                on_retry(attempt + 1, exc)
            if isinstance(exc, HTTPError):
                exc.close()
            sleep(delays[attempt])

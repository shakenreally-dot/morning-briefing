"""Short bounded retries for idempotent public GETs. Respect upstream limits and access decisions."""
from __future__ import annotations

from http.client import IncompleteRead
import re
import ssl
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


# Dot declined two documentation sources and later a request for X media.
# Avoid outbound requests to those sources, including redirects and retries.
HELD_HOSTS = frozenset({'api-docs.deepseek.com', 'platform.minimax.io',
                        'twimg.com', 'twitter.com', 'x.com'})


def checked_holds(hosts):
    """Only bare public domain names. A handoff can add a hold but cannot remove one."""
    checked = set()
    for name in hosts:
        if (not isinstance(name,str) or len(name)>253 or not re.fullmatch(
                r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',name.lower())):
            raise ValueError('停采范围请逐项传域名，不传网址或参数')
        checked.add(name.lower())
    return sorted(checked)


def add_process_holds(hosts):
    """Only for a single cloud_desk CLI process, including its worker threads and redirects."""
    global HELD_HOSTS
    HELD_HOSTS = HELD_HOSTS.union(checked_holds(hosts))


def held_source(url):
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    return any(host == blocked or host.endswith('.'+blocked) for blocked in HELD_HOSTS)


def check_destination(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or held_source(url)):
        raise PermissionError('该地址暂不采集')


class NewsRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_destination(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_news(request, *, timeout):
    """Apply the same publication holds to article URLs and publisher redirects."""
    check_destination(request.full_url)
    return build_opener(NewsRedirects()).open(request, timeout=timeout)


def retryable(error):
    if isinstance(error, HTTPError):
        # Service-level backoff, access limits, 304, and gone responses are handled by the caller.
        return error.code in {408, 500, 502, 504} and not (error.headers or {}).get("Retry-After")
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, (ssl.SSLCertVerificationError, PermissionError)):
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

"""Short bounded retries for idempotent public GETs. Respect upstream limits and access decisions."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from http.client import IncompleteRead
import re
import ssl
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


# The cloud did not identify a narrower safe path for the Kimi or Zhitong refusals.
# Avoid outbound requests to those sources, including redirects and retries.
# The cloud editor does not call external model routers or follow news links there.
HELD_HOSTS = frozenset({'openrouter.ai', 'api-docs.deepseek.com', 'platform.minimax.io',
                        'twimg.com', 'twitter.com', 'x.com', 'kimi.com', 'zhitongcaijing.com'})
# Only confirmed, ongoing cross-shift restrictions belong here. A dated
# access failure stays in the private handoff, not in every future checkout.
CLOUD_HOLDS = frozenset()
HELD_LINKS = frozenset()
AIHOT_GUIDE = 'https://aihot.news/agent'
_batch_guard = ContextVar('newsroom_batch_guard', default=None)


def source_domains(host):
    """Only link the configured feed and its publisher. Never infer a whole shared platform."""
    # config/sources.json: wsj-markets and wsj-world use the same Dow Jones RSS host.
    if host in ('wsj.com', 'www.wsj.com', 'feeds.content.dowjones.io'):
        return ('wsj.com', 'feeds.content.dowjones.io')
    if host == 'www.ft.com':
        return ('ft.com',)
    # mp.weixin.qq.com is the verified WeChat article host. Do not expand it to qq.com.
    return (host,)


def checked_holds(hosts):
    """Only bare public domain names. A handoff can add a hold but cannot remove one."""
    checked = set()
    for name in hosts:
        if (not isinstance(name,str) or len(name)>253 or not re.fullmatch(
                r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',name.lower())):
            raise ValueError('停采范围请逐项传域名，不传网址或参数')
        host = name.lower()
        checked.add(host)
        checked.update(source_domains(host))
    return sorted(checked)


def add_process_holds(hosts):
    """Only for a single newsroom CLI process, including its worker threads and redirects."""
    global HELD_HOSTS
    HELD_HOSTS = HELD_HOSTS.union(checked_holds(hosts))


def link_key(url):
    p = urlsplit(url)
    return (p.hostname or '').rstrip('.'),p.path or '/',p.query


def add_link_holds(links):
    """Apply a known individual refusal to that URL, including cache and redirects."""
    global HELD_LINKS
    for url in links:
        p = urlsplit(url)
        if (p.scheme not in ('https','http') or not p.hostname or p.username is not None
                or p.password is not None or '%' in p.hostname):
            raise ValueError('单链接停采须填写原地址')
    HELD_LINKS = HELD_LINKS.union(link_key(url) for url in links)


def matching_domain(host, domains):
    """Return the closest held domain, matching DNS label boundaries."""
    while host:
        if host in domains:
            return host
        host = host.partition('.')[2]
    return None


def held_source(url):
    if HELD_LINKS and link_key(url) in HELD_LINKS:
        return True
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    # urllib decodes escaped hosts, and DNS normalizes international dot characters.
    if '%' in host:
        return True
    if not host.isascii():
        try:
            host = host.encode('idna').decode('ascii').lower().rstrip('.')
        except UnicodeError:
            return True
    return matching_domain(host, HELD_HOSTS) is not None


@contextmanager
def batch_guard(check):
    """Check each retry and redirect against this article batch, never another worker's batch."""
    token = _batch_guard.set(check)
    try:
        yield
    finally:
        _batch_guard.reset(token)


_exact_sources = ContextVar('exact_sources', default=None)
_no_redirects = ContextVar('no_redirects', default=False)


@contextmanager
def exact_sources(urls, *, follow_redirects=True):
    """A recovered article may not redirect to another article or source."""
    token = _exact_sources.set(frozenset(u for u in urls if u))
    redirects = _no_redirects.set(_no_redirects.get() or not follow_redirects)
    try:
        yield
    finally:
        _no_redirects.reset(redirects)
        _exact_sources.reset(token)


def check_destination(url):
    if _exact_sources.get() is not None and url not in _exact_sources.get():
        raise PermissionError('定向恢复禁止请求清单以外的地址')
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or held_source(url)):
        raise PermissionError('该地址暂不采集')
    guard = _batch_guard.get()
    if guard is not None:
        guard(parsed.hostname.rstrip('.'))


class NewsRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect back to this same URL is another request, even with retries disabled.
        if _no_redirects.get():
            return None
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

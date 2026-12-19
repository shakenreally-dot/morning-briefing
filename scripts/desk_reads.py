"""Per-batch limits for public article requests. No state shared between editions."""
from __future__ import annotations

from collections import Counter
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urlsplit

from newsroom_network import batch_guard, check_destination, matching_domain, source_domains
from source_articles import cached, fetch, SourceHold


class _BatchStop(SourceHold):
    """A previously refused destination, including one reached through a redirect."""


class ArticleReads:
    # A missing individual article is not evidence that a whole outlet is closed.
    STOP = {401, 403, 429, 451, 503}

    def __init__(self, previous=None):
        self.stopped = {}
        self.domains = {}
        self.locks = {}
        self.control = Lock()
        self.count = Counter()
        self.refused_links = {}
        self.add_stops(previous)

    def add_stops(self, previous):
        for host,code in (previous or {}).items():
            if code in self.STOP:
                self._stop(host.lower().rstrip('.'),code)

    def _stop(self, host, code):
        with self.control:
            # Receipts retain the actual refusal, while enforcement covers the verified aliases.
            self.stopped[host] = code
            self.domains.update(dict.fromkeys(source_domains(host),code))

    def _check(self, host):
        with self.control:
            code = self.domains.get(matching_domain(host,self.domains))
        if code is not None:
            raise _BatchStop(code, f'{host} 本批暂停访问，HTTP {code}')

    def note(self, event):
        with self.control:
            self.count[event] += 1

    def read(self, url, *, preflight=None):
        host = (urlsplit(url).hostname or '').rstrip('.')
        if not host:
            raise ValueError('原稿缺少来源主机名')
        with self.control:
            lock = self.locks.setdefault(source_domains(host)[0], Lock())
        # Serialize the feed and its publisher, while unrelated outlets still run in parallel.
        with lock, batch_guard(self._check):
            try:
                check_destination(url)  # A fresh cache entry cannot override a new hold.
                # Do not replay a refused redirect, or stop unrelated links on the relay.
                if url in self.refused_links:
                    raise _BatchStop(self.refused_links[url], '本批暂停访问该链接')
            except (PermissionError, _BatchStop):
                self.note('skipped')
                raise
            requested = False

            def get(source):
                nonlocal requested
                requested = True
                self.note('remote')
                return preflight(source) if preflight is not None else fetch(source)

            try:
                # Timestamp checks retain their original single GET and byte limit.
                if preflight is not None:
                    return get(url)
                body = cached(url, fetcher=get, strict=True)
            except _BatchStop:
                self.note('skipped')
                raise
            except (OSError, ValueError) as exc:
                code = getattr(exc, 'code', None)
                if code in self.STOP:
                    # HTTPError reports the final URL, which may differ from the requesting host.
                    target = urlsplit(exc.filename or url).hostname if isinstance(exc,HTTPError) else host
                    self._stop((target or host).rstrip('.'),code)
                    if target and target.rstrip('.') != host:
                        self.refused_links[url] = code
                self.note('remoteErrors' if requested else 'cacheErrors')
                raise
            if not requested:
                self.note('cacheHits')
            return body

    def receipt(self):
        return {**{k:self.count[k] for k in
                   ('remote','remoteErrors','cacheHits','cacheErrors','skipped')},
                'stopped':dict(sorted(self.stopped.items()))}

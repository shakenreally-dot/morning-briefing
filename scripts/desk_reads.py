"""Per-batch limits for public article requests. No state shared between editions."""
from __future__ import annotations

from collections import Counter
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urlsplit

from newsroom_network import add_link_holds, batch_guard, check_destination, matching_domain, open_news, source_domains
from source_articles import cached, fetch, SourceHold


class _BatchStop(SourceHold):
    """A previously refused destination, including one reached through a redirect."""


class ArticleReads:
    # A missing individual article is not evidence that a whole outlet is closed.
    STOP = {401, 403, 429, 451, 503}

    def __init__(self, previous=None, *, scope_links=False):
        self.scope_links = scope_links
        self.stopped = {}
        self.domains = {}
        self.locks = {}
        self.control = Lock()
        self.count = Counter()
        self.refused_links = {}
        self.add_stops(previous)

    def add_stops(self, previous):
        for host,code in (previous or {}).items():
            if code in self.STOP or (self.scope_links and isinstance(code,int) and 400 <= code <= 599):
                self._stop(host.lower().rstrip('.'),code)

    def _stop(self, host, code):
        with self.control:
            # Receipts retain the actual refusal, while enforcement covers the verified aliases.
            self.stopped[host] = code
            self.domains.update(dict.fromkeys(source_domains(host),code))

    def refusal(self, url, error):
        """Keep explicit outlet limits. An isolated item failure cannot withdraw sibling URLs."""
        code = getattr(error,'code',None)
        final = (error.filename or url) if isinstance(error,HTTPError) else url
        source = (urlsplit(url).hostname or '').rstrip('.')
        target = (urlsplit(final).hostname or source).rstrip('.')
        wait = (getattr(error,'headers',None) or {}).get('Retry-After')
        if self.scope_links and code in (402,403,503) and not wait:
            with self.control:
                self.refused_links.update({url:code,final:code})
                add_link_holds([url,final])
        elif code in self.STOP or (self.scope_links and wait and isinstance(code,int)):
            self._stop(target,code)
            if target != source:
                with self.control:
                    self.refused_links[url] = code
                    if self.scope_links:
                        add_link_holds([url])

    def _check(self, host):
        with self.control:
            code = self.domains.get(matching_domain(host,self.domains))
        if code is not None:
            raise _BatchStop(code, f'{host} 本批暂停访问，HTTP {code}')

    def note(self, event):
        with self.control:
            self.count[event] += 1

    def _lock(self, url):
        host = (urlsplit(url).hostname or '').rstrip('.')
        if not host:
            raise ValueError('原稿缺少来源主机名')
        with self.control:
            return self.locks.setdefault(source_domains(host)[0], Lock())

    def listing(self, url, operation):
        """Publish a refusal before releasing the same outlet to another feed or preview."""
        with self._lock(url), batch_guard(self._check):
            try:
                check_destination(url)
                return operation()
            except _BatchStop as exc:
                # The stopped host may be a redirect destination, not the listing's host.
                # Caches must not fall back to a stale response for a refused redirect.
                raise PermissionError(str(exc)) from exc
            except (OSError, ValueError) as exc:
                self.refusal(url,exc)
                raise

    def open_listing(self, request, **kwargs):
        # Check each HTTP attempt, even if the feed cache handles the error internally.
        return self.listing(request.full_url,lambda: open_news(request,**kwargs))

    def download(self,url):
        return fetch(url)

    def read(self, url, *, preflight=None):
        # Serialize the feed and its publisher, while unrelated outlets still run in parallel.
        with self._lock(url), batch_guard(self._check):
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
                return preflight(source) if preflight is not None else self.download(source)

            try:
                # Timestamp checks retain their original single GET and byte limit.
                if preflight is not None:
                    return get(url)
                body = cached(url, fetcher=get, strict=True)
            except _BatchStop:
                self.note('skipped')
                raise
            except (OSError, ValueError) as exc:
                self.refusal(url,exc)
                self.note('remoteErrors' if requested else 'cacheErrors')
                raise
            if not requested:
                self.note('cacheHits')
            return body

    def receipt(self):
        return {**{k:self.count[k] for k in
                   ('remote','remoteErrors','cacheHits','cacheErrors','skipped')},
                'stopped':dict(sorted(self.stopped.items()))}

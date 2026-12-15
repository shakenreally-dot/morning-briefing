"""Per-batch limits for public article requests. No state shared between editions."""
from __future__ import annotations

from collections import Counter
from threading import Lock
from urllib.parse import urlsplit

from source_articles import cached, fetch, SourceHold


class ArticleReads:
    # A missing individual article is not evidence that a whole outlet is closed.
    STOP = {401, 403, 429, 451, 503}

    def __init__(self, previous=None):
        self.stopped = {host:code for host,code in (previous or {}).items() if code in self.STOP}
        self.locks = {}
        self.control = Lock()
        self.count = Counter()

    def note(self, event):
        with self.control:
            self.count[event] += 1

    def read(self, url):
        host = urlsplit(url).hostname
        if not host:
            raise ValueError('原稿缺少来源主机名')
        with self.control:
            lock = self.locks.setdefault(host, Lock())
        # Restrict concurrency per host, while unrelated publishers still run in parallel.
        with lock:
            if host in self.stopped:
                self.note('skipped')
                raise SourceHold(self.stopped[host], f'{host} 本批暂停访问，HTTP {self.stopped[host]}')
            requested = False

            def get(source):
                nonlocal requested
                requested = True
                self.note('remote')
                return fetch(source)

            try:
                body = cached(url, fetcher=get, strict=True)
            except (OSError, ValueError) as exc:
                code = getattr(exc, 'code', None)
                if code in self.STOP:
                    self.stopped[host] = code
                self.note('remoteErrors' if requested else 'cacheErrors')
                raise
            if not requested:
                self.note('cacheHits')
            return body

    def receipt(self):
        return {**{k:self.count[k] for k in
                   ('remote','remoteErrors','cacheHits','cacheErrors','skipped')},
                'stopped':dict(sorted(self.stopped.items()))}

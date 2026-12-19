"""Minimal The Blue Alliance API v3 client with an on-disk cache.

* Every response is cached together with its ETag, so repeat runs send
  conditional requests and TBA answers "304 Not Modified" almost for free.
* ``max_age`` lets callers skip the network entirely for data that cannot
  change any more (for example matches from an event that ended weeks ago).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import requests

DEFAULT_BASE = "https://www.thebluealliance.com/api/v3"


class TBAError(RuntimeError):
    pass


class TBA:
    def __init__(self, key: str, cache_dir, base: str = DEFAULT_BASE, timeout: float = 30.0):
        if not key:
            raise TBAError("No TBA API key. Set TBA_KEY or pass --key.")
        self.key = key
        self.base = base.rstrip("/")
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self._local = threading.local()
        self._lock = threading.Lock()
        self.counts = {"cache": 0, "not_modified": 0, "fetched": 0, "missing": 0}

    def _session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"X-TBA-Auth-Key": self.key, "Accept": "application/json"})
            self._local.session = s
        return s

    def _file(self, path: str) -> Path:
        return self.cache / (path.strip("/").replace("/", "__") + ".json")

    def _count(self, name: str) -> None:
        with self._lock:
            self.counts[name] += 1

    def _store(self, f: Path, etag, data) -> None:
        tmp = f.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({"etag": etag, "fetched": time.time(), "data": data}), encoding="utf-8")
        os.replace(tmp, f)

    def get(self, path: str, max_age: float = 0.0):
        """GET a TBA path. Returns parsed JSON, or None if TBA says 404."""
        f = self._file(path)
        cached = None
        if f.exists():
            try:
                cached = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                cached = None
        if cached is not None and time.time() - cached["fetched"] < max_age:
            self._count("cache")
            return cached["data"]

        headers = {}
        if cached is not None and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]

        last = "no response"
        for attempt in range(5):
            try:
                r = self._session().get(self.base + path, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last = str(exc)
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 304 and cached is not None:
                self._store(f, cached.get("etag"), cached["data"])
                self._count("not_modified")
                return cached["data"]
            if r.status_code == 200:
                data = r.json()
                self._store(f, r.headers.get("ETag"), data)
                self._count("fetched")
                return data
            if r.status_code == 404:
                self._store(f, None, None)
                self._count("missing")
                return None
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}"
                time.sleep(2 ** attempt)
                continue
            raise TBAError(f"TBA returned HTTP {r.status_code} for {path}")
        raise TBAError(f"Gave up on {path}: {last}")
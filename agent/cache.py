"""Content-addressed JSON cache with in-flight deduplication.

Keys are SHA-256 digests of a canonical JSON description of the work (task,
model, settings, prompt and schema versions, exact input). Only validated,
context-free results are stored. A run that asks for a fresh cache uses a new
empty namespace directory; earlier namespaces are preserved.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Callable, Optional


def make_key(parts: dict[str, Any]) -> str:
    canon = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class JsonCache:
    def __init__(self, directory: Optional[Path]) -> None:
        self.dir = Path(directory) if directory else None
        self._mem: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self.hits = 0
        self.misses = 0
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Optional[Path]:
        if not self.dir:
            return None
        return self.dir / key[:2] / f"{key}.json"

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            if key in self._mem:
                return self._mem[key]
        p = self._path(key)
        if p and p.exists():
            with open(p, encoding="utf-8") as fh:
                val = json.load(fh)
            with self._lock:
                self._mem[key] = val
            return val
        return None

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._mem[key] = value
        p = self._path(key)
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(value, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, p)

    def get_or_compute(self, key: str, compute: Callable[[], tuple[Any, bool]]) -> tuple[Any, bool]:
        """Return (value, was_hit). ``compute`` returns (value, cacheable).

        Concurrent callers with the same key wait for the first computation so
        a run never pays twice for the same validated work.
        """
        with self._lock:
            lock = self._key_locks.setdefault(key, threading.Lock())
        with lock:
            hit = self.get(key)
            if hit is not None:
                with self._lock:
                    self.hits += 1
                return hit, True
            value, cacheable = compute()
            with self._lock:
                self.misses += 1
            if cacheable:
                self.put(key, value)
            return value, False


class LayeredCache(JsonCache):
    """Writes to its own namespace; reads it first, then a read-only fallback namespace (results keep their keys,
    so a fallback hit is only possible for the identical provider identity and input)."""

    def __init__(self, directory: Optional[Path], fallback: JsonCache) -> None:
        super().__init__(directory)
        self.fallback = fallback

    def get(self, key: str) -> Optional[Any]:
        value = super().get(key)
        return value if value is not None else self.fallback.get(key)


class ReadOnlyCache(JsonCache):
    """Reads an existing namespace and never writes to it (replay of results with their original provenance)."""

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._mem[key] = value

    def __init__(self, directory: Optional[Path]) -> None:
        if directory is None or not Path(directory).is_dir():
            raise FileNotFoundError(f"replay cache namespace {directory} does not exist")
        super().__init__(directory)

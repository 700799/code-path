"""A path on this machine — the original and still the common case."""

from __future__ import annotations

from pathlib import Path

from .base import ResolvedSource, Source, SourceError


class LocalSource(Source):
    name = "local"

    def matches(self, target: str) -> bool:
        # the fallback: anything the other sources decline is treated as a path
        return True

    def resolve(self, target: str, keep: bool = False) -> ResolvedSource:
        path = Path(target).expanduser()
        if not path.exists():
            raise SourceError(f"no such file or directory: {target}")
        return ResolvedSource(path=path.resolve(), kind="local", origin=target)

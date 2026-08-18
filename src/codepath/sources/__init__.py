"""Registry of code sources, keyed by what the target string looks like.

Deliberately the same shape as :mod:`codepath.providers`: register an
implementation, and every stage above it keeps working unchanged. Providers
answer *what language this is*; sources answer *where it came from*.

Order matters here in a way it does not for providers, because the match is by
pattern rather than by file extension: the more specific sources are consulted
first and ``LocalSource`` is the catch-all, so an ambiguous string like
``org/repo`` is only treated as a remote when no such path exists.
"""

from __future__ import annotations

from typing import List, Optional

from .archive import ArchiveSource
from .base import ResolvedSource, Source, SourceError
from .git import GitSource
from .local import LocalSource

__all__ = [
    "Source",
    "SourceError",
    "ResolvedSource",
    "register",
    "unregister",
    "get_source",
    "resolve_target",
    "registered",
]

_SOURCES: List[Source] = []


def register(source: Source, first: bool = True) -> None:
    """Add a source. New sources go in front of the local catch-all by default."""
    unregister(source.name)
    _SOURCES.insert(0, source) if first else _SOURCES.append(source)


def unregister(name: str) -> None:
    """Mainly for tests that register a throwaway source and clean up after."""
    for existing in list(_SOURCES):
        if existing.name == name:
            _SOURCES.remove(existing)


def registered() -> List[Source]:
    return list(_SOURCES)


def get_source(target: str) -> Optional[Source]:
    for source in _SOURCES:
        if source.matches(target):
            return source
    return None


def resolve_target(target: str, keep: bool = False) -> ResolvedSource:
    """Turn whatever the user typed into a local directory to analyze."""
    source = get_source(target)
    if source is None:  # LocalSource matches everything, so this is unreachable
        raise SourceError(f"nothing knows how to read {target!r}")
    return source.resolve(target, keep=keep)


register(LocalSource(), first=False)  # the catch-all stays last
register(ArchiveSource())
register(GitSource())

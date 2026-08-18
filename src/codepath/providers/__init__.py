"""Registry of language providers, keyed by file extension and by name.

Python is the only entry today. Adding a second language means writing a
class that satisfies :class:`~codepath.providers.base.LanguageProvider` and
calling :func:`register` — nothing in discovery, analysis, resolution, the
graph pass, or any renderer needs to change, since all of them consume only
the generic :class:`~codepath.model.FileResult` shape a provider produces.
"""

from __future__ import annotations

from typing import Dict, Optional, Set

from .base import LanguageProvider
from .python_provider import PythonProvider

__all__ = [
    "LanguageProvider",
    "register",
    "unregister",
    "get_provider",
    "get_provider_by_name",
    "all_extensions",
]

_BY_EXTENSION: Dict[str, LanguageProvider] = {}
_BY_NAME: Dict[str, LanguageProvider] = {}


def register(provider: LanguageProvider) -> None:
    _BY_NAME[provider.name] = provider
    for ext in provider.extensions:
        _BY_EXTENSION[ext] = provider


def unregister(name: str) -> None:
    """Mainly for tests that register a throwaway provider and clean up after."""
    provider = _BY_NAME.pop(name, None)
    if provider is None:
        return
    for ext in provider.extensions:
        if _BY_EXTENSION.get(ext) is provider:
            del _BY_EXTENSION[ext]


def get_provider(suffix: str) -> Optional[LanguageProvider]:
    return _BY_EXTENSION.get(suffix)


def get_provider_by_name(name: str) -> Optional[LanguageProvider]:
    return _BY_NAME.get(name)


def all_extensions() -> Set[str]:
    return set(_BY_EXTENSION)


register(PythonProvider())

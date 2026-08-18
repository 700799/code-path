"""The interface a language extractor must satisfy.

Everything downstream of parsing — :mod:`codepath.resolve`, :mod:`codepath.graph`,
:mod:`codepath.report`, and every renderer — consumes only the plain
:class:`~codepath.model.FileResult` shape. None of it touches an AST or knows
what language produced the result. That is what makes this interface small:
a provider's only job is turning one source file into that shape.

An ``ABC`` rather than a structural ``Protocol`` on purpose: providers are
dispatched through the registry by name (see :mod:`codepath.providers`), so a
concrete provider is always reached through a variable typed as this base
class, never through the concrete subclass directly. Explicit inheritance
gives both a runtime guarantee (a provider missing ``parse_file`` cannot be
instantiated) and lets ordinary override tracking — not a special case — keep
each provider's ``parse_file`` correctly out of the dead-code report.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Tuple

from ..model import FileResult


class LanguageProvider(ABC):
    """One implementation per source language. Python is the only one today."""

    name: str
    extensions: Tuple[str, ...]

    @abstractmethod
    def parse_file(self, path: str, rel_path: str, module_name: str) -> FileResult:
        """Analyze one file. ``path`` is absolute, ``rel_path`` is relative to
        the scan root, ``module_name`` is the dotted name discovery assigned it."""
        raise NotImplementedError

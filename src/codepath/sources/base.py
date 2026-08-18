"""What a source of code has to provide.

The registry in this package answers *where the code came from*; the one in
:mod:`codepath.providers` answers *what language it is*. Keeping them separate
means adding "scan a tarball" costs nothing in the analyzer, and adding a
language costs nothing here.

Every source ends at the same place — a directory on local disk — because
everything downstream (:mod:`codepath.discovery` onward) only knows how to read
files. A source's whole job is producing that directory and cleaning up after
itself.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional


@dataclass
class ResolvedSource:
    """A local directory to analyze, plus how it got there."""

    path: Path
    kind: str  # "local" | "git" | "archive"
    origin: str  # what the user actually typed
    meta: Dict[str, str] = field(default_factory=dict)
    _cleanup: Optional[object] = None  # TemporaryDirectory, kept alive until release

    def release(self) -> None:
        """Drop a temporary checkout, if this source made one."""
        cleanup = self._cleanup
        self._cleanup = None
        if cleanup is not None and hasattr(cleanup, "cleanup"):
            try:
                cleanup.cleanup()
            except OSError:
                pass  # a vanished temp dir is not worth failing a finished scan

    def __enter__(self) -> ResolvedSource:
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class Source(ABC):
    """One way of getting at code. Python paths are the only built-in default."""

    name: str

    @abstractmethod
    def matches(self, target: str) -> bool:
        """True if this source recognises the target string."""
        raise NotImplementedError

    @abstractmethod
    def resolve(self, target: str, keep: bool = False) -> ResolvedSource:
        """Produce a local directory for *target*.

        Never imports, executes, or evaluates anything it fetches — see the
        parse-only guarantee in the README. ``keep`` asks a source that made a
        temporary checkout to leave it on disk.
        """
        raise NotImplementedError


class SourceError(RuntimeError):
    """A source could not produce a directory, with a reason worth printing."""

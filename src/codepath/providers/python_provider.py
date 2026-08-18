"""Python support, as a thin adapter over :mod:`codepath.parse`.

Deliberately does not touch ``parse.py`` — the AST-walking logic there is the
most valuable and most tested part of the codebase, and this refactor's whole
point is to open a seam for *other* languages without putting Python's own
analysis at risk.
"""

from __future__ import annotations

from ..model import FileResult
from ..parse import analyze_file
from .base import LanguageProvider


class PythonProvider(LanguageProvider):
    name = "python"
    extensions = (".py", ".pyi")

    def parse_file(self, path: str, rel_path: str, module_name: str) -> FileResult:
        return analyze_file((path, rel_path, module_name))

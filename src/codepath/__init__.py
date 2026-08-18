"""codepath — see what your code actually does.

Static call-flow analysis for Python projects, built for the case where a lot of
the code was written by an agent and nobody has read all of it yet.

    from codepath import scan_project

    result = scan_project(["src"], profile="standard")
    print(result["metrics"]["dead"], "uncalled functions")
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence

__version__ = "0.1.0"
__all__ = ["__version__", "scan_project", "ScanOptions", "scan", "build_payload"]


def __getattr__(name: str):  # lazy so `import codepath` stays cheap
    if name in ("ScanOptions", "scan"):
        from .analyze import ScanOptions, scan

        return {"ScanOptions": ScanOptions, "scan": scan}[name]
    if name == "build_payload":
        from .report import build_payload

        return build_payload
    raise AttributeError(name)


def scan_project(
    paths: Sequence[str] = (".",),
    profile: str = "standard",
    include_tests: bool = False,
    max_nodes: Optional[int] = None,
    entrypoints: Sequence[str] = (),
    focus: Optional[str] = None,
    only: Optional[str] = None,
    strict: bool = False,
    jobs: int = 0,
    **kwargs,
) -> Dict[str, object]:
    """Analyze *paths* and return the report payload as a plain dict."""
    from .analyze import ScanOptions, scan
    from .report import build_payload

    options = ScanOptions(
        paths=list(paths),
        profile=profile,
        include_tests=include_tests,
        max_nodes=max_nodes,
        entrypoints=list(entrypoints),
        focus=focus,
        only=only,
        strict=strict,
        jobs=jobs,
        **kwargs,
    )
    return build_payload(scan(options))

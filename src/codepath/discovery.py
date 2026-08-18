"""Find the source files worth analyzing and name their modules.

Which files count as "source" is decided by the language-provider registry
(:mod:`codepath.providers`), not a hardcoded suffix here — today that means
``.py``/``.pyi`` because Python is the only registered provider, but nothing
in this module assumes that.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from . import providers

DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", ".tox", ".nox", ".venv", "venv", "env", "node_modules",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "build", "dist",
    "site-packages", ".eggs", ".idea", ".vscode", "htmlcov", ".next", ".cache",
    "migrations", ".terraform", "vendor", "third_party", ".claude",
}

DEFAULT_EXCLUDE_GLOBS = (
    "*/setup.py",
    "*_pb2.py",
    "*_pb2_grpc.py",
    "*/conftest.py",
)

TEST_HINTS = ("test_", "_test.py", "/tests/", "\\tests\\", "/testing/")


@dataclass
class DiscoveryOptions:
    include: Sequence[str] = ()
    exclude: Sequence[str] = ()
    exclude_dirs: Sequence[str] = ()
    include_tests: bool = False
    follow_symlinks: bool = False
    max_file_bytes: int = 2_000_000
    max_files: int = 0  # 0 == unlimited
    vcs_ignore: bool = True  # honour the repository's own ignore rules


@dataclass
class Discovered:
    files: List[Tuple[Path, str]] = field(default_factory=list)  # (path, module name)
    skipped_tests: int = 0
    skipped_large: int = 0
    skipped_ignored: int = 0  # excluded by the repository's own ignore rules
    truncated: bool = False
    vcs_ignored: bool = False  # git's ignore rules were available and applied
    roots: List[Path] = field(default_factory=list)


def _is_package_dir(path: Path) -> bool:
    return (path / "__init__.py").exists()


def module_name_for(path: Path, root: Path) -> str:
    """Walk up while there are ``__init__.py`` files to get a dotted module name."""
    parts: List[str] = [path.stem if path.stem != "__init__" else ""]
    parent = path.parent
    while parent != parent.parent and parent != root.parent:
        if not _is_package_dir(parent):
            break
        parts.append(parent.name)
        parent = parent.parent
    parts = [p for p in reversed(parts) if p]
    if not parts:
        try:
            rel = path.relative_to(root)
        except ValueError:
            rel = Path(path.name)
        parts = list(rel.with_suffix("").parts)
    return ".".join(parts)


def looks_like_test(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    name = low.rsplit("/", 1)[-1]
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or "/tests/" in "/" + low
        or low.startswith("tests/")
    )


def discover(targets: Iterable[str], opts: Optional[DiscoveryOptions] = None) -> Discovered:
    opts = opts or DiscoveryOptions()
    excl_dirs = set(DEFAULT_EXCLUDE_DIRS) | {d.strip("/") for d in opts.exclude_dirs}
    excl_globs = tuple(DEFAULT_EXCLUDE_GLOBS) + tuple(opts.exclude)
    inc_globs = tuple(opts.include)
    source_extensions = providers.all_extensions()
    out = Discovered()
    seen = set()

    for target in targets:
        tpath = Path(target).resolve()
        if tpath.is_file():
            root = tpath.parent
            candidates = [tpath]
        else:
            root = tpath
            candidates = _walk(tpath, excl_dirs, opts.follow_symlinks, source_extensions)
        out.roots.append(root)

        # The repository already says what is not its own code. Asking git beats
        # reimplementing .gitignore, and it covers .git/info/exclude and the
        # user's global excludes for free.
        visible = tracked_files(root) if opts.vcs_ignore else None
        if visible is not None:
            out.vcs_ignored = True

        for path in candidates:
            if path in seen:
                continue
            if path.suffix not in source_extensions:
                continue
            if visible is not None and path not in visible:
                out.skipped_ignored += 1
                continue
            try:
                rel = str(path.relative_to(root))
            except ValueError:
                rel = str(path)
            rel_posix = rel.replace(os.sep, "/")

            if inc_globs and not any(
                fnmatch.fnmatch(rel_posix, g) or fnmatch.fnmatch("*/" + rel_posix, g)
                for g in inc_globs
            ):
                continue
            if any(
                fnmatch.fnmatch(rel_posix, g) or fnmatch.fnmatch("*/" + rel_posix, g)
                for g in excl_globs
            ):
                continue
            if not opts.include_tests and looks_like_test(rel_posix):
                out.skipped_tests += 1
                continue
            try:
                if path.stat().st_size > opts.max_file_bytes:
                    out.skipped_large += 1
                    continue
            except OSError:
                continue

            seen.add(path)
            out.files.append((path, module_name_for(path, root)))
            if opts.max_files and len(out.files) >= opts.max_files:
                out.truncated = True
                return out

    out.files.sort(key=lambda t: str(t[0]))
    return out


def _git(root: Path, *args: str, timeout: int = 60) -> Optional[str]:
    """Run a read-only git command in *root*, or None if git cannot answer."""
    if shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def tracked_files(root: Path) -> Optional[Set[Path]]:
    """Files git considers part of the project, or None if it cannot say.

    ``--cached --others --exclude-standard`` is tracked files plus untracked
    ones that are *not* ignored — exactly "the project's own code", with
    ``.gitignore``, ``.git/info/exclude`` and global excludes all applied by
    git itself rather than by a parser here that would get the corner cases
    subtly wrong.
    """
    out = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    if out is None:
        return None
    return {
        (root / name).resolve()
        for name in out.split("\0")
        if name
    }


def changed_since(root: Path, ref: str) -> Optional[List[str]]:
    """Repo-relative paths that differ from *ref*, or None if git cannot say."""
    out = _git(root, "diff", "--name-only", f"{ref}...HEAD")
    if out is None:
        out = _git(root, "diff", "--name-only", ref)
    if out is None:
        return None
    changed = [line.strip() for line in out.splitlines() if line.strip()]
    # uncommitted work counts as changed too, or a dirty tree looks clean
    pending = _git(root, "diff", "--name-only", "HEAD") or ""
    changed.extend(line.strip() for line in pending.splitlines() if line.strip())
    return sorted(set(changed))


def _walk(root: Path, excl_dirs, follow_symlinks: bool, source_extensions) -> List[Path]:
    found: List[Path] = []
    suffixes = tuple(source_extensions)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=follow_symlinks):
        dirnames[:] = [
            d for d in dirnames if d not in excl_dirs and not d.startswith(".")
        ]
        for fn in filenames:
            if fn.endswith(suffixes):
                found.append(Path(dirpath) / fn)
    return found

"""Top-level scan: discovery -> parse -> resolve -> graph.

``ScanOptions`` is the whole surface for tuning how much work happens and how
big the result is allowed to get. Large repositories are the normal case here,
so every stage has a way to be told "less than that, please".
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import providers, sources
from .discovery import DiscoveryOptions, changed_since, discover
from .graph import analyze_graph, duplicate_candidates, orphan_modules
from .model import FileResult, Project
from .resolve import build_project

PROFILES = {
    # name: (max_nodes, guess_unique, include_tests, import_time_entries)
    "quick": (600, False, False, True),
    "standard": (2500, True, False, True),
    "deep": (12000, True, True, True),
}


@dataclass
class ScanOptions:
    paths: Sequence[str] = (".",)
    include: Sequence[str] = ()
    exclude: Sequence[str] = ()
    exclude_dirs: Sequence[str] = ()
    include_tests: bool = False
    entrypoints: Sequence[str] = ()
    profile: str = "standard"
    max_nodes: Optional[int] = None
    max_files: int = 0
    jobs: int = 0  # 0 == auto
    strict: bool = False  # disable unique-name guessing
    import_time_entries: bool = True
    focus: Optional[str] = None
    depth: Optional[int] = None
    only: Optional[str] = None  # None | "reachable" | "dead" | "effects"
    keep_checkout: bool = False  # leave a cloned/unpacked source on disk
    vcs_ignore: bool = True  # let the repository's own ignore rules apply
    since: Optional[str] = None  # git ref; filters findings, never the parse

    def resolved(self) -> ScanOptions:
        max_nodes, guess, tests, import_time = PROFILES.get(
            self.profile, PROFILES["standard"]
        )
        out = ScanOptions(**{**self.__dict__})
        if out.max_nodes is None:
            out.max_nodes = max_nodes
        if self.profile == "deep":
            out.include_tests = self.include_tests or tests
        out.strict = self.strict or not guess
        out.import_time_entries = self.import_time_entries and import_time
        return out


@dataclass
class Analysis:
    project: Project
    metrics: Dict[str, object] = field(default_factory=dict)
    options: ScanOptions = field(default_factory=ScanOptions)
    duplicates: List[List[str]] = field(default_factory=list)
    orphan_modules: List[str] = field(default_factory=list)
    duration_ms: int = 0
    files_scanned: int = 0
    root: str = "."
    source: Optional[Dict[str, str]] = None  # where the code came from
    changed_files: Optional[List[str]] = None  # set when --since narrowed the report


def _auto_jobs(n_files: int, requested: int) -> int:
    if requested and requested > 0:
        return requested
    if n_files < 120:
        return 1
    try:
        cpu = os.cpu_count() or 1
    except NotImplementedError:
        cpu = 1
    return max(1, min(8, cpu - 1))


def _dispatch(task) -> FileResult:
    """Route one file to its language provider by name.

    Must stay a plain top-level function — ``ProcessPoolExecutor.map`` pickles
    it by reference, and a bound method or closure over a provider instance
    would not survive that. The provider registry itself needs no cross-process
    state: each worker re-imports :mod:`codepath.providers`, which re-runs its
    own registration at import time.
    """
    path, rel_path, module_name, provider_name = task
    provider = providers.get_provider_by_name(provider_name)
    return provider.parse_file(path, rel_path, module_name)


def _parse_all(tasks, jobs: int) -> List[FileResult]:
    if jobs <= 1:
        return [_dispatch(t) for t in tasks]
    try:
        from concurrent.futures import ProcessPoolExecutor

        chunk = max(1, len(tasks) // (jobs * 4) or 1)
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            return list(pool.map(_dispatch, tasks, chunksize=chunk))
    except Exception:
        # sandboxes, spawn-only platforms, frozen apps: just do it here
        return [_dispatch(t) for t in tasks]


def scan(options: ScanOptions) -> Analysis:
    opts = options.resolved()
    started = time.time()

    # A target may be a path, a repository URL, or an archive. Whatever it is,
    # it becomes a local directory here and the rest of the pipeline is unaware.
    resolved = [sources.resolve_target(p, keep=opts.keep_checkout) for p in opts.paths]
    try:
        return _scan_resolved(opts, resolved, started)
    finally:
        for source in resolved:
            source.release()


def _scan_resolved(opts: ScanOptions, resolved, started: float) -> Analysis:
    found = discover(
        [str(r.path) for r in resolved],
        DiscoveryOptions(
            include=opts.include,
            exclude=opts.exclude,
            exclude_dirs=opts.exclude_dirs,
            include_tests=opts.include_tests,
            max_files=opts.max_files,
            vcs_ignore=opts.vcs_ignore,
        ),
    )
    root = str(found.roots[0]) if found.roots else str(resolved[0].path)

    tasks = []
    for path, module_name in found.files:
        try:
            rel = str(path.relative_to(root))
        except ValueError:
            rel = str(path)
        provider = providers.get_provider(path.suffix)
        if provider is None:
            continue  # discovery only yields extensions the registry claims
        tasks.append((str(path), rel.replace(os.sep, "/"), module_name, provider.name))

    jobs = _auto_jobs(len(tasks), opts.jobs)
    results = _parse_all(tasks, jobs)

    project = build_project(root, results, guess_unique=not opts.strict)
    metrics = analyze_graph(
        project,
        entrypoints=opts.entrypoints,
        include_tests=opts.include_tests,
        import_time_entries=opts.import_time_entries,
    )

    primary = resolved[0]
    source_meta = {"kind": primary.kind, "origin": primary.origin}
    source_meta.update(primary.meta)

    analysis = Analysis(
        project=project,
        metrics=metrics,
        options=opts,
        duplicates=duplicate_candidates(project),
        orphan_modules=orphan_modules(project),
        files_scanned=len(tasks),
        root=root,
        source=source_meta,
    )

    if opts.since:
        # Deliberately after the full analysis: narrowing the *parse* to changed
        # files would leave every call into unchanged code unresolved and report
        # the project as almost entirely dead. This narrows the findings only.
        analysis.changed_files = changed_since(Path(root), opts.since)

    if opts.focus:
        _apply_focus(project, opts.focus, opts.depth)
    if opts.only:
        _apply_only(project, opts.only)
    if opts.max_nodes and len(project.functions) > opts.max_nodes:
        _trim(project, opts.max_nodes)

    analysis.metrics["jobs"] = jobs
    analysis.metrics["skipped_tests"] = found.skipped_tests
    analysis.duration_ms = int((time.time() - started) * 1000)
    return analysis


# ---------------------------------------------------------------------------
# view narrowing
# ---------------------------------------------------------------------------


def match_functions(project: Project, needle: str) -> List[str]:
    """Find functions by id, qualname, name, or ``module:qualname`` substring."""
    needle_low = needle.lower()
    exact, partial = [], []
    for fid, fn in project.functions.items():
        names = (fid, fn.qualname, fn.name, f"{fn.module}.{fn.qualname}")
        if needle in names:
            exact.append(fid)
        elif any(needle_low in n.lower() for n in names):
            partial.append(fid)
    return exact or partial


def neighborhood(project: Project, seeds: Sequence[str], hops: Optional[int]) -> set:
    """Everything within *hops* of the seeds, following calls both ways."""
    keep = set(seeds)
    frontier = set(seeds)
    limit = hops if hops is not None else 3
    for _ in range(max(0, limit)):
        nxt = set()
        for fid in frontier:
            nxt |= project.callees(fid) | project.callers(fid)
        nxt -= keep
        if not nxt:
            break
        keep |= nxt
        frontier = nxt
    return keep


def _apply_focus(project: Project, focus: str, hops: Optional[int]) -> None:
    seeds = match_functions(project, focus)
    if not seeds:
        return
    keep = neighborhood(project, seeds, hops)
    _restrict(project, keep)
    for fid in seeds:
        if fid in project.functions:
            project.functions[fid].entry_reason = project.functions[fid].entry_reason or "focus"


def _apply_only(project: Project, only: str) -> None:
    if only == "reachable":
        keep = {fid for fid, f in project.functions.items() if f.reachable}
    elif only == "dead":
        dead = {fid for fid, f in project.functions.items() if f.dead}
        keep = set(dead)
        for fid in dead:
            keep |= project.callers(fid)
    elif only == "effects":
        seeds = {fid for fid, f in project.functions.items() if f.effects or f.routes}
        keep = set(seeds)
        for fid in seeds:
            keep |= project.callers(fid)
    else:
        return
    _restrict(project, keep)


def _trim(project: Project, max_nodes: int) -> None:
    """Keep the most informative nodes when the graph is too big to ship."""
    scored = sorted(
        project.functions.values(), key=lambda f: -_importance(f)
    )
    keep = {f.id for f in scored[:max_nodes]}
    project.dropped_nodes = len(project.functions) - len(keep)
    project.truncated = project.dropped_nodes > 0
    _restrict(project, keep, record=False)


def _importance(fn) -> float:
    score = 0.0
    if fn.is_entry:
        score += 1000
    if fn.routes:
        score += 300
    if fn.effects:
        score += 60 + 10 * len(fn.effects)
    if fn.risks:
        score += 120
    if fn.dead:
        score += 80 if fn.dead_confidence == "certain" else 60
    if fn.reachable:
        score += max(0, 120 - 4 * (fn.depth or 0))
    score += 6 * fn.fan_in + 2 * fn.fan_out + fn.complexity
    if fn.kind == "module":
        score += 40
    if fn.is_stub:
        score += 15
    return score


def _restrict(project: Project, keep: set, record: bool = True) -> None:
    dropped = [fid for fid in project.functions if fid not in keep]
    if record:
        project.dropped_nodes += len(dropped)
        project.truncated = project.truncated or bool(dropped)
    for fid in dropped:
        project.functions.pop(fid, None)
    project.edges = [e for e in project.edges if e.src in keep and e.dst in keep]
    project.cycles = [c for c in project.cycles if all(f in keep for f in c)]
    project.islands = [
        [f for f in island if f in keep] for island in project.islands
    ]
    project.islands = [i for i in project.islands if len(i) >= 2]
    project.index()

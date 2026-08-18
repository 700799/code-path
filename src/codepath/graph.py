"""Graph analysis: what runs, what never runs, and what that costs.

The interesting output of this module is not the call graph itself but the
classification of everything the graph *cannot* reach — the functions an agent
wrote and then orphaned. That answer has to be careful, because plenty of
never-called-here code is called by something outside the repository.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .model import FuncNode, Project
from .signatures import (
    EXEMPT_DECORATORS,
    FRAMEWORK_BASES,
    FRAMEWORK_MARKERS,
    FRAMEWORK_METHODS,
)

LONG_FUNCTION_LOC = 80
COMPLEX_THRESHOLD = 12


# ---------------------------------------------------------------------------
# entrypoints
# ---------------------------------------------------------------------------


def detect_entrypoints(
    project: Project,
    extra: Sequence[str] = (),
    include_tests: bool = False,
    import_time_entries: bool = True,
) -> List[str]:
    """Mark every function the outside world can start execution at."""
    script_targets = _console_scripts(project.root)
    entries: List[str] = []

    def mark(fn: FuncNode, reason: str) -> None:
        if not fn.is_entry:
            fn.is_entry = True
            fn.entry_reason = reason
            entries.append(fn.id)

    wanted = {e.strip() for e in extra if e.strip()}

    for fn in project.functions.values():
        if wanted and _matches_any(fn, wanted):
            mark(fn, "requested")
            continue
        if fn.kind == "module":
            mod = project.modules.get(fn.module)
            if mod is not None and mod.has_main_guard:
                mark(fn, "main-guard")
            elif import_time_entries:
                mark(fn, "import-time")
            continue
        if fn.routes:
            r = fn.routes[0]
            mark(fn, f"{r.framework}:{r.method}")
            continue
        if any(_is_framework_decorator(d) for d in fn.decorators):
            mark(fn, "framework-decorator")
            continue
        if f"{fn.module}:{fn.qualname}" in script_targets or fn.qualname in script_targets:
            mark(fn, "console-script")
            continue
        if fn.name == "main" and fn.cls is None:
            mark(fn, "main")
            continue
        if fn.name in ("lambda_handler", "handler") and len(fn.params) == 2:
            mark(fn, "aws-lambda")
            continue
        if include_tests and fn.is_test and fn.name.startswith("test_"):
            mark(fn, "test")
            continue

    return entries


def _matches_any(fn: FuncNode, wanted: Set[str]) -> bool:
    return bool(
        wanted
        & {fn.id, fn.name, fn.qualname, f"{fn.module}.{fn.qualname}", f"{fn.module}:{fn.qualname}"}
    )


def _is_framework_decorator(dec: str) -> bool:
    if dec in EXEMPT_DECORATORS:
        return False
    return any(dec.startswith(m) for m in FRAMEWORK_MARKERS)


_SCRIPT_RE = re.compile(r"^\s*([\w.-]+)\s*=\s*[\"']([^\"']+)[\"']", re.M)


def _console_scripts(root: str) -> Set[str]:
    """Read ``[project.scripts]`` without requiring a TOML parser on 3.9/3.10."""
    out: Set[str] = set()
    pyproject = Path(root) / "pyproject.toml"
    if not pyproject.exists():
        return out
    try:
        text = pyproject.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for section in ("project.scripts", "project.gui-scripts", "tool.poetry.scripts"):
        marker = f"[{section}]"
        idx = text.find(marker)
        if idx < 0:
            continue
        chunk = text[idx + len(marker):]
        nxt = chunk.find("\n[")
        if nxt > 0:
            chunk = chunk[:nxt]
        for _name, target in _SCRIPT_RE.findall(chunk):
            target = target.split()[0]
            if ":" in target:
                out.add(target)
                out.add(target.split(":", 1)[1])
    return out


# ---------------------------------------------------------------------------
# reachability
# ---------------------------------------------------------------------------


def compute_reachability(project: Project, entries: Iterable[str]) -> None:
    seen: Set[str] = set()
    q: deque = deque()
    for fid in entries:
        if fid in project.functions and fid not in seen:
            seen.add(fid)
            project.functions[fid].depth = 0
            q.append(fid)
    while q:
        cur = q.popleft()
        d = project.functions[cur].depth or 0
        for nxt in project.callees(cur):
            if nxt not in seen:
                seen.add(nxt)
                project.functions[nxt].depth = d + 1
                q.append(nxt)
    for fid, fn in project.functions.items():
        fn.reachable = fid in seen


def subtree_sizes(project: Project, cap: int = 5000) -> None:
    """Number of distinct functions downstream of each node (cycle-safe)."""
    order = _topo_ish(project)
    desc: Dict[str, Set[str]] = {}
    for fid in reversed(order):
        acc: Set[str] = set()
        for c in project.callees(fid):
            if c == fid:
                continue
            acc.add(c)
            child = desc.get(c)
            if child and len(acc) < cap:
                acc |= child
        desc[fid] = acc
        project.functions[fid].subtree_size = len(acc)


def _topo_ish(project: Project) -> List[str]:
    """DFS finishing order; good enough with cycles present."""
    seen: Set[str] = set()
    order: List[str] = []
    for start in project.functions:
        if start in seen:
            continue
        stack: List[Tuple[str, bool]] = [(start, False)]
        while stack:
            node, done = stack.pop()
            if done:
                order.append(node)
                continue
            if node in seen:
                continue
            seen.add(node)
            stack.append((node, True))
            for c in project.callees(node):
                if c not in seen:
                    stack.append((c, False))
    return order


# ---------------------------------------------------------------------------
# cycles
# ---------------------------------------------------------------------------


def find_cycles(project: Project, limit: int = 50) -> List[List[str]]:
    """Tarjan's SCC, iterative so deep graphs do not blow the stack."""
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Dict[str, bool] = {}
    stack: List[str] = []
    counter = [0]
    out: List[List[str]] = []

    for root in project.functions:
        if root in index:
            continue
        work: List[Tuple[str, List[str]]] = [(root, list(project.callees(root)))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on_stack[root] = True
        while work:
            node, pending = work[-1]
            if pending:
                child = pending.pop()
                if child not in index:
                    index[child] = low[child] = counter[0]
                    counter[0] += 1
                    stack.append(child)
                    on_stack[child] = True
                    work.append((child, list(project.callees(child))))
                elif on_stack.get(child):
                    low[node] = min(low[node], index[child])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == index[node]:
                    comp: List[str] = []
                    while True:
                        m = stack.pop()
                        on_stack[m] = False
                        comp.append(m)
                        if m == node:
                            break
                    if len(comp) > 1:
                        out.append(sorted(comp))
    # direct recursion is a cycle too, but a boring one; keep it separate
    out.sort(key=len, reverse=True)
    return out[:limit]


# ---------------------------------------------------------------------------
# dead code
# ---------------------------------------------------------------------------


def _exempt(project: Project, fn: FuncNode, include_tests: bool) -> Optional[str]:
    """Return a reason this function is legitimately uncalled, or None."""
    if fn.kind == "module":
        return "module-level code"
    if fn.is_dunder:
        return "special method, invoked by the interpreter"
    if fn.is_abstract:
        return "abstract method"
    if fn.is_overload:
        return "@overload declaration"
    if fn.routes:
        return "exposed as a route or command"
    if fn.is_test:
        return "test" if not include_tests else None
    if fn.kind == "property":
        return "property, accessed as an attribute"
    for dec in fn.decorators:
        leaf = dec.rsplit(".", 1)[-1]
        if dec in EXEMPT_DECORATORS or leaf in EXEMPT_DECORATORS:
            return f"@{leaf}"
        if _is_framework_decorator(dec):
            return f"@{dec}, invoked by a framework"
    if fn.is_override:
        return "overrides a base-class method"
    if fn.name in FRAMEWORK_METHODS:
        return "conventional hook name"
    if fn.cls:
        cls = project.classes.get(f"{fn.module}:{fn.qualname.rsplit('.', 1)[0]}")
        if cls is not None:
            for base in cls.bases:
                if base.split(".")[-1] in FRAMEWORK_BASES:
                    return f"method of a {base.split('.')[-1]} subclass"
            family = _dispatch_family(project, cls, fn.name)
            if family:
                return family
    if fn.is_exported:
        return "listed in __all__"
    return None


def live_roots(project: Project, include_tests: bool = False) -> Tuple[List[str], Dict[str, str]]:
    """Everything execution can start at.

    Entrypoints are the obvious half. The other half is every function a
    framework or the interpreter can invoke without anything in this repository
    calling it — routes, hooks, dunders, overrides, ``__all__`` exports. Treating
    those as roots is what stops a library from looking 98% dead.
    """
    roots: List[str] = []
    exempt: Dict[str, str] = {}
    for fid, fn in project.functions.items():
        if fn.is_entry:
            roots.append(fid)
            continue
        reason = _exempt(project, fn, include_tests)
        if reason:
            exempt[fid] = reason
            roots.append(fid)
    return roots, exempt


DISPATCH_FAMILY_MIN = 3


def _dispatch_family(project: Project, cls, name: str) -> Optional[str]:
    """Detect ``visit_X`` / ``do_X`` / ``handle_X`` method families.

    A class carrying several methods that share a ``prefix_`` is almost always
    dispatched by name — ``getattr(self, "visit_" + kind)`` — which no static
    reader of the call graph can see. Flagging those as dead is the single
    biggest source of false positives in real code.
    """
    if "_" not in name or name.startswith("_"):
        return None
    prefix = name.split("_", 1)[0] + "_"
    siblings = 0
    for fid in cls.methods:
        other = project.functions.get(fid)
        if other is not None and other.name.startswith(prefix):
            siblings += 1
    if siblings >= DISPATCH_FAMILY_MIN:
        return f"one of {siblings} {prefix}* methods, dispatched by name"
    return None


def classify_dead(project: Project, exempt: Optional[Dict[str, str]] = None) -> List[str]:
    """Fill in ``dead``/``dead_confidence``/``dead_reason``. Returns dead ids."""
    exempt = exempt or {}
    dead: List[str] = []
    for fid, fn in project.functions.items():
        reason = exempt.get(fid)
        if reason:
            fn.dead = False
            fn.dead_reason = reason
            continue
        if fn.reachable or fn.is_entry:
            continue

        fn.dead = True
        callers = project.callers(fid)
        module = project.modules.get(fn.module)
        class_is_private = bool(fn.cls and fn.cls.startswith("_"))

        if callers:
            # part of a cluster: it runs, but only from code that itself never runs
            fn.dead_confidence = "likely"
            fn.dead_reason = f"only called from unreachable code ({len(callers)} caller(s))"
        elif fn.is_private or fn.is_nested:
            # a leading underscore is the one promise the language convention makes
            fn.dead_confidence = "certain"
            fn.dead_reason = "private and never called"
        elif fn.cls is not None and not class_is_private:
            fn.dead_confidence = "maybe"
            fn.dead_reason = "public method of a public class — an importer could call it"
        elif module is not None and module.is_init:
            fn.dead_confidence = "maybe"
            fn.dead_reason = "package-level public API"
        elif fn.cls is not None:
            fn.dead_confidence = "likely"
            fn.dead_reason = f"method of internal class {fn.cls}, never called"
        else:
            fn.dead_confidence = "likely"
            fn.dead_reason = "never called in this project"
        dead.append(fid)
    return dead


def find_islands(project: Project, dead_ids: Sequence[str], min_size: int = 2) -> List[List[str]]:
    """Connected clusters of dead code — whole abandoned features, not one-offs."""
    dead_set = set(dead_ids)
    seen: Set[str] = set()
    islands: List[List[str]] = []
    for fid in dead_ids:
        if fid in seen:
            continue
        comp: List[str] = []
        q = deque([fid])
        seen.add(fid)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nb in project.callees(cur) | project.callers(cur):
                if nb in dead_set and nb not in seen:
                    seen.add(nb)
                    q.append(nb)
        if len(comp) >= min_size:
            islands.append(sorted(comp))
    islands.sort(key=len, reverse=True)
    for i, comp in enumerate(islands):
        for fid in comp:
            project.functions[fid].island = i
    return islands


def orphan_modules(project: Project) -> List[str]:
    """Modules nothing imports and nothing runs."""
    imported: Set[str] = set()
    for mod in project.modules.values():
        for imp in mod.imports:
            imported.add(imp.module)
            if imp.symbol:
                imported.add(f"{imp.module}.{imp.symbol}")
    out = []
    for mid, mod in project.modules.items():
        if mod.is_init or mod.has_main_guard or mod.parse_error:
            continue
        if mid in imported:
            continue
        if any(f.routes for f in project.functions.values() if f.module == mid):
            continue
        if mod.is_test:
            continue
        out.append(mid)
    return sorted(out)


def duplicate_candidates(project: Project, min_loc: int = 5) -> List[List[str]]:
    """Same name, same shape, different module — the classic agent re-write."""
    buckets: Dict[Tuple, List[str]] = defaultdict(list)
    for fid, fn in project.functions.items():
        if fn.kind == "module" or fn.loc < min_loc or fn.is_dunder:
            continue
        key = (fn.name, tuple(fn.params), fn.complexity, fn.loc)
        buckets[key].append(fid)
    groups = []
    for ids in buckets.values():
        if len(ids) < 2:
            continue
        if len({project.functions[i].module for i in ids}) < 2:
            continue
        groups.append(sorted(ids))
    groups.sort(key=len, reverse=True)
    return groups


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------


def compute_metrics(project: Project) -> Dict[str, object]:
    fns = [f for f in project.functions.values() if f.kind != "module"]
    total = len(fns)
    reachable = sum(1 for f in fns if f.reachable)
    dead = [f for f in fns if f.dead]
    effects = [e for f in project.functions.values() for e in f.effects]
    routes = [r for f in project.functions.values() for r in f.routes]
    risks = [r for f in project.functions.values() for r in f.risks]
    complexities = [f.complexity for f in fns] or [0]
    loc_total = sum(m.loc for m in project.modules.values())

    by_kind: Dict[str, int] = defaultdict(int)
    by_provider: Dict[str, int] = defaultdict(int)
    for e in effects:
        by_kind[e.kind] += 1
        by_provider[e.provider] += 1

    depths = [f.depth for f in fns if f.depth is not None]

    return {
        "files": len(project.modules),
        "modules": len(project.modules),
        "loc": loc_total,
        "functions": total,
        "classes": len(project.classes),
        "edges": len(project.edges),
        "entrypoints": sum(1 for f in project.functions.values() if f.is_entry),
        "reachable": reachable,
        "reachable_pct": round(100.0 * reachable / total, 1) if total else 0.0,
        "dead": len(dead),
        "dead_certain": sum(1 for f in dead if f.dead_confidence == "certain"),
        "dead_likely": sum(1 for f in dead if f.dead_confidence == "likely"),
        "dead_maybe": sum(1 for f in dead if f.dead_confidence == "maybe"),
        "dead_loc": sum(f.loc for f in dead),
        "stubs": sum(1 for f in fns if f.is_stub),
        "effects": len(effects),
        "effect_kinds": dict(sorted(by_kind.items(), key=lambda kv: -kv[1])),
        "providers": dict(sorted(by_provider.items(), key=lambda kv: -kv[1])),
        "routes": len(routes),
        "risks": len(risks),
        "risks_high": sum(1 for r in risks if r.severity == "high"),
        "cycles": len(project.cycles),
        "islands": len(project.islands),
        "max_complexity": max(complexities),
        "avg_complexity": round(sum(complexities) / len(complexities), 1),
        "complex_functions": sum(1 for c in complexities if c >= COMPLEX_THRESHOLD),
        "long_functions": sum(1 for f in fns if f.loc > LONG_FUNCTION_LOC),
        "max_fan_out": max((f.fan_out for f in project.functions.values()), default=0),
        "max_depth": max(depths) if depths else 0,
        "avg_depth": round(sum(depths) / len(depths), 1) if depths else 0.0,
        "parse_errors": len(project.errors),
        "unresolved_calls": len(project.external_calls),
    }


def analyze_graph(
    project: Project,
    entrypoints: Sequence[str] = (),
    include_tests: bool = False,
    import_time_entries: bool = True,
) -> Dict[str, object]:
    """Run every graph-level pass in the right order and return the metrics."""
    detect_entrypoints(
        project,
        extra=entrypoints,
        include_tests=include_tests,
        import_time_entries=import_time_entries,
    )
    roots, exempt = live_roots(project, include_tests=include_tests)
    compute_reachability(project, roots)
    subtree_sizes(project)
    project.cycles = find_cycles(project)
    dead = classify_dead(project, exempt)
    project.islands = find_islands(project, dead)
    return compute_metrics(project)

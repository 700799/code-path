"""Build the single payload that every renderer consumes.

Nodes are index-addressed so edges and finding lists stay small; empty fields are
dropped entirely, which roughly halves the JSON for a typical repository.
"""

from __future__ import annotations

import datetime as _dt
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .analyze import Analysis
from .graph import COMPLEX_THRESHOLD, LONG_FUNCTION_LOC
from .model import FuncNode, Project

SCHEMA_VERSION = 1
DEAD_ORDER = {"certain": 0, "likely": 1, "maybe": 2}


def _node_dict(fn: FuncNode, idx: int) -> Dict[str, object]:
    d: Dict[str, object] = {
        "i": idx,
        "id": fn.id,
        "name": fn.name,
        "qual": fn.qualname,
        "module": fn.module,
        "file": fn.file,
        "line": fn.line,
        "kind": fn.kind,
        "loc": fn.loc,
        "cx": fn.complexity,
        "fanin": fn.fan_in,
        "fanout": fn.fan_out,
    }
    if fn.end_line and fn.end_line != fn.line:
        d["end"] = fn.end_line
    if fn.cls:
        d["cls"] = fn.cls
    if fn.is_async:
        d["async"] = True
    if fn.signature:
        d["sig"] = fn.signature
    if fn.doc:
        d["doc"] = fn.doc
    if fn.depth is not None:
        d["depth"] = fn.depth
    if fn.reachable:
        d["reach"] = True
    if fn.is_entry:
        d["entry"] = fn.entry_reason or "entry"
    if fn.dead:
        d["dead"] = fn.dead_confidence or "likely"
    if fn.dead_reason:
        d["why"] = fn.dead_reason
    if fn.is_stub:
        d["stub"] = True
    if fn.is_test:
        d["test"] = True
    if fn.is_override:
        d["override"] = True
    if fn.island is not None:
        d["island"] = fn.island
    if fn.subtree_size:
        d["sub"] = fn.subtree_size
    if fn.decorators:
        d["dec"] = fn.decorators[:6]
    if fn.params:
        d["params"] = fn.params[:12]
    if fn.effects:
        d["eff"] = [
            {
                k: v
                for k, v in (
                    ("k", e.kind),
                    ("p", e.provider),
                    ("l", e.label),
                    ("ln", e.line),
                    ("t", e.target),
                    ("d", e.detail),
                )
                if v
            }
            for e in fn.effects[:40]
        ]
    if fn.routes:
        d["routes"] = [
            {"f": r.framework, "m": r.method, "p": r.path, "ln": r.line} for r in fn.routes[:10]
        ]
    if fn.risks:
        d["risks"] = [
            {"c": r.code, "m": r.message, "ln": r.line, "s": r.severity} for r in fn.risks[:10]
        ]
    return d


def build_payload(analysis: Analysis, top: int = 40) -> Dict[str, object]:
    p: Project = analysis.project
    order = sorted(
        p.functions.values(),
        key=lambda f: (f.module, f.line, f.qualname),
    )
    index: Dict[str, int] = {fn.id: i for i, fn in enumerate(order)}
    nodes = [_node_dict(fn, i) for i, fn in enumerate(order)]

    edges = []
    for e in p.edges:
        si, di = index.get(e.src), index.get(e.dst)
        if si is None or di is None:
            continue
        row: List[object] = [si, di, e.line]
        if e.confidence < 1.0 or e.kind != "call":
            row.append(round(e.confidence, 2))
            row.append(e.kind)
        edges.append(row)

    modules = []
    for mid, mod in sorted(p.modules.items()):
        entry = {
            "id": mid,
            "file": mod.file,
            "loc": mod.loc,
            "fns": sorted(
                index[f.id] for f in p.functions.values() if f.module == mid and f.id in index
            ),
        }
        if mod.doc:
            entry["doc"] = mod.doc
        if mod.has_main_guard:
            entry["main"] = True
        if mod.is_init:
            entry["init"] = True
        if mod.is_test:
            entry["test"] = True
        if mod.parse_error:
            entry["error"] = mod.parse_error
        deps = sorted({i.module for i in mod.imports if i.module in p.modules})
        if deps:
            entry["deps"] = deps
        modules.append(entry)

    def idxs(ids) -> List[int]:
        return [index[i] for i in ids if i in index]

    dead_nodes = [f for f in order if f.dead]
    dead_nodes.sort(key=lambda f: (DEAD_ORDER.get(f.dead_confidence or "likely", 3), -f.loc))

    hotspots = sorted(
        (f for f in order if f.kind != "module"),
        key=lambda f: (-f.complexity, -f.loc),
    )[:top]

    risks = []
    for fn in order:
        for r in fn.risks:
            risks.append(
                {
                    "n": index[fn.id],
                    "code": r.code,
                    "msg": r.message,
                    "line": r.line,
                    "sev": r.severity,
                }
            )
    risks.sort(key=lambda r: {"high": 0, "medium": 1, "low": 2}.get(r["sev"], 3))

    payload: Dict[str, object] = {
        "schema": SCHEMA_VERSION,
        "meta": {
            "tool": "codepath",
            "version": _version(),
            "generated": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "root": analysis.root,
            "files": analysis.files_scanned,
            "duration_ms": analysis.duration_ms,
            "truncated": p.truncated,
            "dropped_nodes": p.dropped_nodes,
            "options": {
                "profile": analysis.options.profile,
                "max_nodes": analysis.options.max_nodes,
                "include_tests": analysis.options.include_tests,
                "strict": analysis.options.strict,
                "focus": analysis.options.focus,
                "only": analysis.options.only,
                "paths": list(analysis.options.paths),
                "since": analysis.options.since,
            },
            "source": analysis.source,
        },
        "metrics": analysis.metrics,
        "nodes": nodes,
        "edges": edges,
        "modules": modules,
        "entrypoints": [i for i, fn in enumerate(order) if fn.is_entry],
        "findings": {
            "dead": [index[f.id] for f in dead_nodes],
            "islands": [idxs(c) for c in p.islands][:40],
            "cycles": [idxs(c) for c in p.cycles][:40],
            "hotspots": [index[f.id] for f in hotspots],
            "stubs": [index[f.id] for f in order if f.is_stub and f.kind != "module"][:top],
            "long": [index[f.id] for f in order if f.loc > LONG_FUNCTION_LOC][:top],
            "risks": risks[: top * 2],
            "duplicates": [idxs(g) for g in analysis.duplicates][:30],
            "orphan_modules": analysis.orphan_modules[:60],
            "unresolved": sorted(
                p.external_calls.items(), key=lambda kv: -kv[1]
            )[: top * 2],
            "errors": [{"file": f, "error": m} for f, m in p.errors[:40]],
        },
        "thresholds": {"complex": COMPLEX_THRESHOLD, "long": LONG_FUNCTION_LOC},
        "changed": analysis.changed_files,
    }
    if analysis.changed_files is not None:
        _narrow_to_changed(payload, set(analysis.changed_files))
    return payload


def _narrow_to_changed(payload: Dict[str, object], changed: set) -> None:
    """Keep only findings that touch a changed file.

    The graph itself is left whole — metrics, nodes and edges still describe the
    entire project, because a dead-code verdict is only trustworthy when every
    caller was analysed. This narrows what gets *reported*, and the metrics
    carry both counts so the difference is visible rather than implied.
    """
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    findings: Dict[str, object] = payload["findings"]  # type: ignore[assignment]

    def touched(idx: int) -> bool:
        return str(nodes[int(idx)]["file"]) in changed

    for key in ("dead", "hotspots", "stubs", "long"):
        findings[key] = [i for i in findings[key] if touched(i)]  # type: ignore[index]
    for key in ("islands", "cycles", "duplicates"):
        findings[key] = [  # type: ignore[index]
            group for group in findings[key] if any(touched(i) for i in group)
        ]
    findings["risks"] = [  # type: ignore[index]
        r for r in findings["risks"] if touched(int(r["n"]))  # type: ignore[index]
    ]

    metrics: Dict[str, object] = payload["metrics"]  # type: ignore[assignment]
    metrics["dead_reported"] = len(findings["dead"])  # type: ignore[arg-type]
    metrics["changed_files"] = len(changed)


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("code-path")
    except Exception:
        from . import __version__

        return __version__


# ---------------------------------------------------------------------------
# small helpers shared by the text renderers
# ---------------------------------------------------------------------------


def node_ref(node: Dict[str, object]) -> str:
    return f"{node['file']}:{node['line']}"


def node_label(node: Dict[str, object]) -> str:
    qual = str(node.get("qual") or node.get("name"))
    return f"{node['module']}.{qual}" if node.get("kind") != "module" else str(node["module"])


CALL_EDGE_KINDS = ("call", "define")


def adjacency(
    payload: Dict[str, object], kinds: Sequence[str] = CALL_EDGE_KINDS
) -> Dict[int, List[Tuple[int, int]]]:
    """``{caller: [(call_site_line, callee), ...]}``, ordered by line.

    Carrying the line lets every consumer present callees in the order the
    source actually calls them rather than in node-index order, which is what
    makes a real sequence possible.
    """
    out: Dict[int, List[Tuple[int, int]]] = {}
    for row in payload["edges"]:  # type: ignore[index]
        kind = str(row[4]) if len(row) > 4 else "call"
        if kind not in kinds:
            continue
        out.setdefault(int(row[0]), []).append((int(row[2]), int(row[1])))
    for edges in out.values():
        edges.sort()
    return out


def call_tree(
    payload: Dict[str, object],
    root_index: int,
    max_depth: int = 4,
    max_nodes: int = 120,
    seen: Optional[Set[int]] = None,
) -> List[Dict[str, object]]:
    """Flatten the downstream call tree of one node into printable rows.

    Children come out in source order — the order the caller actually calls
    them — not sorted by node id.

    ``seen`` can be passed in and shared across multiple calls (see
    :func:`call_forest`) so a node already shown under an earlier root
    collapses to a single "repeat" row instead of re-expanding — the same
    dedup the HTML report's fan-out canvas relies on.
    """
    adj = adjacency(payload)
    rows: List[Dict[str, object]] = []
    seen = set() if seen is None else seen

    def walk(idx: int, depth: int, prefix_last: List[bool]) -> None:
        if len(rows) >= max_nodes:
            return
        node = payload["nodes"][idx]  # type: ignore[index]
        rows.append({"node": node, "depth": depth, "last": list(prefix_last), "repeat": idx in seen})
        if idx in seen or depth >= max_depth:
            return
        seen.add(idx)
        children: List[int] = []
        for _line, child in adj.get(idx, []):
            if child not in children:
                children.append(child)
        for n, child in enumerate(children):
            walk(child, depth + 1, prefix_last + [n == len(children) - 1])

    walk(root_index, 0, [])
    return rows


def call_sequence(
    payload: Dict[str, object],
    root_index: int,
    max_depth: int = 4,
    max_steps: int = 60,
) -> List[Dict[str, object]]:
    """What this function does, in the order it does it.

    Project calls and external effects are merged into one stream ordered by
    source line, so the result reads as a sequence rather than a hierarchy:
    "fetch the order, then ask the model about it" rather than "these are the
    two things reachable from here".

    The usual static-analysis caveat applies — this is source order, so a
    branch not taken or a loop still appears exactly once.
    """
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    adj = adjacency(payload)
    steps: List[Dict[str, object]] = []
    active: Set[int] = set()

    def walk(idx: int, depth: int) -> None:
        if depth > max_depth or len(steps) >= max_steps or idx in active:
            return
        active.add(idx)
        node = nodes[idx]
        events: List[Tuple[int, int, str, object]] = []
        for order, (line, callee) in enumerate(adj.get(idx, [])):
            events.append((line, order, "call", callee))
        for order, effect in enumerate(node.get("eff") or []):  # type: ignore[union-attr]
            events.append((int(effect["ln"]), order, "effect", effect))
        for line, _order, kind, target in sorted(events, key=lambda t: (t[0], t[1])):
            if len(steps) >= max_steps:
                break
            steps.append(
                {"depth": depth, "from": idx, "kind": kind, "target": target, "line": line}
            )
            if kind == "call":
                walk(int(target), depth + 1)  # type: ignore[arg-type]
        active.discard(idx)

    walk(root_index, 0)
    return steps


def call_forest(
    payload: Dict[str, object],
    root_indices: List[int],
    max_depth: int = 3,
    max_nodes_per_root: int = 40,
    max_total: int = 250,
) -> List[Tuple[int, List[Dict[str, object]]]]:
    """One call_tree() per root, sharing a "seen" set so overlap collapses.

    A node reachable from two entrypoints only fully expands once — it shows
    up as a "repeat" row everywhere else. A shrinking total-node budget keeps
    a repository with many entrypoints from producing an unbounded printout.
    """
    seen: Set[int] = set()
    forest: List[Tuple[int, List[Dict[str, object]]]] = []
    budget = max_total
    for root in root_indices:
        if budget <= 0:
            break
        cap = min(max_nodes_per_root, budget)
        rows = call_tree(payload, root, max_depth=max_depth, max_nodes=cap, seen=seen)
        forest.append((root, rows))
        budget -= len(rows)
    return forest


def find_node(payload: Dict[str, object], needle: str) -> Optional[int]:
    nodes = payload["nodes"]  # type: ignore[index]
    low = needle.lower()
    for n in nodes:  # exact first
        # `pkg.mod.func` is what a person types; `pkg.mod:func` is the id
        dotted = f"{n['module']}.{n.get('qual')}"
        if needle in (n["id"], n.get("qual"), n["name"], dotted):
            return int(n["i"])
    for n in nodes:
        if low in str(n["id"]).lower() or low in f"{n['module']}.{n.get('qual')}".lower():
            return int(n["i"])
    return None

"""Mermaid flowchart output — for pasting into Markdown, PRs, or an agent reply."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set

SAFE = re.compile(r"[^A-Za-z0-9_]")

CLASS_DEFS = """
    classDef entry fill:#1f6feb,stroke:#1f6feb,color:#ffffff;
    classDef dead fill:#3d1d1d,stroke:#f85149,color:#ffb4ab,stroke-dasharray: 4 3;
    classDef effect fill:#1d3226,stroke:#3fb950,color:#7ee787;
    classDef risk fill:#3d2d12,stroke:#d29922,color:#f0c674;
    classDef plain fill:#161b22,stroke:#30363d,color:#c9d1d9;
""".rstrip()


def _mid(idx: int) -> str:
    return f"n{idx}"


def _label(node: Dict[str, object]) -> str:
    name = str(node.get("qual") or node.get("name"))
    if node.get("kind") == "module":
        name = str(node["module"]).rsplit(".", 1)[-1] + " (module)"
    if node.get("async"):
        name = "async " + name
    extras = []
    if node.get("eff"):
        kinds = sorted({str(e.get("k")) for e in node["eff"]})  # type: ignore[union-attr]
        extras.append("/".join(kinds[:3]))
    if node.get("dead"):
        extras.append("dead")
    if node.get("stub"):
        extras.append("stub")
    label = name if not extras else f"{name}<br/>{' · '.join(extras)}"
    return label.replace('"', "'")


def _cls(node: Dict[str, object]) -> str:
    if node.get("entry"):
        return "entry"
    if node.get("dead"):
        return "dead"
    if node.get("risks"):
        return "risk"
    if node.get("eff"):
        return "effect"
    return "plain"


def render(
    payload: Dict[str, object],
    direction: str = "LR",
    max_nodes: int = 120,
    group_by_module: bool = True,
    roots: Optional[List[int]] = None,
    max_depth: Optional[int] = None,
) -> str:
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    edges: List[List] = payload["edges"]  # type: ignore[assignment]

    keep = _select(payload, roots, max_depth, max_nodes)
    if not keep:
        return "flowchart LR\n    empty[No nodes matched the current filters]"

    lines = [f"flowchart {direction}"]
    if group_by_module:
        by_module: Dict[str, List[int]] = {}
        for i in sorted(keep):
            by_module.setdefault(str(nodes[i]["module"]), []).append(i)
        for mod, members in sorted(by_module.items()):
            safe = SAFE.sub("_", mod) or "root"
            lines.append(f'    subgraph {safe}["{mod}"]')
            lines.append("    direction " + direction)
            for i in members:
                lines.append(f'        {_mid(i)}["{_label(nodes[i])}"]')
            lines.append("    end")
    else:
        for i in sorted(keep):
            lines.append(f'    {_mid(i)}["{_label(nodes[i])}"]')

    seen_edges: Set[tuple] = set()
    for row in edges:
        s, d = int(row[0]), int(row[1])
        if s not in keep or d not in keep or (s, d) in seen_edges:
            continue
        seen_edges.add((s, d))
        conf = float(row[3]) if len(row) > 3 else 1.0
        kind = str(row[4]) if len(row) > 4 else "call"
        if kind == "decorator":
            lines.append(f"    {_mid(s)} -.->|decorates| {_mid(d)}")
        elif conf < 0.7:
            lines.append(f"    {_mid(s)} -.->|maybe| {_mid(d)}")
        else:
            lines.append(f"    {_mid(s)} --> {_mid(d)}")

    buckets: Dict[str, List[str]] = {}
    for i in sorted(keep):
        buckets.setdefault(_cls(nodes[i]), []).append(_mid(i))
    lines.append(CLASS_DEFS)
    for cls, members in buckets.items():
        lines.append(f"    class {','.join(members)} {cls};")
    return "\n".join(lines)


def _select(
    payload: Dict[str, object],
    roots: Optional[List[int]],
    max_depth: Optional[int],
    max_nodes: int,
) -> Set[int]:
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    adjacency: Dict[int, List[int]] = {}
    for row in payload["edges"]:  # type: ignore[index]
        adjacency.setdefault(int(row[0]), []).append(int(row[1]))

    if roots:
        keep: Set[int] = set()
        frontier = list(roots)
        depth = 0
        while frontier and len(keep) < max_nodes:
            keep.update(frontier)
            if max_depth is not None and depth >= max_depth:
                break
            nxt: List[int] = []
            for i in frontier:
                nxt.extend(c for c in adjacency.get(i, []) if c not in keep)
            frontier = nxt
            depth += 1
        return set(list(keep)[:max_nodes])

    ranked = sorted(
        range(len(nodes)),
        key=lambda i: -_weight(nodes[i]),
    )
    return set(ranked[:max_nodes])


def _weight(node: Dict[str, object]) -> float:
    score = float(node.get("cx", 1))
    if node.get("entry"):
        score += 500
    if node.get("routes"):
        score += 200
    if node.get("eff"):
        score += 80
    if node.get("dead"):
        score += 40
    score += 5 * int(node.get("fanin", 0)) + 2 * int(node.get("fanout", 0))
    return score

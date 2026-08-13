"""Graphviz DOT output, for people who already have a graphviz pipeline."""

from __future__ import annotations

from typing import Dict, List

from .mermaid import _select


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def render(payload: Dict[str, object], max_nodes: int = 300, rankdir: str = "LR") -> str:
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    keep = _select(payload, None, None, max_nodes)

    out = [
        "digraph codepath {",
        f'  rankdir={rankdir};',
        '  bgcolor="#0d1117";',
        '  node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=10 '
        'color="#30363d" fillcolor="#161b22" fontcolor="#c9d1d9"];',
        '  edge [color="#484f58" arrowsize=0.7];',
    ]
    for i in sorted(keep):
        n = nodes[i]
        label = f"{n.get('qual') or n['name']}\\n{n['module']}"
        attrs = []
        if n.get("entry"):
            attrs.append('fillcolor="#1f6feb" fontcolor="#ffffff"')
        elif n.get("dead"):
            attrs.append('fillcolor="#3d1d1d" fontcolor="#ffb4ab" style="rounded,filled,dashed"')
        elif n.get("eff"):
            attrs.append('fillcolor="#1d3226" fontcolor="#7ee787"')
        out.append(f'  n{i} [label="{_esc(label)}" {" ".join(attrs)}];')

    for row in payload["edges"]:  # type: ignore[index]
        s, d = int(row[0]), int(row[1])
        if s not in keep or d not in keep:
            continue
        conf = float(row[3]) if len(row) > 3 else 1.0
        style = ' [style=dashed]' if conf < 0.7 else ""
        out.append(f"  n{s} -> n{d}{style};")
    out.append("}")
    return "\n".join(out)

"""Terminal output. Readable without a browser, quiet enough to pipe."""

from __future__ import annotations

import os
import shutil
import sys
import textwrap
from typing import Dict, List, Optional

from ..report import call_tree, node_label, node_ref

RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
RED = "\033[31m"
YELLOW = "\033[33m"
GREEN = "\033[32m"
BLUE = "\033[34m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"


def _color_enabled(stream=None) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty()


class Painter:
    def __init__(self, enabled: bool):
        self.on = enabled

    def __call__(self, text: str, *codes: str) -> str:
        if not self.on or not codes:
            return text
        return "".join(codes) + text + RESET


def _bar(pct: float, width: int = 24) -> str:
    filled = int(round(width * max(0.0, min(100.0, pct)) / 100.0))
    return "█" * filled + "░" * (width - filled)


def render(payload: Dict[str, object], color: Optional[bool] = None, top: int = 12) -> str:
    c = Painter(_color_enabled() if color is None else color)
    m: Dict[str, object] = payload["metrics"]  # type: ignore[assignment]
    meta: Dict[str, object] = payload["meta"]  # type: ignore[assignment]
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    findings: Dict[str, object] = payload["findings"]  # type: ignore[assignment]
    width = min(shutil.get_terminal_size((100, 24)).columns, 110)
    out: List[str] = []

    out.append(c(f"codepath · {meta['root']}", BOLD))
    out.append(
        c(
            f"{m['files']} files · {m['loc']:,} lines · {m['functions']} functions · "
            f"{m['classes']} classes · scanned in {meta['duration_ms']}ms",
            DIM,
        )
    )
    out.append("")

    # -- dashboard -------------------------------------------------------
    pct = float(m.get("reachable_pct", 0))
    reach_color = GREEN if pct >= 80 else (YELLOW if pct >= 50 else RED)
    out.append(c("  KEY METRICS", BOLD))
    out.append(
        f"  reachable      {c(_bar(pct), reach_color)} {pct}%  "
        f"({m['reachable']}/{m['functions']} functions from {m['entrypoints']} entrypoints)"
    )
    dead_pct = 100.0 * int(m["dead"]) / max(1, int(m["functions"]))
    dead_color = GREEN if dead_pct < 5 else (YELLOW if dead_pct < 20 else RED)
    out.append(
        f"  uncalled       {c(_bar(dead_pct), dead_color)} {dead_pct:.1f}%  "
        f"({m['dead']} function{'' if m['dead'] == 1 else 's'}, {m['dead_loc']:,} lines: "
        f"{m['dead_certain']} certain / {m['dead_likely']} likely / {m['dead_maybe']} maybe)"
    )
    out.append("")
    cells = [
        ("entrypoints", m["entrypoints"], BLUE),
        ("external calls", m["effects"], CYAN),
        ("routes exposed", m["routes"], MAGENTA),
        ("risk flags", m["risks"], RED if int(m["risks_high"]) else YELLOW),
        ("cycles", m["cycles"], YELLOW),
        ("dead clusters", m["islands"], RED),
        ("stubs", m["stubs"], YELLOW),
        ("max complexity", m["max_complexity"], YELLOW),
    ]
    row = "  " + "  ".join(f"{c(str(v).rjust(4), col)} {k:<15}" for k, v, col in cells[:4])
    out.append(row)
    row = "  " + "  ".join(f"{c(str(v).rjust(4), col)} {k:<15}" for k, v, col in cells[4:])
    out.append(row)
    out.append("")

    if m.get("providers"):
        providers = ", ".join(
            f"{k} ({v})" for k, v in list(m["providers"].items())[:10]  # type: ignore[union-attr]
        )
        out.append(c("  EXTERNAL SERVICES  ", BOLD) + providers)
        out.append("")

    # -- entrypoints -----------------------------------------------------
    entry_idx: List[int] = payload["entrypoints"]  # type: ignore[assignment]
    real_entries = [i for i in entry_idx if nodes[i].get("entry") != "import-time"]
    if real_entries:
        out.append(c("  ENTRYPOINTS", BOLD))
        for i in real_entries[:top]:
            n = nodes[i]
            out.append(
                f"    {c(str(n.get('entry')), BLUE):<24} {node_label(n)}  {c(node_ref(n), DIM)}"
            )
        if len(real_entries) > top:
            out.append(c(f"    … {len(real_entries) - top} more", DIM))
        out.append("")

    # -- dead code -------------------------------------------------------
    dead: List[int] = findings["dead"]  # type: ignore[assignment]
    if dead:
        out.append(c(f"  UNCALLED FUNCTIONS ({len(dead)})", BOLD))
        for i in dead[:top]:
            n = nodes[i]
            conf = str(n.get("dead"))
            col = RED if conf == "certain" else (YELLOW if conf == "likely" else DIM)
            out.append(
                f"    {c(conf.ljust(8), col)} {node_label(n):<48.48} "
                f"{c(str(n['loc']) + ' loc', DIM)}  {c(node_ref(n), DIM)}"
            )
            if n.get("why"):
                out.append(c(f"             {n['why']}", DIM))
        if len(dead) > top:
            out.append(c(f"    … {len(dead) - top} more (use --format json or the HTML report)", DIM))
        out.append("")

    islands: List[List[int]] = findings["islands"]  # type: ignore[assignment]
    if islands:
        out.append(c(f"  DEAD CLUSTERS ({len(islands)})", BOLD))
        for cluster in islands[:5]:
            head = nodes[cluster[0]]
            names = ", ".join(str(nodes[i]["name"]) for i in cluster[:6])
            more = f" +{len(cluster) - 6}" if len(cluster) > 6 else ""
            out.append(f"    {len(cluster):>3} functions in {head['module']}: {names}{more}")
        out.append("")

    # -- risks -----------------------------------------------------------
    risks: List[Dict[str, object]] = findings["risks"]  # type: ignore[assignment]
    if risks:
        out.append(c(f"  RISK FLAGS ({len(risks)})", BOLD))
        for r in risks[:top]:
            n = nodes[int(r["n"])]
            col = RED if r["sev"] == "high" else YELLOW
            msg = textwrap.shorten(str(r["msg"]), width=max(30, width - 30), placeholder=" …")
            out.append(
                f"    {c(str(r['sev']).ljust(6), col)} {msg}\n"
                f"           {c(n['file'] + ':' + str(r['line']), DIM)}"
            )
        out.append("")

    hotspots: List[int] = findings["hotspots"]  # type: ignore[assignment]
    if hotspots:
        out.append(c("  COMPLEXITY HOTSPOTS", BOLD))
        for i in hotspots[:top // 2 or 5]:
            n = nodes[i]
            out.append(
                f"    cx {str(n['cx']).rjust(3)}  {node_label(n):<48.48} "
                f"{c(node_ref(n), DIM)}"
            )
        out.append("")

    if findings.get("orphan_modules"):
        mods = findings["orphan_modules"]  # type: ignore[assignment]
        out.append(c(f"  MODULES NOTHING IMPORTS ({len(mods)})", BOLD))
        out.append("    " + ", ".join(str(x) for x in mods[:10]))
        out.append("")

    if meta.get("truncated"):
        out.append(
            c(
                f"  note: {meta['dropped_nodes']} lower-signal nodes were dropped to fit "
                f"--max-nodes. Raise it or use --focus to see them.",
                YELLOW,
            )
        )
    if findings.get("errors"):
        out.append(c(f"  {len(findings['errors'])} file(s) failed to parse", YELLOW))

    return "\n".join(out).rstrip() + "\n"


def render_tree(payload: Dict[str, object], root_index: int, max_depth: int = 4) -> str:
    """ASCII call tree — the terminal version of fanning a node out."""
    c = Painter(_color_enabled())
    rows = call_tree(payload, root_index, max_depth=max_depth)
    out = []
    for row in rows:
        n: Dict[str, object] = row["node"]  # type: ignore[assignment]
        last: List[bool] = row["last"]  # type: ignore[assignment]
        prefix = ""
        for i, is_last in enumerate(last):
            if i == len(last) - 1:
                prefix += "└─ " if is_last else "├─ "
            else:
                prefix += "   " if is_last else "│  "
        label = node_label(n)
        tags = []
        if n.get("eff"):
            kinds = sorted({str(e.get("k")) for e in n["eff"]})  # type: ignore[union-attr]
            tags.append(c("[" + ",".join(kinds) + "]", CYAN))
        if n.get("dead"):
            tags.append(c("[dead]", RED))
        if n.get("stub"):
            tags.append(c("[stub]", YELLOW))
        if row["repeat"]:
            tags.append(c("↺", DIM))
        out.append(f"{prefix}{label} {' '.join(tags)} {c(node_ref(n), DIM)}".rstrip())
    return "\n".join(out) + "\n"

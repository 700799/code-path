"""Terminal output. Readable without a browser, quiet enough to pipe.

Two independent axes control what comes out: ``color`` (ANSI codes, on/off)
and ``charset`` (``"unicode"`` box-drawing/block glyphs vs. plain 7-bit
``"ascii"``). Neither renderer function auto-detects its destination — that is
``render.display``'s job, invoked once by the CLI — so calling these directly
from Python defaults to the friendliest look (color if the caller's stdout is
a tty, full Unicode glyphs always) rather than guessing about files it can't
see.
"""

from __future__ import annotations

import os
import re
import sys
import textwrap
from typing import Dict, List, Optional

from ..report import call_forest, call_sequence, call_tree, node_label, node_ref
from .display import EFFECT_CODES, EFFECT_HELP, GLYPHS, layout_width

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


# Behaviour codes carry a colour, but the code text always says the same thing —
# colour is a second channel here, never the only one, so the no-colour and
# ASCII paths lose nothing.
EFFECT_COLORS = {
    "HTTP": CYAN, "NET": CYAN,
    "LLM": MAGENTA, "ML": MAGENTA,
    "DB": GREEN, "CACHE": GREEN,
    "FS": YELLOW,
    "PROC": RED,
    "CLOUD": BLUE, "QUEUE": BLUE, "API": BLUE,
    "ENV": DIM, "CRY": DIM, "IO": DIM,
}

LOC_W = 14
MAX_LOC_W = 26
CODES_W = 12


def _bar(pct: float, glyphs: Dict[str, str], width: int = 24) -> str:
    filled = int(round(width * max(0.0, min(100.0, pct)) / 100.0))
    return glyphs["bar_full"] * filled + glyphs["bar_empty"] * (width - filled)


def _truncate_left(text: str, limit: int, ellipsis: str) -> str:
    """Trim from the front, keeping the tail.

    For a qualname the trailing part is the identifying bit — losing
    ``OrderStore.`` off ``OrderStore._row_to_dict`` still reads; losing
    ``_row_to_dict`` does not.
    """
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= len(ellipsis):
        return text[-limit:]
    return ellipsis + text[-(limit - len(ellipsis)):]


def _effect_codes(node: Dict[str, object]) -> List[str]:
    return sorted({
        EFFECT_CODES.get(str(e.get("k")), str(e.get("k")).upper()[:5])
        for e in (node.get("eff") or [])  # type: ignore[union-attr]
    })


def measure_loc_width(rows: List[Dict[str, object]]) -> int:
    """Widest ``file:line`` among these rows, clamped so one deep path cannot
    eat the whole line."""
    return min(MAX_LOC_W, max((len(node_ref(r["node"])) for r in rows), default=LOC_W))


def _paint_code(c: Painter, code: str) -> str:
    color = EFFECT_COLORS.get(code)
    return c(code, color) if color else code


def _format_rail_rows(
    rows: List[Dict[str, object]],
    glyphs: Dict[str, str],
    c: Painter,
    risks_by_node: Optional[Dict[int, List[Dict[str, object]]]] = None,
    width: int = 100,
    loc_w: Optional[int] = None,
) -> List[str]:
    """The dense rail: one line per function, columns that scan vertically.

    Every cell is measured on its plain text and coloured afterwards. Padding a
    string that already carries ANSI escapes silently widens the cell by the
    length of the escape sequence and walks the columns out of alignment, which
    is invisible until someone turns colour on.
    """
    risks_by_node = risks_by_node or {}
    # size the location column to the paths actually present: a nested module
    # like `pkg/sub/__init__.py:120` blows a fixed width and drags every
    # column after it out of true. Callers rendering several trees into one
    # section pass a width measured across all of them, so the column does not
    # jump between trees.
    if loc_w is None:
        loc_w = max(LOC_W, measure_loc_width(rows))
    name_w = max(24, min(52, width - (loc_w + CODES_W + 22)))
    out: List[str] = []

    for row in rows:
        n: Dict[str, object] = row["node"]  # type: ignore[assignment]
        last: List[bool] = row["last"]  # type: ignore[assignment]

        # -- branch / marker ------------------------------------------
        if last:
            branch = "  "
            for i, is_last in enumerate(last):
                if i == len(last) - 1:
                    branch += glyphs["arrow_last"] if is_last else glyphs["arrow_mid"]
                else:
                    branch += glyphs["arrow_blank"] if is_last else glyphs["arrow_vert"]
            branch_painted = c(branch, DIM)
        else:
            marker = glyphs["entry"] if n.get("entry") else glyphs["node"]
            branch = marker + " "
            branch_painted = c(marker, BLUE if n.get("entry") else DIM) + " "

        # -- name ------------------------------------------------------
        name = str(n.get("qual") or n.get("name"))
        if n.get("kind") == "module":
            name = str(n.get("module"))
        # leave room for the space and at least one leader character, so a name
        # that exactly fills the column cannot push file:line a column right
        name = _truncate_left(name, max(4, name_w - len(branch) - 2), glyphs["ellipsis"])
        name_painted = c(name, RED) if n.get("dead") else name

        # -- leader ----------------------------------------------------
        plain_left = branch + name + " "
        fill = max(1, name_w - len(plain_left))
        leader = c(glyphs["leader"] * fill, DIM)

        # -- location --------------------------------------------------
        # trim a long path from the front too — the filename and line are the
        # part you navigate with
        loc = _truncate_left(node_ref(n), loc_w, glyphs["ellipsis"])
        loc_painted = c(loc.ljust(loc_w), DIM)

        # -- behaviour codes -------------------------------------------
        codes = _effect_codes(n)
        shown, extra = codes[:3], len(codes) - len(codes[:3])
        codes_plain = " ".join(shown) + (f"+{extra}" if extra else "")
        codes_painted = " ".join(_paint_code(c, code) for code in shown)
        if extra:
            codes_painted += c(f"+{extra}", DIM)
        codes_cell = codes_painted + " " * max(0, CODES_W - len(codes_plain))

        # -- trailing markers ------------------------------------------
        marks: List[str] = []
        routes = n.get("routes") or []
        if routes:
            r = routes[0]  # type: ignore[index]
            marks.append(c(f"{glyphs['route']} {r['m']} {r['p']}", MAGENTA))
        if not last and n.get("entry") and not routes:
            # a root reached some other way than a route still says how
            marks.append(c(str(n["entry"]), DIM))
        risks = risks_by_node.get(int(n["i"]), []) if "i" in n else []
        if risks:
            marks.append(c(f"{glyphs['risk']} {risks[0]['code']}", RED, BOLD))
        if n.get("dead"):
            marks.append(c(f"{glyphs['dead']} {n['dead']}", RED))
        if n.get("stub"):
            marks.append(c(f"{glyphs['stub']} stub", YELLOW))
        if row["repeat"]:
            marks.append(c(glyphs["repeat"], DIM))

        line = f"{branch_painted}{name_painted} {leader} {loc_painted} {codes_cell}"
        if marks:
            line += " " + " ".join(marks)
        out.append(line.rstrip())
    return out


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# Analysed code carries text we did not choose — docstrings, identifiers, URLs,
# labels — and any of it may be non-ASCII. The ascii charset is a promise about
# the whole output, not just our own glyphs, so data gets folded down too.
_ASCII_FOLD = {
    "…": "...", "—": "-", "–": "-", "·": "-", "•": "*",
    "“": '"', "”": '"', "‘": "'", "’": "'",
    "→": "->", "⇒": "=>", "←": "<-", "↺": "(*)",
    "✗": "x", "✓": "v", "◆": "*", "◇": "o", "▸": ">", "√": "v",
    " ": " ",
}


def _ascii_safe(text: str) -> str:
    for uni, plain in _ASCII_FOLD.items():
        text = text.replace(uni, plain)
    return text.encode("ascii", "replace").decode("ascii")


def _finish(text: str, charset: Optional[str]) -> str:
    return _ascii_safe(text) if (charset or "unicode") == "ascii" else text


def _visible_len(text: str) -> int:
    """Length as the terminal will draw it — escape sequences take no columns."""
    return len(ANSI_RE.sub("", text))


def _format_boxed(
    forest,
    glyphs: Dict[str, str],
    c: Painter,
    risks_by_node: Dict[int, List[Dict[str, object]]],
    width: int,
    loc_w: int,
) -> List[str]:
    """A closed wireframe panel per entrypoint.

    Every line is padded to the same inner width, measured on visible
    characters so colour does not push the right border out of true.
    """
    inner = max(40, min(width - 6, 96))
    out: List[str] = []

    def edge(left: str, right: str) -> str:
        return "  " + c(left + glyphs["box_h"] * (inner + 2) + right, DIM)

    def row(content: str) -> str:
        pad = " " * max(0, inner - _visible_len(content))
        bar = c(glyphs["box_v"], DIM)
        return f"  {bar} {content}{pad} {bar}"

    for tree_num, (_root, rows) in enumerate(forest):
        if not rows:
            continue
        if tree_num:
            out.append("")
        node = rows[0]["node"]
        title = f"{glyphs['entry']} {node.get('qual') or node.get('name')}"
        loc = node_ref(node)
        tail = ""
        routes = node.get("routes") or []
        if routes:
            r = routes[0]  # type: ignore[index]
            tail = f"{glyphs['route']} {r['m']} {r['p']}"
        elif node.get("entry"):
            tail = str(node["entry"])

        head_plain = f"{title}  {loc}  {tail}".rstrip()
        head_plain = _truncate_left(head_plain, inner, glyphs["ellipsis"])
        gap = max(1, inner - len(title) - len(loc) - len(tail) - 2)
        head = c(title, BLUE) + " " * gap + c(loc, DIM) + "  " + c(tail, MAGENTA)

        out.append(edge(glyphs["box_tl"], glyphs["box_tr"]))
        out.append(row(head if _visible_len(head) <= inner else head_plain))
        body = _format_rail_rows(
            rows[1:], glyphs, c, risks_by_node, inner, loc_w=loc_w
        )
        if body:
            out.append(edge(glyphs["box_ml"], glyphs["box_mr"]))
            out.extend(row(line) for line in body)
        out.append(edge(glyphs["box_bl"], glyphs["box_br"]))
    return out


def _card_header(
    node: Dict[str, object],
    glyphs: Dict[str, str],
    c: Painter,
    width: int,
    framed: bool,
) -> str:
    """The rule that opens one entrypoint's card.

    ``framed`` draws a closed box corner; otherwise the card is open on the
    right, which keeps a long route path from having to fit inside a frame.
    """
    title = f"{glyphs['entry']} {node.get('qual') or node.get('name')}"
    loc = node_ref(node)
    route = ""
    routes = node.get("routes") or []
    if routes:
        r = routes[0]  # type: ignore[index]
        route = f"  {glyphs['route']} {r['m']} {r['p']}"
    elif node.get("entry"):
        route = f"  {node['entry']}"

    lead = f"{glyphs['box_tl']}{glyphs['box_h']} "
    plain = f"  {lead}{title} "
    rule_len = max(3, width - len(plain) - len(loc) - len(route) - 3)
    rule = glyphs["box_h"] * rule_len
    painted = (
        "  " + c(lead, DIM) + c(title, BLUE) + " " + c(rule, DIM)
        + " " + c(loc, DIM) + c(route, MAGENTA)
    )
    if framed:
        painted += " " + c(glyphs["box_tr"], DIM)
    return painted


def _format_cards(
    forest,
    glyphs: Dict[str, str],
    c: Painter,
    risks_by_node: Dict[int, List[Dict[str, object]]],
    width: int,
    loc_w: int,
    framed: bool = False,
) -> List[str]:
    """Hybrid layout: a box header groups each entrypoint, the dense rail
    carries the detail underneath. Box drawing for structure, leaders and
    columns for density."""
    out: List[str] = []
    for tree_num, (_root, rows) in enumerate(forest):
        if not rows:
            continue
        if tree_num:
            out.append("")
        out.append(_card_header(rows[0]["node"], glyphs, c, width, framed))
        body = _format_rail_rows(
            rows[1:], glyphs, c, risks_by_node, width - 3, loc_w=loc_w
        )
        gutter = c(glyphs["card_body"], DIM)
        out.extend(f"  {gutter}{line}" for line in body)
        out.append("  " + c(glyphs["card_end"], DIM))
    return out


def _format_tree_rows(
    rows: List[Dict[str, object]],
    glyphs: Dict[str, str],
    c: Painter,
) -> List[str]:
    """Render call_tree()/call_forest() rows into printable lines.

    Shared by the CALL FLOW dashboard section and ``render_tree()`` so both
    get the same branch-drawing logic — and the same ASCII fallback — from
    one place.
    """
    out = []
    for row in rows:
        n: Dict[str, object] = row["node"]  # type: ignore[assignment]
        last: List[bool] = row["last"]  # type: ignore[assignment]
        prefix = ""
        for i, is_last in enumerate(last):
            if i == len(last) - 1:
                prefix += glyphs["branch_last"] if is_last else glyphs["branch_mid"]
            else:
                prefix += glyphs["blank"] if is_last else glyphs["vert"]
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
            tags.append(c(glyphs["repeat"], DIM))
        out.append(f"{prefix}{label} {' '.join(tags)} {c(node_ref(n), DIM)}".rstrip())
    return out


def _legend_line(
    forest,
    risks_by_node: Dict[int, List[Dict[str, object]]],
    glyphs: Dict[str, str],
    c: Painter,
):
    """A one-line key for exactly the symbols this report actually used.

    Showing the full vocabulary on every report would be noise; a project with
    no model calls should never have to wonder what LLM means.
    """
    nodes = [row["node"] for _root, rows in forest for row in rows]
    repeats = any(row["repeat"] for _root, rows in forest for row in rows)
    entries = any(n.get("entry") for n in nodes)

    items: List[tuple] = []
    if entries:
        items.append((f"{glyphs['entry']} entry", c(glyphs["entry"], BLUE) + " entry"))
    if any(n.get("routes") for n in nodes):
        items.append((f"{glyphs['route']} route", c(glyphs["route"], MAGENTA) + " route"))
    if any(int(n["i"]) in risks_by_node for n in nodes if "i" in n):
        items.append((f"{glyphs['risk']} risk", c(glyphs["risk"], RED, BOLD) + " risk"))
    if any(n.get("dead") for n in nodes):
        items.append((f"{glyphs['dead']} dead", c(glyphs["dead"], RED) + " dead"))
    if any(n.get("stub") for n in nodes):
        items.append((f"{glyphs['stub']} stub", c(glyphs["stub"], YELLOW) + " stub"))
    if repeats:
        items.append((f"{glyphs['repeat']} seen", c(glyphs["repeat"], DIM) + " seen"))

    codes = sorted({code for n in nodes for code in _effect_codes(n)})
    if codes:
        items.append((" ".join(codes), " ".join(_paint_code(c, code) for code in codes)))

    if not items:
        return "", ""
    return "  ".join(p for p, _ in items), "  ".join(painted for _, painted in items)


def render_sequence(
    payload: Dict[str, object],
    roots: List[int],
    max_depth: int = 4,
    max_steps: int = 40,
    color: Optional[bool] = None,
    charset: Optional[str] = None,
    width: Optional[int] = None,
) -> str:
    """Sequence diagrams as plain-text tables.

    The call graph answers "what can this reach"; a sequence answers "what
    does it do, in what order" — which is the question you actually have when
    someone hands you an endpoint and asks what happens when it is hit.

    Order comes from source lines, so a branch not taken still appears and a
    loop appears once. That is stated in the footer rather than implied.
    """
    c = Painter(_color_enabled() if color is None else color)
    g = GLYPHS[charset or "unicode"]
    width = layout_width() if width is None else width
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    out: List[str] = []

    at_w = 16

    for root_num, root in enumerate(roots):
        steps = call_sequence(payload, root, max_depth=max_depth, max_steps=max_steps)
        node = nodes[root]
        if root_num:
            out.append("")
        title = str(node.get("qual") or node.get("name"))
        tail = ""
        routes = node.get("routes") or []
        if routes:
            r = routes[0]  # type: ignore[index]
            tail = f"   {g['route']} {r['m']} {r['p']}"
        out.append(c(f"  SEQUENCE  {title}", BOLD) + c(tail, MAGENTA))
        out.append(c(f"            {node_ref(node)}", DIM))

        if not steps:
            out.append(c("            (calls nothing and touches nothing external)", DIM))
            continue

        # the high-level view: who takes part, in first-appearance order.
        # the root's own module is not a "participant" — it is the subject.
        participants: List[str] = []
        home = str(node.get("module"))
        for step in steps:
            if step["kind"] == "call":
                name = str(nodes[int(step["target"])]["module"])  # type: ignore[index]
                if name == home:
                    continue
            else:
                name = str(step["target"]["p"])  # type: ignore[index]
            if name not in participants:
                participants.append(name)
        if participants:
            out.append("")
            joined = f" {g['dot']} ".join(participants[:8])
            out.append(c("            touches  ", DIM) + joined)

        # size the columns to this sequence rather than a guess
        from_w = max(
            len("  " * int(s["depth"]) + str(nodes[int(s["from"])].get("qual") or ""))
            for s in steps
        )
        from_w = max(14, min(34, from_w))
        to_w = max(24, width - from_w - at_w - 14)

        out.append("")
        header = f"     #  {'FROM'.ljust(from_w)}    {'TO'.ljust(to_w)}  AT"
        out.append(c(header, DIM))
        rule = (
            "    " + g["rule"] * 2 + "  " + g["rule"] * from_w + "    "
            + g["rule"] * to_w + "  " + g["rule"] * at_w
        )
        out.append(c(rule, DIM))

        for number, step in enumerate(steps, 1):
            src = nodes[int(step["from"])]
            indent = "  " * int(step["depth"])
            frm = _truncate_left(
                str(src.get("qual") or src.get("name")), from_w - len(indent), g["ellipsis"]
            )
            frm_cell = (indent + frm).ljust(from_w)

            if step["kind"] == "call":
                dst = nodes[int(step["target"])]
                arrow = c(g["arrow_call"], DIM)
                to_plain = str(dst.get("qual") or dst.get("name"))
                to_cell = _truncate_left(to_plain, to_w, g["ellipsis"]).ljust(to_w)
                to_painted = to_cell
            else:
                effect: Dict[str, object] = step["target"]  # type: ignore[assignment]
                arrow = c(g["arrow_eff"], DIM)
                code = EFFECT_CODES.get(str(effect["k"]), str(effect["k"]).upper()[:5])
                # the code and the call are what identify this step; a literal
                # URL is a bonus that only earns space if there is room left
                to_plain = f"{code} {effect['l']}"
                if len(to_plain) > to_w:
                    to_plain = _truncate_left(to_plain, to_w, g["ellipsis"])
                elif effect.get("t"):
                    room = to_w - len(to_plain) - 2
                    if room >= 12:
                        url = str(effect["t"])
                        if len(url) > room:
                            url = url[: room - len(g["ellipsis"])] + g["ellipsis"]
                        to_plain = f"{to_plain}  {url}"
                to_cell = to_plain
                painted_code = _paint_code(c, code)
                to_painted = (
                    to_cell.replace(code, painted_code, 1) if to_cell.startswith(code)
                    else to_cell
                ) + " " * max(0, to_w - len(to_cell))

            loc = f"{src['file']}:{step['line']}"
            out.append(
                f"    {number:>2}  {frm_cell}  {arrow} {to_painted}  {c(loc, DIM)}".rstrip()
            )

        out.append("")
        out.append(
            c(
                "            order follows the source, so an untaken branch still "
                "appears and a loop appears once",
                DIM,
            )
        )
    return _finish("\n".join(out) + "\n", charset)


def render_legend(
    color: Optional[bool] = None,
    charset: Optional[str] = None,
    width: int = 100,
) -> str:
    """The full reference chart behind ``codepath legend``."""
    c = Painter(_color_enabled() if color is None else color)
    g = GLYPHS[charset or "unicode"]
    inner = min(74, max(58, width - 4))

    def box(text_plain: str, text_painted: Optional[str] = None) -> str:
        painted = text_painted if text_painted is not None else text_plain
        pad = " " * max(0, inner - len(text_plain))
        return f"  {c(g['box_v'], DIM)} {painted}{pad} {c(g['box_v'], DIM)}"

    out: List[str] = []
    out.append("  " + c(g["box_tl"] + g["box_h"] * (inner + 2) + g["box_tr"], DIM))
    out.append(box("codepath symbol reference", c("codepath symbol reference", BOLD)))
    out.append(box(""))

    out.append(box("STRUCTURE", c("STRUCTURE", BOLD)))
    for sym, desc, col in (
        (g["entry"], "entrypoint - execution starts here", BLUE),
        (g["node"], "function (root of a trace)", None),
        (g["arrow_mid"].strip(), "calls", None),
        (g["arrow_last"].strip(), "calls (last child)", None),
        (g["repeat"], "already shown above, not expanded again", None),
        (g["leader"] * 3, "leader to the file:line column", None),
    ):
        plain = f"  {sym:<5} {desc}"
        painted = f"  {c(sym, col) if col else sym}{' ' * max(0, 5 - len(sym))} {desc}"
        out.append(box(plain, painted))

    out.append(box(""))
    out.append(box("STATUS", c("STATUS", BOLD)))
    for sym, desc, col in (
        (g["risk"], "risk flag (shell=True, verify=False, eval, ...)", RED),
        (g["dead"], "uncalled - nothing in this project reaches it", RED),
        (g["stub"], "stub - empty body or NotImplementedError", YELLOW),
        (g["route"], "exposed as a route, command, or task", MAGENTA),
    ):
        plain = f"  {sym:<5} {desc}"
        painted = f"  {c(sym, col)}{' ' * max(0, 5 - len(sym))} {desc}"
        out.append(box(plain, painted))

    out.append(box(""))
    out.append(box("BEHAVIOUR - what a function reaches out to",
                   c("BEHAVIOUR", BOLD) + " - what a function reaches out to"))
    for code in sorted(set(EFFECT_CODES.values())):
        desc = EFFECT_HELP.get(code, "")
        plain = f"  {code:<6} {desc}"
        painted = f"  {_paint_code(c, code)}{' ' * max(0, 6 - len(code))} {desc}"
        out.append(box(plain, painted))

    out.append("  " + c(g["box_bl"] + g["box_h"] * (inner + 2) + g["box_br"], DIM))
    out.append("")
    out.append(c("  Colour is a second channel only - every symbol and code reads", DIM))
    out.append(c("  the same with --color never or --charset ascii.", DIM))
    return _finish("\n".join(out) + "\n", charset)


def render(
    payload: Dict[str, object],
    color: Optional[bool] = None,
    charset: Optional[str] = None,
    top: int = 12,
    show_flow: bool = True,
    tree_depth: int = 3,
    style: str = "dense",
    show_legend: bool = True,
    width: Optional[int] = None,
) -> str:
    c = Painter(_color_enabled() if color is None else color)
    glyphs = GLYPHS[charset or "unicode"]
    e = glyphs["ellipsis"]
    dot = glyphs["dot"]
    m: Dict[str, object] = payload["metrics"]  # type: ignore[assignment]
    meta: Dict[str, object] = payload["meta"]  # type: ignore[assignment]
    nodes: List[Dict[str, object]] = payload["nodes"]  # type: ignore[assignment]
    findings: Dict[str, object] = payload["findings"]  # type: ignore[assignment]
    width = layout_width() if width is None else width
    risks_by_node: Dict[int, List[Dict[str, object]]] = {}
    for risk in findings["risks"]:  # type: ignore[union-attr]
        risks_by_node.setdefault(int(risk["n"]), []).append(risk)
    out: List[str] = []

    out.append(c(f"codepath {dot} {meta['root']}", BOLD))
    out.append(
        c(
            f"{m['files']} files {dot} {m['loc']:,} lines {dot} {m['functions']} functions {dot} "
            f"{m['classes']} classes {dot} scanned in {meta['duration_ms']}ms",
            DIM,
        )
    )
    out.append("")

    # -- dashboard -------------------------------------------------------
    pct = float(m.get("reachable_pct", 0))
    reach_color = GREEN if pct >= 80 else (YELLOW if pct >= 50 else RED)
    out.append(c("  KEY METRICS", BOLD))
    out.append(
        f"  reachable      {c(_bar(pct, glyphs), reach_color)} {pct}%  "
        f"({m['reachable']}/{m['functions']} functions from {m['entrypoints']} entrypoints)"
    )
    dead_pct = 100.0 * int(m["dead"]) / max(1, int(m["functions"]))
    dead_color = GREEN if dead_pct < 5 else (YELLOW if dead_pct < 20 else RED)
    out.append(
        f"  uncalled       {c(_bar(dead_pct, glyphs), dead_color)} {dead_pct:.1f}%  "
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
        out.append(c("  EXTERNAL SERVICES", BOLD))
        out.extend(
            "    " + line
            for line in textwrap.wrap(providers, width=max(40, width - 6)) or [""]
        )
        out.append("")

    # -- entrypoints -----------------------------------------------------
    entry_idx: List[int] = payload["entrypoints"]  # type: ignore[assignment]
    real_entries = [i for i in entry_idx if nodes[i].get("entry") != "import-time"]
    # in dense style the call flow already roots at these and names how each is
    # reached, so a separate list would just say it twice
    if real_entries and not (style == "dense" and show_flow):
        out.append(c("  ENTRYPOINTS", BOLD))
        for i in real_entries[:top]:
            n = nodes[i]
            out.append(
                f"    {c(str(n.get('entry')), BLUE):<24} {node_label(n)}  {c(node_ref(n), DIM)}"
            )
        if len(real_entries) > top:
            out.append(c(f"    {e} {len(real_entries) - top} more", DIM))
        out.append("")

    # -- call flow ---------------------------------------------------------
    if show_flow and real_entries:
        forest = call_forest(payload, real_entries[:top], max_depth=tree_depth)
        shown = sum(len(rows) for _, rows in forest)
        header = "  CALL FLOW"
        legend_plain, legend_painted = ("", "")
        if show_legend and style == "dense":
            legend_plain, legend_painted = _legend_line(forest, risks_by_node, glyphs, c)
        if legend_plain:
            gap = max(2, width - len(header) - len(legend_plain) - 2)
            out.append(c(header, BOLD) + " " * gap + legend_painted)
        else:
            out.append(c(header, BOLD))
        out.append("")
        flow_loc_w = max(
            LOC_W, measure_loc_width([r for _root, rows in forest for r in rows])
        )
        if style == "box":
            out.extend(
                _format_boxed(forest, glyphs, c, risks_by_node, width, loc_w=flow_loc_w)
            )
        elif style == "hybrid":
            out.extend(
                _format_cards(forest, glyphs, c, risks_by_node, width, loc_w=flow_loc_w)
            )
        else:
            for tree_num, (_root, rows) in enumerate(forest):
                if not rows:
                    continue
                if tree_num > 0:
                    out.append("")
                if style == "dense":
                    lines = _format_rail_rows(
                        rows, glyphs, c, risks_by_node, width - 4, loc_w=flow_loc_w
                    )
                else:
                    lines = _format_tree_rows(rows, glyphs, c)
                out.extend(f"  {line}" for line in lines)
        out.append("")
        if len(real_entries) > len(forest):
            out.append(c(f"    {e} {len(real_entries) - len(forest)} more entrypoint(s) not shown", DIM))
        out.append(
            c(
                f"    ({shown} nodes, depth {tree_depth} {dot} use `codepath trace SYMBOL` "
                "for a deeper look at one function)",
                DIM,
            )
        )
        out.append("")

    # -- dead code -------------------------------------------------------
    dead: List[int] = findings["dead"]  # type: ignore[assignment]
    if dead:
        out.append(c(f"  UNCALLED FUNCTIONS ({len(dead)})", BOLD))
        name_w = max(24, min(52, width - 44))
        for i in dead[:top]:
            n = nodes[i]
            conf = str(n.get("dead"))
            col = RED if conf == "certain" else (YELLOW if conf == "likely" else DIM)
            label = str(n.get("qual") or n.get("name")) if style == "dense" else node_label(n)
            label = _truncate_left(label, name_w - 1, e)
            fill = max(1, name_w - len(label) - 1)
            out.append(
                f"    {c(glyphs['dead'], col)} {c(conf.ljust(8), col)} {label} "
                f"{c(glyphs['leader'] * fill, DIM)} {c(node_ref(n).ljust(LOC_W), DIM)} "
                f"{c(str(n['loc']) + ' loc', DIM)}"
            )
            if n.get("why"):
                out.append(c(f"      {' ' * 9}{n['why']}", DIM))
        if len(dead) > top:
            out.append(c(f"    {e} {len(dead) - top} more (use --format json or the HTML report)", DIM))
        out.append("")

    islands: List[List[int]] = findings["islands"]  # type: ignore[assignment]
    if islands:
        out.append(c(f"  DEAD CLUSTERS ({len(islands)})", BOLD))
        for cluster in islands[:5]:
            head = nodes[cluster[0]]
            names = ", ".join(str(nodes[i]["name"]) for i in cluster[:6])
            more = f" +{len(cluster) - 6}" if len(cluster) > 6 else ""
            head_text = f"    {len(cluster):>3} functions in {head['module']}: "
            names = textwrap.shorten(
                names + more, width=max(30, width - len(head_text)), placeholder=f" {e}"
            )
            out.append(head_text + names)
        out.append("")

    # -- risks -----------------------------------------------------------
    risks: List[Dict[str, object]] = findings["risks"]  # type: ignore[assignment]
    if risks:
        out.append(c(f"  RISK FLAGS ({len(risks)})", BOLD))
        shown_risks = risks[:top]
        loc_w = min(
            MAX_LOC_W,
            max(len(f"{nodes[int(r['n'])]['file']}:{r['line']}") for r in shown_risks),
        )
        msg_w = max(30, width - loc_w - 20)
        for r in shown_risks:
            n = nodes[int(r["n"])]
            col = RED if r["sev"] == "high" else YELLOW
            msg = textwrap.shorten(str(r["msg"]), width=msg_w, placeholder=f" {e}")
            fill = max(1, msg_w - len(msg) + 1)
            loc = f"{n['file']}:{r['line']}"
            out.append(
                f"    {c(glyphs['risk'], col)} {c(str(r['sev']).ljust(6), col)} {msg} "
                f"{c(glyphs['leader'] * fill, DIM)} {c(loc, DIM)}"
            )
        out.append("")

    hotspots: List[int] = findings["hotspots"]  # type: ignore[assignment]
    if hotspots:
        out.append(c("  COMPLEXITY HOTSPOTS", BOLD))
        name_w = max(24, min(52, width - 44))
        for i in hotspots[:top // 2 or 5]:
            n = nodes[i]
            label = str(n.get("qual") or n.get("name")) if style == "dense" else node_label(n)
            label = _truncate_left(label, name_w - 1, e)
            fill = max(1, name_w - len(label) - 1)
            col = YELLOW if int(n["cx"]) >= int(payload["thresholds"]["complex"]) else None  # type: ignore[index]
            cx = f"cx {str(n['cx']).rjust(3)}"
            out.append(
                f"    {c(cx, col) if col else cx}  {label} "
                f"{c(glyphs['leader'] * fill, DIM)} {c(node_ref(n), DIM)}"
            )
        out.append("")

    if findings.get("orphan_modules"):
        mods = findings["orphan_modules"]  # type: ignore[assignment]
        out.append(c(f"  MODULES NOTHING IMPORTS ({len(mods)})", BOLD))
        joined = ", ".join(str(x) for x in mods[:10])
        out.extend(
            "    " + line
            for line in textwrap.wrap(joined, width=max(40, width - 6)) or [""]
        )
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

    return _finish("\n".join(out).rstrip() + "\n", charset)


def render_tree(
    payload: Dict[str, object],
    root_index: int,
    max_depth: int = 4,
    color: Optional[bool] = None,
    charset: Optional[str] = None,
    style: str = "dense",
    width: Optional[int] = None,
) -> str:
    """ASCII call tree — the terminal version of fanning a node out."""
    c = Painter(_color_enabled() if color is None else color)
    glyphs = GLYPHS[charset or "unicode"]
    width = layout_width() if width is None else width
    rows = call_tree(payload, root_index, max_depth=max_depth)
    if style == "dense":
        risks_by_node: Dict[int, List[Dict[str, object]]] = {}
        for risk in payload["findings"]["risks"]:  # type: ignore[index]
            risks_by_node.setdefault(int(risk["n"]), []).append(risk)
        lines = _format_rail_rows(rows, glyphs, c, risks_by_node, width)
    else:
        lines = _format_tree_rows(rows, glyphs, c)
    return "\n".join(lines) + "\n"

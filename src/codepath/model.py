"""Data model for a analyzed project.

Everything here is a plain dataclass so per-file analysis results can be shipped
between processes when ``--jobs`` is greater than one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# leaf records attached to a function
# ---------------------------------------------------------------------------


@dataclass
class Effect:
    """An outbound side effect: an HTTP call, an LLM call, a query, a spawn."""

    kind: str  # http | llm | db | cache | cloud | queue | fs | process | net | crypto | env | ml | api
    provider: str  # "requests", "openai", "boto3", ...
    label: str  # "requests.get"
    line: int
    target: Optional[str] = None  # literal URL / path / table when we can see one
    detail: Optional[str] = None


@dataclass
class Route:
    """An inbound API surface: something the outside world can call."""

    framework: str  # fastapi | flask | django | click | celery | aws_lambda | ...
    method: str  # GET / POST / CLI / TASK / ...
    path: str
    line: int


@dataclass
class Risk:
    """A pattern worth a second look. Deliberately conservative."""

    code: str
    message: str
    line: int
    severity: str = "medium"  # high | medium | low


# ---------------------------------------------------------------------------
# nodes
# ---------------------------------------------------------------------------


@dataclass
class FuncNode:
    """A callable (or the synthetic ``<module>`` node holding top-level code)."""

    id: str  # "pkg.mod:Class.method"
    name: str
    qualname: str  # "Class.method"
    module: str
    file: str
    line: int
    end_line: int
    kind: str = "function"  # function | method | module | property
    cls: Optional[str] = None
    is_async: bool = False
    decorators: List[str] = field(default_factory=list)
    params: List[str] = field(default_factory=list)
    signature: str = ""
    returns: Optional[str] = None
    loc: int = 0
    complexity: int = 1
    doc: Optional[str] = None
    is_stub: bool = False
    is_test: bool = False
    is_dunder: bool = False
    is_private: bool = False
    is_exported: bool = False
    is_abstract: bool = False
    is_overload: bool = False
    is_nested: bool = False
    effects: List[Effect] = field(default_factory=list)
    routes: List[Route] = field(default_factory=list)
    risks: List[Risk] = field(default_factory=list)

    # ---- filled in by the graph pass -------------------------------------
    is_entry: bool = False
    entry_reason: Optional[str] = None
    is_override: bool = False
    fan_in: int = 0
    fan_out: int = 0
    depth: Optional[int] = None  # hops from the nearest entrypoint
    reachable: bool = False
    dead: bool = False
    dead_confidence: Optional[str] = None  # certain | likely | maybe
    dead_reason: Optional[str] = None
    island: Optional[int] = None  # index of the dead cluster this belongs to
    subtree_size: int = 0

    @property
    def label(self) -> str:
        return self.qualname if self.kind != "module" else self.module


@dataclass
class ClassNode:
    id: str
    name: str
    module: str
    file: str
    line: int
    end_line: int
    bases: List[str] = field(default_factory=list)
    decorators: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    methods: List[str] = field(default_factory=list)  # FuncNode ids
    attr_types: Dict[str, str] = field(default_factory=dict)  # self.x -> ClassName


@dataclass
class ImportRef:
    """One name brought into a module's namespace."""

    alias: str  # local binding
    module: str  # source module ("requests", "pkg.util")
    symbol: Optional[str] = None  # None for `import x`, else `from m import symbol`
    line: int = 0
    is_relative: bool = False


@dataclass
class ModuleNode:
    id: str  # dotted module path
    file: str
    loc: int = 0
    doc: Optional[str] = None
    imports: List[ImportRef] = field(default_factory=list)
    exports: List[str] = field(default_factory=list)  # __all__
    has_main_guard: bool = False
    is_test: bool = False
    is_init: bool = False
    parse_error: Optional[str] = None
    package: Optional[str] = None


# ---------------------------------------------------------------------------
# edges
# ---------------------------------------------------------------------------


@dataclass
class Edge:
    src: str
    dst: str
    line: int = 0
    kind: str = "call"  # call | decorator | reference | define
    confidence: float = 1.0


@dataclass
class RawCall:
    """An unresolved call site, produced by the per-file pass."""

    src: str  # FuncNode id of the caller
    dotted: str  # "self.foo", "requests.get", "helper"
    line: int
    kind: str = "call"
    via_call: bool = False  # the receiver was itself a call, e.g. get_client().run()
    arg_strings: List[str] = field(default_factory=list)
    kwargs: Dict[str, str] = field(default_factory=dict)


@dataclass
class FileResult:
    """Everything one source file contributes. Picklable on purpose."""

    module: ModuleNode
    functions: List[FuncNode] = field(default_factory=list)
    classes: List[ClassNode] = field(default_factory=list)
    calls: List[RawCall] = field(default_factory=list)
    # local variable -> class name, per function id (for `x = Thing(); x.run()`)
    var_types: Dict[str, Dict[str, str]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# whole project
# ---------------------------------------------------------------------------


@dataclass
class Project:
    root: str
    modules: Dict[str, ModuleNode] = field(default_factory=dict)
    functions: Dict[str, FuncNode] = field(default_factory=dict)
    classes: Dict[str, ClassNode] = field(default_factory=dict)
    edges: List[Edge] = field(default_factory=list)
    unresolved: List[RawCall] = field(default_factory=list)
    external_calls: Dict[str, int] = field(default_factory=dict)
    errors: List[Tuple[str, str]] = field(default_factory=list)
    cycles: List[List[str]] = field(default_factory=list)
    islands: List[List[str]] = field(default_factory=list)
    stats: Dict[str, float] = field(default_factory=dict)
    truncated: bool = False
    dropped_nodes: int = 0

    # adjacency, rebuilt whenever edges change
    _out: Dict[str, Set[str]] = field(default_factory=dict, repr=False)
    _in: Dict[str, Set[str]] = field(default_factory=dict, repr=False)

    def index(self) -> None:
        out: Dict[str, Set[str]] = {fid: set() for fid in self.functions}
        inn: Dict[str, Set[str]] = {fid: set() for fid in self.functions}
        for e in self.edges:
            if e.src in out and e.dst in inn:
                out[e.src].add(e.dst)
                inn[e.dst].add(e.src)
        self._out, self._in = out, inn
        for fid, fn in self.functions.items():
            fn.fan_out = len(out[fid])
            fn.fan_in = len(inn[fid])

    def callees(self, fid: str) -> Set[str]:
        return self._out.get(fid, set())

    def callers(self, fid: str) -> Set[str]:
        return self._in.get(fid, set())

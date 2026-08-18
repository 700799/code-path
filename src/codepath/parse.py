"""Per-file AST pass.

This stage is purely structural: it records what exists and what each function
calls, without deciding what any of it means. Name resolution and effect
classification happen later in :mod:`codepath.resolve`, once every module is
known. Keeping the split lets this stage run in a process pool.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .model import ClassNode, FileResult, FuncNode, ImportRef, ModuleNode, RawCall, Route
from .signatures import FRAMEWORK_MARKERS, ROUTE_DECORATORS

BRANCHING = (
    ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With,
    ast.AsyncWith, ast.Assert, ast.IfExp, ast.comprehension,
)

MAX_ARG_STRINGS = 6

# the object a route decorator hangs off, by its constructor name
APP_TYPES = {
    "FastAPI": "fastapi",
    "APIRouter": "fastapi",
    "Flask": "flask",
    "Blueprint": "flask",
    "Starlette": "starlette",
    "Sanic": "sanic",
    "Quart": "quart",
    "Celery": "celery",
    "Typer": "typer",
    "Group": "click",
    "FastMCP": "mcp",
    "Server": "mcp",
    "Bot": "bot",
    "Application": "bot",
    "Dispatcher": "bot",
    "Router": "bot",
    "APIGatewayRestResolver": "aws_lambda",
}


def _unparse(node: Optional[ast.AST]) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)  # type: ignore[attr-defined]
    except Exception:
        return ""


def dotted_name(node: ast.AST) -> Tuple[Optional[str], bool]:
    """Flatten ``a.b.c`` into ``"a.b.c"``.

    Returns ``(name, via_call)`` where *via_call* means a call appeared in the
    receiver chain (``make_client().send()``), which weakens later resolution.
    """
    parts: List[str] = []
    via_call = False
    cur: ast.AST = node
    while True:
        if isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        elif isinstance(cur, ast.Call):
            via_call = True
            cur = cur.func
        elif isinstance(cur, ast.Subscript):
            cur = cur.value
        elif isinstance(cur, ast.Await):
            cur = cur.value
        elif isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts)), via_call
        else:
            return (".".join(reversed(parts)) or None, via_call) if parts else (None, via_call)


def _string_args(call: ast.Call) -> Tuple[List[str], Dict[str, str]]:
    args: List[str] = []
    kwargs: Dict[str, str] = {}
    for a in call.args[:MAX_ARG_STRINGS]:
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            args.append(a.value[:200])
        elif isinstance(a, ast.JoinedStr):
            pieces = [
                v.value for v in a.values
                if isinstance(v, ast.Constant) and isinstance(v.value, str)
            ]
            if pieces:
                args.append("".join(pieces)[:200])
    for kw in call.keywords[:MAX_ARG_STRINGS]:
        if kw.arg is None:
            continue
        if isinstance(kw.value, ast.Constant):
            kwargs[kw.arg] = repr(kw.value.value)[:80]
        else:
            kwargs[kw.arg] = _unparse(kw.value)[:80]
    return args, kwargs


def _is_stub(body: List[ast.stmt]) -> bool:
    stmts = list(body)
    if stmts and isinstance(stmts[0], ast.Expr) and isinstance(
        getattr(stmts[0], "value", None), ast.Constant
    ) and isinstance(stmts[0].value.value, str):  # type: ignore[attr-defined]
        stmts = stmts[1:]
    if not stmts:
        return True
    if len(stmts) > 1:
        return False
    s = stmts[0]
    if isinstance(s, ast.Pass):
        return True
    if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis:
        return True
    if isinstance(s, ast.Raise):
        exc = s.exc
        name = ""
        if isinstance(exc, ast.Call):
            name, _ = dotted_name(exc.func)
        elif isinstance(exc, ast.Name):
            name = exc.id
        return (name or "").endswith("NotImplementedError")
    return False


def _complexity(node: ast.AST) -> int:
    """Cyclomatic-ish complexity, not counting nested function bodies."""
    score = 1
    for child in _walk_shallow(node):
        if isinstance(child, BRANCHING):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
        elif hasattr(ast, "Match") and isinstance(child, getattr(ast, "match_case", ())):
            score += 1
    return score


def _walk_shallow(node: ast.AST):
    """Yield descendants but do not descend into nested function/class bodies."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        cur = stack.pop()
        yield cur
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(cur))


def _main_guard(node: ast.stmt) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if not isinstance(test, ast.Compare) or not isinstance(test.left, ast.Name):
        return False
    if test.left.id != "__name__":
        return False
    return any(
        isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators
    )


class FileAnalyzer:
    def __init__(self, module_name: str, path: str, rel_path: str, source: str):
        self.module_name = module_name
        self.path = path
        self.rel = rel_path
        self.source = source
        self.lines = source.count("\n") + 1
        self.module = ModuleNode(
            id=module_name,
            file=rel_path,
            loc=self.lines,
            is_init=Path(path).name == "__init__.py",
            package=module_name.rsplit(".", 1)[0] if "." in module_name else None,
        )
        self.functions: List[FuncNode] = []
        self.classes: List[ClassNode] = []
        self.calls: List[RawCall] = []
        self.var_types: Dict[str, Dict[str, str]] = {}
        self._module_fid = f"{module_name}:<module>"
        self._module_used = False
        # names a function merely *mentions* — callbacks, dispatch tables, exports
        self._loads: Dict[str, Dict[str, int]] = {}
        self._stores: Dict[str, set] = {}
        self._params: Dict[str, set] = {}

    # -- entry ------------------------------------------------------------
    def run(self) -> FileResult:
        try:
            tree = ast.parse(self.source, filename=self.path)
        except SyntaxError as exc:
            self.module.parse_error = f"line {exc.lineno}: {exc.msg}"
            return FileResult(module=self.module)
        except (ValueError, RecursionError) as exc:  # null bytes, absurd nesting
            self.module.parse_error = str(exc)[:200]
            return FileResult(module=self.module)

        self.module.doc = _short_doc(ast.get_docstring(tree))
        mod_node = FuncNode(
            id=self._module_fid,
            name="<module>",
            qualname="<module>",
            module=self.module_name,
            file=self.rel,
            line=1,
            end_line=self.lines,
            kind="module",
            loc=self.lines,
            doc=self.module.doc,
        )
        self.var_types[self._module_fid] = {}
        self._body(tree.body, owner=mod_node, cls=None, prefix="")
        self._emit_references()
        module_has_records = any(c.src == self._module_fid for c in self.calls)
        if self._module_used or self.module.has_main_guard or module_has_records:
            self.functions.append(mod_node)
        else:
            self.var_types.pop(self._module_fid, None)
            self.calls = [c for c in self.calls if c.src != self._module_fid]

        self.module.is_test = _is_test_path(self.rel)
        return FileResult(
            module=self.module,
            functions=self.functions,
            classes=self.classes,
            calls=self.calls,
            var_types=self.var_types,
        )

    # -- statement walking -------------------------------------------------
    def _body(self, body: List[ast.stmt], owner: FuncNode, cls: Optional[ClassNode], prefix: str):
        for stmt in body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                self._imports(stmt)
                continue
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._function(stmt, cls=cls, prefix=prefix, parent=owner)
                continue
            if isinstance(stmt, ast.ClassDef):
                self._class(stmt, prefix=prefix, parent=owner)
                continue
            if _main_guard(stmt):
                self.module.has_main_guard = True
                self._scan_expressions(stmt.body, owner)
                self._module_used = True
                continue
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                self._exports(stmt)
            self._scan_expressions([stmt], owner)
            if _has_call(stmt) and owner.kind == "module":
                self._module_used = True

    def _imports(self, stmt) -> None:
        if isinstance(stmt, ast.Import):
            for a in stmt.names:
                self.module.imports.append(
                    ImportRef(alias=a.asname or a.name.split(".")[0], module=a.name, line=stmt.lineno)
                )
        else:
            base = stmt.module or ""
            rel = stmt.level > 0
            if rel:
                base = _resolve_relative(self.module_name, stmt.level, base)
            for a in stmt.names:
                self.module.imports.append(
                    ImportRef(
                        alias=a.asname or a.name,
                        module=base,
                        symbol=a.name,
                        line=stmt.lineno,
                        is_relative=rel,
                    )
                )

    def _exports(self, stmt) -> None:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        for t in targets:
            if isinstance(t, ast.Name) and t.id == "__all__":
                val = stmt.value
                if isinstance(val, (ast.List, ast.Tuple)):
                    for elt in val.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            self.module.exports.append(elt.value)

    # -- definitions -------------------------------------------------------
    def _class(self, node: ast.ClassDef, prefix: str, parent: FuncNode) -> None:
        qual = f"{prefix}{node.name}"
        cls = ClassNode(
            id=f"{self.module_name}:{qual}",
            name=node.name,
            module=self.module_name,
            file=self.rel,
            line=node.lineno,
            end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
            bases=[b for b in (dotted_name(b)[0] for b in node.bases) if b],
            decorators=[_dec_name(d) for d in node.decorator_list],
            doc=_short_doc(ast.get_docstring(node)),
        )
        self.classes.append(cls)
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = self._function(stmt, cls=cls, prefix=f"{qual}.", parent=parent)
                if fn:
                    cls.methods.append(fn.id)
            elif isinstance(stmt, ast.ClassDef):
                self._class(stmt, prefix=f"{qual}.", parent=parent)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                self._record_attr_types(stmt, cls)
            else:
                self._scan_expressions([stmt], parent)

    def _function(
        self,
        node,
        cls: Optional[ClassNode],
        prefix: str,
        parent: Optional[FuncNode],
    ) -> Optional[FuncNode]:
        qual = f"{prefix}{node.name}"
        fid = f"{self.module_name}:{qual}"
        decorators = [_dec_name(d) for d in node.decorator_list]
        params = _params(node.args)
        is_nested = parent is not None and parent.kind == "function"

        fn = FuncNode(
            id=fid,
            name=node.name,
            qualname=qual,
            module=self.module_name,
            file=self.rel,
            line=node.lineno,
            end_line=getattr(node, "end_lineno", node.lineno) or node.lineno,
            kind="method" if cls is not None else "function",
            cls=cls.name if cls else None,
            is_async=isinstance(node, ast.AsyncFunctionDef),
            decorators=decorators,
            params=params,
            signature=_signature(node.name, node.args, node.returns),
            returns=_unparse(node.returns) or None,
            loc=max(1, (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1),
            complexity=_complexity(node),
            doc=_short_doc(ast.get_docstring(node)),
            is_stub=_is_stub(node.body),
            is_test=node.name.startswith("test_") or _is_test_path(self.rel),
            is_dunder=node.name.startswith("__") and node.name.endswith("__"),
            is_private=node.name.startswith("_") and not node.name.startswith("__"),
            is_exported=node.name in self.module.exports,
            is_abstract=any("abstractmethod" in d for d in decorators),
            is_overload=any(d.endswith("overload") for d in decorators),
            is_nested=is_nested,
        )
        if any(d.endswith(("property", "cached_property")) for d in decorators):
            fn.kind = "property"
        fn.routes = self._routes(node, decorators)
        self.functions.append(fn)
        self.var_types[fid] = _annotation_types(node.args)
        self._params[fid] = {p.lstrip("*") for p in params}

        # a closure only exists because its parent built it
        if is_nested and parent is not None:
            self.calls.append(RawCall(src=parent.id, dotted=qual, line=node.lineno, kind="define"))

        # decorators are themselves calls made at import time
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            name, via = dotted_name(target)
            if name:
                self.calls.append(
                    RawCall(src=fid, dotted=name, line=node.lineno, kind="decorator", via_call=via)
                )

        self._body(node.body, owner=fn, cls=None, prefix=f"{qual}.")
        if cls is not None:
            for stmt in ast.walk(node):
                if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    self._record_attr_types(stmt, cls, self_only=True)
        return fn

    def _routes(self, node, decorators: List[str]) -> List[Route]:
        routes: List[Route] = []
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            name, _ = dotted_name(target)
            if not name:
                continue
            leaf = name.rsplit(".", 1)[-1]
            spec = ROUTE_DECORATORS.get(leaf)
            if not spec:
                continue
            framework, method = spec
            if framework == "test":
                continue
            path = ""
            if isinstance(dec, ast.Call):
                args, _kw = _string_args(dec)
                if args:
                    path = args[0]
            has_marker = any(name.startswith(m) for m in FRAMEWORK_MARKERS) or "." in name
            if not path.startswith("/") and not has_marker:
                continue
            if framework == "web" and not path:
                # `@app.get` with no literal path is still a surface, just unnamed
                path = f"<{node.name}>"
            routes.append(
                Route(
                    framework=self._framework_for(name, framework),
                    method=method,
                    path=path or node.name,
                    line=node.lineno,
                )
            )
        return routes

    def _framework_for(self, dotted: str, default: str) -> str:
        """`@app.get` tells us little; `app = FastAPI()` tells us everything."""
        head = dotted.split(".")[0]
        receiver = self.var_types.get(self._module_fid, {}).get(head)
        if receiver:
            hit = APP_TYPES.get(receiver.split(".")[-1])
            if hit:
                return hit
        return _framework_of(dotted, default)

    def _record_attr_types(self, stmt, cls: ClassNode, self_only: bool = False) -> None:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        value = stmt.value
        ann = getattr(stmt, "annotation", None)
        tname = None
        if isinstance(value, ast.Call):
            tname, _ = dotted_name(value.func)
        if not tname and ann is not None:
            tname = _base_type(_unparse(ann))
        if not tname:
            return
        for t in targets:
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                cls.attr_types[t.attr] = tname
            elif not self_only and isinstance(t, ast.Name):
                cls.attr_types[t.id] = tname

    # -- expressions -------------------------------------------------------
    def _scan_expressions(self, stmts: List[ast.stmt], owner: FuncNode) -> None:
        vt = self.var_types.setdefault(owner.id, {})
        loads = self._loads.setdefault(owner.id, {})
        stores = self._stores.setdefault(owner.id, set())
        for stmt in stmts:
            for node in _walk_shallow_stmt(stmt):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    # `try: import x except ImportError:` and function-local
                    # imports are ordinary Python; without this their names
                    # never resolve and everything they reach looks dead
                    self._imports(node)
                elif isinstance(node, ast.Name):
                    if isinstance(node.ctx, ast.Load):
                        loads.setdefault(node.id, node.lineno)
                    else:
                        stores.add(node.id)
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    _learn_var_type(node, vt)
                elif isinstance(node, ast.Call):
                    name, via = dotted_name(node.func)
                    if not name:
                        continue
                    args, kwargs = _string_args(node)
                    self.calls.append(
                        RawCall(
                            src=owner.id,
                            dotted=name,
                            line=getattr(node, "lineno", owner.line),
                            via_call=via,
                            arg_strings=args,
                            kwargs=kwargs,
                        )
                    )
                elif isinstance(node, ast.Attribute):
                    name, _ = dotted_name(node)
                    if not name:
                        continue
                    # `os.environ["KEY"]` and friends read like calls to us
                    if name.startswith("os.environ"):
                        self.calls.append(
                            RawCall(src=owner.id, dotted="os.environ", line=node.lineno)
                        )
                    elif isinstance(node.ctx, ast.Load) and name.split(".")[0] in ("self", "cls"):
                        loads.setdefault(name, node.lineno)

    def _emit_references(self) -> None:
        """A name mentioned but not called still keeps its target alive.

        Dispatch tables, callback arguments, and re-exports all look like this.
        Local variables and parameters are filtered out here; anything left that
        does not resolve to a project symbol is dropped during resolution.
        """
        called = {(c.src, c.dotted) for c in self.calls}
        for src, loads in self._loads.items():
            skip = self._stores.get(src, set()) | self._params.get(src, set())
            for name, line in loads.items():
                if name in skip or (src, name) in called:
                    continue
                if name in ("self", "cls") or name.startswith("__"):
                    continue
                self.calls.append(
                    RawCall(src=src, dotted=name, line=line, kind="reference")
                )


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _walk_shallow_stmt(stmt: ast.stmt):
    """All nodes in a statement, skipping nested function and class bodies."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return
    yield stmt
    stack = list(ast.iter_child_nodes(stmt))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


def _has_call(stmt: ast.stmt) -> bool:
    return any(isinstance(n, ast.Call) for n in _walk_shallow_stmt(stmt))


def _learn_var_type(node, vt: Dict[str, str]) -> None:
    value = getattr(node, "value", None)
    ann = getattr(node, "annotation", None)
    tname = None
    if isinstance(value, ast.Call):
        tname, _ = dotted_name(value.func)
    if not tname and ann is not None:
        tname = _base_type(_unparse(ann))
    if not tname:
        return
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    for t in targets:
        if isinstance(t, ast.Name):
            vt[t.id] = tname


def _base_type(ann: str) -> Optional[str]:
    """`Optional[Client]` -> `Client`; `list[str]` -> None."""
    if not ann:
        return None
    ann = ann.strip().strip("'\"")
    for wrapper in ("Optional[", "Union[", "Awaitable[", "Coroutine["):
        if ann.startswith(wrapper):
            ann = ann[len(wrapper):].rstrip("]").split(",")[0].strip()
    if "[" in ann or "|" in ann or " " in ann:
        return None
    if ann in {"str", "int", "float", "bool", "bytes", "None", "Any", "object"}:
        return None
    return ann or None


def _params(args: ast.arguments) -> List[str]:
    out = []
    for a in list(getattr(args, "posonlyargs", [])) + list(args.args):
        out.append(a.arg)
    if args.vararg:
        out.append("*" + args.vararg.arg)
    for a in args.kwonlyargs:
        out.append(a.arg)
    if args.kwarg:
        out.append("**" + args.kwarg.arg)
    return out


def _annotation_types(args: ast.arguments) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for a in list(getattr(args, "posonlyargs", [])) + list(args.args) + list(args.kwonlyargs):
        if a.annotation is not None:
            t = _base_type(_unparse(a.annotation))
            if t:
                out[a.arg] = t
    return out


def _signature(name: str, args: ast.arguments, returns) -> str:
    try:
        rendered = _unparse(ast.arguments(
            posonlyargs=getattr(args, "posonlyargs", []),
            args=args.args,
            vararg=args.vararg,
            kwonlyargs=args.kwonlyargs,
            kw_defaults=args.kw_defaults,
            kwarg=args.kwarg,
            defaults=args.defaults,
        ))
    except Exception:
        rendered = ", ".join(_params(args))
    ret = _unparse(returns)
    sig = f"{name}({rendered})"
    return f"{sig} -> {ret}" if ret else sig


def _dec_name(node: ast.AST) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    name, _ = dotted_name(target)
    return name or _unparse(node)


def _short_doc(doc: Optional[str], limit: int = 240) -> Optional[str]:
    if not doc:
        return None
    text = " ".join(doc.strip().split())
    return text[: limit - 1] + "…" if len(text) > limit else text


def _is_test_path(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    name = low.rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py") or "/tests/" in "/" + low


def _framework_of(dotted: str, default: str) -> str:
    low = dotted.lower()
    for key, val in (
        ("click", "click"),
        ("typer", "typer"),
        ("celery", "celery"),
        ("flask", "flask"),
        ("blueprint", "flask"),
        ("fastapi", "fastapi"),
        ("router", "fastapi"),
        ("starlette", "starlette"),
        ("django", "django"),
        ("mcp", "mcp"),
        ("bot", "bot"),
    ):
        if key in low:
            return val
    return default


def _resolve_relative(module_name: str, level: int, base: str) -> str:
    parts = module_name.split(".")
    trimmed = parts[: max(0, len(parts) - level)]
    if base:
        trimmed = trimmed + base.split(".")
    return ".".join(trimmed)


def analyze_source(module_name: str, path: str, rel_path: str, source: str) -> FileResult:
    return FileAnalyzer(module_name, path, rel_path, source).run()


def analyze_file(args: Tuple[str, str, str]) -> FileResult:
    """Process-pool entry point. ``args`` is ``(path, rel_path, module_name)``."""
    path, rel_path, module_name = args
    try:
        source = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        mod = ModuleNode(id=module_name, file=rel_path, parse_error=str(exc)[:200])
        return FileResult(module=mod)
    return analyze_source(module_name, path, rel_path, source)

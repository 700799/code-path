"""Global name resolution.

Every call site collected by :mod:`codepath.parse` lands here as a dotted string
plus the context it appeared in. This module decides whether it points at
something in the project (an edge) or at the outside world (an effect), and
records how sure it is either way.

Nothing here is exact — Python is too dynamic for that — so every edge carries a
confidence and the report is honest about it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

from .model import ClassNode, Edge, Effect, FileResult, FuncNode, Project, RawCall, Risk
from .signatures import (
    HTTP_VERBS,
    IGNORED_CALLS,
    RISK_CALLS,
    RISK_KWARGS,
    classify,
    find_url,
)

BUILTIN_MODULES = {
    "os", "sys", "re", "json", "time", "datetime", "math", "random", "collections",
    "itertools", "functools", "typing", "pathlib", "logging", "dataclasses", "enum",
    "abc", "copy", "io", "csv", "uuid", "string", "textwrap", "traceback", "warnings",
    "argparse", "asyncio", "threading", "queue", "contextlib", "inspect", "types",
    "unittest", "pytest", "struct", "base64", "binascii", "gzip", "zipfile", "tarfile",
}

MIN_CONFIDENCE = 0.35


class Resolver:
    def __init__(self, project: Project, results: List[FileResult], guess_unique: bool = True):
        self.p = project
        self.guess_unique = guess_unique

        # module -> {name -> id}  (top-level functions and classes)
        self.module_symbols: Dict[str, Dict[str, str]] = defaultdict(dict)
        # class id -> {method name -> func id}
        self.class_methods: Dict[str, Dict[str, str]] = defaultdict(dict)
        # module -> {alias -> ImportRef}
        self.imports: Dict[str, Dict[str, object]] = defaultdict(dict)
        # func id -> {var -> type name}
        self.var_types: Dict[str, Dict[str, str]] = {}
        # unique-name fallback indexes
        self.by_func_name: Dict[str, List[str]] = defaultdict(list)
        self.by_method_name: Dict[str, List[str]] = defaultdict(list)
        # names referenced at import time (decorators); never "uncalled"
        self.import_time_refs: Set[str] = set()

        self._build_tables(results)

    # ------------------------------------------------------------------
    def _build_tables(self, results: List[FileResult]) -> None:
        p = self.p
        for r in results:
            mod = r.module
            p.modules[mod.id] = mod
            if mod.parse_error:
                p.errors.append((mod.file, mod.parse_error))
            for alias_ref in mod.imports:
                self.imports[mod.id][alias_ref.alias] = alias_ref
            for cls in r.classes:
                p.classes[cls.id] = cls
                self.module_symbols[cls.module][cls.name] = cls.id
            for fn in r.functions:
                p.functions[fn.id] = fn
                if fn.kind == "module":
                    continue
                if fn.cls is None and "." not in fn.qualname:
                    self.module_symbols[fn.module][fn.name] = fn.id
                    self.by_func_name[fn.name].append(fn.id)
                elif fn.cls is not None:
                    cls_qual = fn.qualname.rsplit(".", 1)[0]
                    self.class_methods[f"{fn.module}:{cls_qual}"][fn.name] = fn.id
                    self.by_method_name[fn.name].append(fn.id)
            self.var_types.update(r.var_types)

        # every method of every class also answers to its simple name
        for cls in p.classes.values():
            for fid in cls.methods:
                fn = p.functions.get(fid)
                if fn:
                    self.class_methods[cls.id].setdefault(fn.name, fid)

        # __all__ can be written below the definitions it names
        for fn in p.functions.values():
            mod = p.modules.get(fn.module)
            if mod is not None and mod.exports and fn.name in mod.exports:
                fn.is_exported = True

        self._mark_overrides()

    def _mark_overrides(self) -> None:
        for cls in self.p.classes.values():
            bases = self._project_bases(cls)
            if not bases:
                continue
            inherited: Set[str] = set()
            for b in bases:
                inherited.update(self.class_methods.get(b.id, {}).keys())
            for fid in cls.methods:
                fn = self.p.functions.get(fid)
                if fn and fn.name in inherited:
                    fn.is_override = True

    # ------------------------------------------------------------------
    # class helpers
    # ------------------------------------------------------------------
    def _lookup_class(self, name: str, module: str) -> Optional[ClassNode]:
        """Find a project class by the name a given module would use for it."""
        if not name:
            return None
        cid = self.module_symbols.get(module, {}).get(name)
        if cid and cid in self.p.classes:
            return self.p.classes[cid]
        imp = self.imports.get(module, {}).get(name)
        if imp is not None:
            target_mod = getattr(imp, "module", "")
            sym = getattr(imp, "symbol", None) or name
            cid = self.module_symbols.get(target_mod, {}).get(sym)
            if cid and cid in self.p.classes:
                return self.p.classes[cid]
        if "." in name:
            head, _, leaf = name.rpartition(".")
            imp = self.imports.get(module, {}).get(head.split(".")[0])
            if imp is not None:
                target = getattr(imp, "module", "") or ""
                symbol = getattr(imp, "symbol", None)
                # `import pkg.mod` -> pkg.mod.Class, and
                # `from pkg import mod` -> mod.Class both land here
                candidates = [target] if symbol is None else [f"{target}.{symbol}", target]
                for cand in candidates:
                    cid = self.module_symbols.get(cand, {}).get(leaf)
                    if cid and cid in self.p.classes:
                        return self.p.classes[cid]
        return None

    def _project_bases(self, cls: ClassNode, _seen: Optional[Set[str]] = None) -> List[ClassNode]:
        seen = _seen if _seen is not None else set()
        out: List[ClassNode] = []
        for bname in cls.bases:
            base = self._lookup_class(bname.split(".")[-1], cls.module) or self._lookup_class(
                bname, cls.module
            )
            if base and base.id not in seen:
                seen.add(base.id)
                out.append(base)
                out.extend(self._project_bases(base, seen))
        return out

    def _method_on(self, cls: ClassNode, name: str) -> Optional[str]:
        hit = self.class_methods.get(cls.id, {}).get(name)
        if hit:
            return hit
        for base in self._project_bases(cls):
            hit = self.class_methods.get(base.id, {}).get(name)
            if hit:
                return hit
        return None

    def _class_entry(self, cls: ClassNode) -> Optional[str]:
        """Instantiating a class calls its ``__init__`` (or a base's)."""
        return self._method_on(cls, "__init__") or self._method_on(cls, "__new__")

    # ------------------------------------------------------------------
    # the main loop
    # ------------------------------------------------------------------
    def resolve_all(self, calls: List[RawCall]) -> None:
        edges: Dict[Tuple[str, str, str], Edge] = {}
        for call in calls:
            if call.src not in self.p.functions:
                continue
            target, confidence, canonical = self._resolve(call)
            if target and target in self.p.functions:
                if call.kind == "decorator":
                    self.import_time_refs.add(target)
                elif call.kind == "reference":
                    confidence *= 0.8
                if target == call.src and call.kind != "define":
                    confidence = min(confidence, 0.9)  # self-recursion is real, keep it
                key = (call.src, target, call.kind)
                existing = edges.get(key)
                if existing is None or confidence > existing.confidence:
                    edges[key] = Edge(
                        src=call.src,
                        dst=target,
                        line=call.line,
                        kind=call.kind,
                        confidence=round(confidence, 2),
                    )
            elif canonical and call.kind in ("call", "decorator"):
                # a name merely mentioned is not a call to it
                self._record_external(call, canonical)

        self.p.edges = list(edges.values())
        for fid in self.import_time_refs:
            fn = self.p.functions.get(fid)
            if fn is not None:
                fn.entry_reason = fn.entry_reason or "referenced-at-import"

    def _resolve(self, call: RawCall) -> Tuple[Optional[str], float, Optional[str]]:
        """Return ``(target_fid, confidence, canonical_external_name)``."""
        dotted = call.dotted
        if not dotted:
            return None, 0.0, None
        src = self.p.functions[call.src]
        module = src.module
        parts = dotted.split(".")
        head, rest = parts[0], parts[1:]

        # -- explicit closure definition edge ---------------------------
        if call.kind == "define":
            return f"{module}:{dotted}", 1.0, None

        # -- self / cls -------------------------------------------------
        if head in ("self", "cls") and src.cls:
            cls = self._lookup_class(src.cls, module)
            if cls is not None and rest:
                hit = self._method_on(cls, rest[0])
                if hit and len(rest) == 1:
                    return hit, 1.0, None
                if len(rest) >= 2:
                    attr_type = cls.attr_types.get(rest[0])
                    if attr_type:
                        sub = self._lookup_class(attr_type.split(".")[-1], module)
                        if sub is not None:
                            hit = self._method_on(sub, rest[1])
                            if hit:
                                return hit, 0.85, None
                        canon = self._canonical_external(attr_type, rest[1:], module)
                        if canon:
                            return None, 0.0, canon
                if not hit:
                    return None, 0.0, None  # method on a base we cannot see
            return None, 0.0, None

        # -- a local (or module-level) variable with a known type -------
        vt = self.var_types.get(call.src, {})
        tname = vt.get(head) or self.var_types.get(f"{module}:<module>", {}).get(head)
        if tname and rest:
            cls = self._lookup_class(tname.split(".")[-1], module) or self._lookup_class(
                tname, module
            )
            if cls is not None:
                hit = self._method_on(cls, rest[0])
                if hit:
                    return hit, 0.8, None
            canon = self._canonical_external(tname, rest, module)
            if canon:
                return None, 0.0, canon

        # -- a nested function defined inside the caller ----------------
        nested = f"{module}:{src.qualname}.{head}"
        if not rest and nested in self.p.functions:
            return nested, 1.0, None

        # -- something this module imported -----------------------------
        imp = self.imports.get(module, {}).get(head)
        if imp is not None:
            target, conf, canon = self._via_import(imp, rest, module)
            if target or canon:
                return target, conf, canon

        # -- a symbol defined in this module ----------------------------
        sym = self.module_symbols.get(module, {}).get(head)
        if sym:
            resolved = self._enter_symbol(sym, rest)
            if resolved:
                return resolved, 1.0, None

        # -- a fully qualified project path -----------------------------
        for split in range(len(parts) - 1, 0, -1):
            cand_mod = ".".join(parts[:split])
            if cand_mod in self.p.modules:
                sym = self.module_symbols.get(cand_mod, {}).get(parts[split])
                if sym:
                    resolved = self._enter_symbol(sym, parts[split + 1:])
                    if resolved:
                        return resolved, 0.95, None

        # -- give up on precision, try a unique name --------------------
        if head in IGNORED_CALLS and not rest:
            return None, 0.0, None
        if call.kind == "reference":
            return None, 0.0, None  # only exact matches; a bare name is too weak to guess
        if self.guess_unique:
            leaf = parts[-1]
            if not rest:
                cands = self.by_func_name.get(leaf, [])
                if len(cands) == 1:
                    return cands[0], 0.5, None
            else:
                cands = self.by_method_name.get(leaf, [])
                if len(cands) == 1 and head not in BUILTIN_MODULES:
                    return cands[0], 0.4, None

        return None, 0.0, self._canonical_plain(dotted, module)

    # ------------------------------------------------------------------
    def _via_import(self, imp, rest: List[str], module: str):
        target_mod = getattr(imp, "module", "") or ""
        symbol = getattr(imp, "symbol", None)

        if symbol is None:
            # `import pkg.sub as p` -> the call is p.<something>
            for split in range(len(rest), 0, -1):
                cand_mod = ".".join([target_mod] + rest[:split - 1]) if split > 1 else target_mod
                name = rest[split - 1]
                if cand_mod in self.p.modules:
                    sym = self.module_symbols.get(cand_mod, {}).get(name)
                    if sym:
                        resolved = self._enter_symbol(sym, rest[split:])
                        if resolved:
                            return resolved, 1.0, None
            if target_mod in self.p.modules:
                return None, 0.0, None
            return None, 0.0, self._canonical_plain(".".join([target_mod] + rest), module)

        # `from m import S` — S may be a function, a class, or a submodule
        sym = self.module_symbols.get(target_mod, {}).get(symbol)
        if sym:
            resolved = self._enter_symbol(sym, rest)
            if resolved:
                return resolved, 1.0, None
        submodule = f"{target_mod}.{symbol}" if target_mod else symbol
        if submodule in self.p.modules and rest:
            sym = self.module_symbols.get(submodule, {}).get(rest[0])
            if sym:
                resolved = self._enter_symbol(sym, rest[1:])
                if resolved:
                    return resolved, 1.0, None
        if target_mod in self.p.modules or submodule in self.p.modules:
            return None, 0.0, None  # project-local but unresolvable; not an effect
        canon = ".".join([x for x in [target_mod, symbol] + rest if x])
        return None, 0.0, canon

    def _enter_symbol(self, sym_id: str, rest: List[str]) -> Optional[str]:
        """``sym_id`` is a function id or a class id; walk ``rest`` into it."""
        if sym_id in self.p.functions and not rest:
            return sym_id
        cls = self.p.classes.get(sym_id)
        if cls is not None:
            if not rest:
                return self._class_entry(cls)
            hit = self._method_on(cls, rest[0])
            if hit:
                return hit
            return None
        if sym_id in self.p.functions and rest:
            return None
        return None

    def _canonical_external(self, tname: str, rest: List[str], module: str) -> Optional[str]:
        """Turn `client` (typed `OpenAI`, imported from openai) into openai.OpenAI.x."""
        base = self._canonical_plain(tname, module) or tname
        return ".".join([base] + rest) if base else None

    def _canonical_plain(self, dotted: str, module: str) -> Optional[str]:
        if not dotted:
            return None
        parts = dotted.split(".")
        head = parts[0]
        imp = self.imports.get(module, {}).get(head)
        if imp is None:
            return dotted
        target_mod = getattr(imp, "module", "") or ""
        symbol = getattr(imp, "symbol", None)
        if target_mod in self.p.modules:
            return None
        if symbol is None:
            return ".".join([target_mod] + parts[1:])
        return ".".join([x for x in [target_mod, symbol] + parts[1:] if x])

    # ------------------------------------------------------------------
    def _record_external(self, call: RawCall, canonical: str) -> None:
        fn = self.p.functions.get(call.src)
        if fn is None:
            return
        leaf = canonical.rsplit(".", 1)[-1]
        if canonical in IGNORED_CALLS or (leaf in IGNORED_CALLS and "." not in canonical):
            return

        self.p.external_calls[canonical] = self.p.external_calls.get(canonical, 0) + 1

        spec = classify(canonical)
        if spec:
            kind, provider = spec
            label = _pretty_label(canonical, kind)
            target = find_url(call.arg_strings)
            detail = None
            if kind in ("http", "llm", "api") and leaf.lower() in HTTP_VERBS:
                detail = leaf.upper()
            if not _has_effect(fn, kind, label, call.line):
                fn.effects.append(
                    Effect(
                        kind=kind,
                        provider=provider,
                        label=label,
                        line=call.line,
                        target=target,
                        detail=detail,
                    )
                )

        risk = RISK_CALLS.get(canonical) or RISK_CALLS.get(leaf if "." not in canonical else "")
        if risk:
            code, severity, message = risk
            _add_risk(fn, Risk(code=code, message=message, line=call.line, severity=severity))
        if canonical == "yaml.load" and "Loader" in call.kwargs:
            fn.risks = [r for r in fn.risks if not (r.code == "unsafe-yaml" and r.line == call.line)]
        for key, value in call.kwargs.items():
            probe = f"{key}={value.strip()}"
            probe = probe.replace("'", "").replace('"', "")
            hit = RISK_KWARGS.get(probe)
            if hit:
                code, severity, message = hit
                _add_risk(
                    fn,
                    Risk(
                        code=code,
                        message=f"{message} ({canonical})",
                        line=call.line,
                        severity=severity,
                    ),
                )


def _has_effect(fn: FuncNode, kind: str, label: str, line: int) -> bool:
    """One line making two effects of the same kind is a double count, not two calls."""
    return any(e.line == line and (e.label == label or e.kind == kind) for e in fn.effects)


def _add_risk(fn: FuncNode, risk: Risk) -> None:
    if not any(r.code == risk.code and r.line == risk.line for r in fn.risks):
        fn.risks.append(risk)


def _pretty_label(canonical: str, kind: str) -> str:
    parts = canonical.split(".")
    if len(parts) <= 3:
        return canonical
    return f"{parts[0]}…{'.'.join(parts[-2:])}"


def build_project(root: str, results: List[FileResult], guess_unique: bool = True) -> Project:
    project = Project(root=root)
    resolver = Resolver(project, results, guess_unique=guess_unique)
    all_calls: List[RawCall] = []
    for r in results:
        all_calls.extend(r.calls)
    resolver.resolve_all(all_calls)
    project.edges = [e for e in project.edges if e.confidence >= MIN_CONFIDENCE]
    project.index()
    project.stats["call_sites"] = float(len(all_calls))
    project.stats["import_time_refs"] = float(len(resolver.import_time_refs))
    return project

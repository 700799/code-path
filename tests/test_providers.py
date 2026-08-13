"""The language-provider seam: registry lookups, parallel dispatch, and a
throwaway second provider proving the interface is actually implementable
end-to-end — not just a paper abstraction nobody could satisfy.
"""

from __future__ import annotations

from conftest import FIXTURE

from codepath import providers, scan_project


def test_python_provider_covers_py_and_pyi():
    assert providers.get_provider(".py").name == "python"
    assert providers.get_provider(".pyi").name == "python"
    assert {".py", ".pyi"} <= providers.all_extensions()


def test_get_provider_by_name():
    assert providers.get_provider_by_name("python").name == "python"
    assert providers.get_provider_by_name("nonexistent-language") is None


def test_get_provider_unknown_extension_is_none():
    assert providers.get_provider(".txt") is None


def test_parallel_dispatch_matches_serial():
    """The regression guard for provider dispatch through ProcessPoolExecutor —
    _dispatch() must stay a plain top-level function to survive pickling."""
    serial = scan_project([str(FIXTURE)], jobs=1)
    parallel = scan_project([str(FIXTURE)], jobs=2)
    assert serial["metrics"]["functions"] == parallel["metrics"]["functions"]
    assert len(serial["edges"]) == len(parallel["edges"])
    assert {n["id"] for n in serial["nodes"]} == {n["id"] for n in parallel["nodes"]}


def test_registering_a_second_provider_works_end_to_end(tmp_path):
    """Prove the seam is real: a from-scratch provider for a made-up extension
    flows all the way through discovery, resolution, the graph pass, and the
    report payload without touching any Python-specific code path."""
    from codepath.model import FileResult, FuncNode, ModuleNode
    from codepath.providers.base import LanguageProvider

    class FakeProvider(LanguageProvider):
        name = "fake-lang"
        extensions = (".fake",)

        def parse_file(self, path, rel_path, module_name):
            module = ModuleNode(id=module_name, file=rel_path, loc=3)
            fn = FuncNode(
                id=f"{module_name}:main",
                name="main",
                qualname="main",
                module=module_name,
                file=rel_path,
                line=1,
                end_line=3,
                loc=3,
            )
            return FileResult(module=module, functions=[fn])

    providers.register(FakeProvider())
    try:
        (tmp_path / "thing.fake").write_text("this is not python at all\n")
        report = scan_project([str(tmp_path)])
    finally:
        providers.unregister("fake-lang")

    assert ".fake" not in providers.all_extensions(), "unregister must clean up after itself"
    assert report["metrics"]["functions"] == 1
    assert {m["id"] for m in report["modules"]} == {"thing"}
    assert report["nodes"][0]["name"] == "main"

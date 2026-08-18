# Contributing

## Setup

```bash
git clone https://github.com/700799/code-path
cd code-path
pip install -e ".[dev]"
```

No runtime dependencies — the package is pure standard library, and it should
stay that way. If a change seems to need a dependency, that is worth discussing
in an issue first; the zero-dependency property is much of why this is easy to
drop into a CI job or an agent's toolbelt.

## Checks

```bash
pytest -q
ruff check src tests
```

Both run in CI across Python 3.9–3.13. `tomllib` is only in the standard
library from 3.11, so anything touching config parsing needs to work on the
fallback reader too — there is a parity test that holds the two to the same
result.

## Testing convention

Tests are pinned to `tests/fixtures/sample_app`, a small application written to
contain exactly one of each thing codepath claims to find: a route, an
abandoned cluster, a call cycle, a stub, several risk patterns and a handful of
external providers. Those tests double as the specification.

When you add a detector, add the thing it detects to the fixture and assert on
it there rather than building a new fixture — it keeps the promises in one
readable place.

Two habits worth keeping:

- **Test against real code, not just the fixture.** Several bugs in this
  project were only visible when scanning the CPython standard library:
  column alignment that broke on deeply nested module paths, and dead-code
  false positives from `visit_*` dispatch families. `codepath scan
  /usr/lib/python3.x --profile deep -f text` is a cheap reality check.
- **codepath scans itself in CI.** `codepath dead src --confidence certain
  --fail-on-dead 0` must stay clean. That gate has caught real problems in the
  analyzer, not just in the code — a Protocol-based interface that made the
  provider registry invisible to it, and imports inside `try:` blocks that
  never resolved.

## Reporting a finding as false

If codepath flags something that is genuinely reachable, that is a bug worth an
issue. Include the shape of the call it missed — dynamic dispatch, a registry,
a plugin entry point — because the fix is usually a new exemption rule rather
than a change to the graph.

## Style

`ruff` settings live in `pyproject.toml`. Beyond that: comments should explain
*why*, particularly where a heuristic is deliberately conservative. Much of
this code is making judgement calls about ambiguous evidence, and the reasoning
behind a threshold is worth more than a restatement of what the line does.

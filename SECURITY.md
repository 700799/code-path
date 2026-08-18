# Security

## Reporting a vulnerability

Please report security issues through
[GitHub's private vulnerability reporting](https://github.com/700799/code-path/security/advisories/new)
rather than a public issue.

## The parse-only guarantee

codepath **never imports, executes, or evaluates the code it analyses.** It
reads file text and runs `ast.parse` over it; that is the entire analysis.
There is no import, no `exec`, no `setup.py` invocation, no plugin loading from
the scanned project.

This is the property that makes it reasonable to point the tool at a repository
nobody has read yet — which is the situation it exists for. It is enforced by a
test that scans a module which would raise and write a marker file if it were
ever executed.

The practical consequence: `codepath https://github.com/someone/something` is
safe in a way that `pip install` and `import` are not.

## Handling untrusted input

Analysis is not the only place untrusted data arrives, so the ingestion paths
are hardened too:

- **Archives.** Every member is checked before anything is written. Absolute
  paths, drive letters and `..` traversal are refused, and the archive is
  rejected whole rather than partially extracted. Tar archives containing
  symlinks or hard links are refused, since a link can point outside the
  extraction directory after the check.
- **Git.** The `ext::` transport executes a command by design and is refused
  outright, as well as disabled via `protocol.ext.allow=never`. Submodules are
  not recursed. The URL is passed after `--` so it cannot be interpreted as an
  option. Clones are shallow and time-limited.
- **Remote archives** are size-capped before being written to disk.

## What codepath is not

It is a static analyser, not a security scanner. The risk flags it reports
(`shell=True`, `verify=False`, `eval`, `pickle.loads`, and similar) are a
convenience for reviewers, not an audit. A clean codepath report is not
evidence that code is safe — only that these specific patterns did not appear
in a form the parser could see.

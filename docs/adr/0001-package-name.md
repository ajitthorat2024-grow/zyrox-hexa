# ADR-0001: Name the Python package `zyrox`, not `platform`
Status: accepted
Date: 2026-12-01

Context: the build pack puts all backend logic in `src/platform/`. `platform` is also a module in
Python's standard library. Tested on Python 3.13: with the `src` folder appended to the path (what an
editable install does), `import platform.common` fails with "'platform' is not a package". With
`PYTHONPATH=src` the import works but hides the standard module, so `platform.system()` disappears
for every library that uses it.

Decision: the package is `src/zyrox/`. Layer folder names do not change. Where the reference documents
say `platform.<layer>` or `src/platform/<layer>`, read `zyrox.<layer>` and `src/zyrox/<layer>`.

Options considered:
- Keep `platform`: does not work.
- `zyrox_platform`: works, but longer in every import for no gain.

Consequences: the frozen reference documents are not edited, so they keep the old name. `CLAUDE.md`
and the docs in `docs/` use the new name.

# Remove core render() after its tests migrate

Tony Dec 25 2026: "Intelligently and exhaustively recreate those
tests with the latest hosting architecture. Then let's work
towards removing it."

Decision: core `render()` and its embedded standalone HTML client
go away, in two phases. The engine in
`chart/core/analysis_chart.py` (datasets, indicators, catalog,
live tick, history, overlay payload) stays core and stays the one
source of calculations.

```text
before  engine -> render() HTML client   (canonical UI)
        engine -> App.tsx + modules      (checked port, sha stamp)
after   engine -> App.tsx + modules      (the one UI source)
                    template == Space == hosted, byte-identical
```

1. Migrate. Every assertion on `render()` or the standalone page
   gets a home on the engine, on a real client module, or on a
   template identity check, or is listed as standalone-only for
   Tony to sign off. Old and new tests pass side by side.
   `render()` and every old test stay.
2. Remove. A separate PR on Tony's word, after the obsolete list
   is signed off.

Until phase 2 merges, the current rules hold: core first, checked
port, `PORTED_FROM` gate, zero tests deleted.

## Supersedes

Takes effect when phase 2 merges. The old records are left as
written; this one says what no longer holds.

- `self-contained-html.md`: whole record. Its reason was a panel
  that blocks CDNs. The library is still vendored, not fetched.
- `space-wraps-core.md`: "render ported" and the `PORTED_FROM`
  gate. Calculations in core and the verbatim core copy stand.
- `app-template.md`: "one render source" and the `PORTED_FROM`
  check. The template, manifest hashes, and scrubbing stand.
- `docs/adr/0026-chart-core-in-repo.md`: only the bullet naming
  `render()` the one render source.

## Why the old reasoning no longer holds

`render()` was canonical when the Space was a thin wrapper around
a page you could also open from disk. The Space and the hosted app
now share one client, so the standalone page is a second UI that
every change has to be written into first. Most of its tests match
source text, so they pin spelling in a page nobody opens and say
nothing about the client people use.

## Tradeoffs accepted

- No offline single-file chart from the CLI after phase 2.
- During phase 1 some behavior is tested twice.
- Code that lives only inside the `App.tsx` component can be
  pinned by source text, not run, until it moves to a module.

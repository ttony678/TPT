# ADR-0017: Setup creation goes through a CLI; intent in, file out
Date: 2026-12-13 · Status: accepted · Extends ADR-0011.

## Context
ADR-0011 left two direct-write exceptions: creating a new setup file
(a create/validate CLI was queued) and decorating a completed setup.
Creation was the risky one: an agent writing JSON by hand could omit
a required field, typo a field name into silence, carry runtime
state into a new trade, reuse an archived id, or interleave with a
monitor run, and the first sign of trouble was the monitor flagging
or, worse, trading a file whose terms were not what was intended.
Validation at load (Dec 12) made bad files fail closed, but only
after they existed.

## Decision
`execution/create_setup.py` is the one creation path. The assistant
passes setup intent as JSON (stdin or a file): identity and
user-owned terms only. The CLI refuses runtime fields, unknown
fields, and unsupported instrument classes; validates all-or-nothing
with every bad field named (reusing `validate_setup`, plus
creation-only presence and pairing-identity rules); duplicate-checks
both venue dirs and `completed/`; stamps `created`/`status`; writes
atomically; and places limit/line-limit entries through the existing
`place.py` logic, all under the monitor run lock. One JSON result
reports creation and placement separately, because a placement
refusal leaves a valid watching setup for the monitor to retry.
Decorating a completed setup (review, images) is now the only
direct-write exception.

Presence of `instrument_class`/`chart_feed`/`anchor_check` is
enforced at creation, while load validation checks those fields when
present (and requires a chart feed for any line). Retroactively
requiring them at load would brick a legacy active file mid-trade
for a field the pairing guard already re-verifies at placement.

## Alternatives discarded
- Extending `place.py` with a create mode: conflates "create this
  intent" with "place this existing file", two refusal semantics
  and two result shapes in one CLI. A separate CLI reusing
  placement under the held lock is less code where it matters.
- Validating only, writing by hand after: keeps the race and the
  typo surface the CLI exists to close.
- Rolling back the setup file when creation placement fails: the
  monitor's retry path for a watching limit with no order_id is
  proven; deleting the record would lose the trade the user asked
  for over a transient venue failure.

## Tradeoffs accepted
- Creation images are not ingested: an `images` intent field
  refuses loudly rather than recording a screenshot file the CLI
  did not copy. Attaching a creation screenshot needs an
  image-ingest path that does not exist yet; until then it is a
  stated limitation, not a silent direct write.
- `--dry-run` validates and duplicate-checks but does not simulate
  placement guards or venue state.
- Nothing technically prevents a direct write (agents and monitor
  share a user); enforcement is the skill rule plus validation and
  duplicate checks catching divergence loudly within one run.

## Consequences
- Every agent mutation of shared runtime or venue state now has a
  CLI: create, edit, place, deploy. A new mutation surface needs
  its CLI before agents may use it (ADR-0011).
- Setup intent is strict: a new schema field must be classified in
  the edit CLI's field lists before creation will accept it, so
  schema growth is a deliberate code change, never a typo that
  silently rides along.

## Update 2026-12-13: creation image ingest

The creation-images tradeoff above is closed. The create CLI
accepts repeatable `--image <path>` / `--image-label "<words>"`
flag pairs (role `creation` only) and copies the bytes itself
next to the setup file as `<setup-id>-creation-<short-label>.<ext>`,
validating source, extension, size, and label before any write,
refusing overwrites, and failing all-or-nothing with creation
(images copy first, setup file last, copies removed on failure).
Intent `images` still refuses: the file never records a screenshot
the CLI did not copy. Entry/close/review images remain decoration
on an existing setup; decorating a completed setup is still the
only direct-write exception.

## Update 2026-12-13: edit-CLI image ingest; no exception left

The decoration exception above is closed. Image ingest is
extracted into `lib/image_ingest.py` (`validate_image` /
`validate_images` / `copy_images`: source, extension, size,
label, and role validated before any write; exclusive-create
copy next to the setup file; copies removed on failure), and both
CLIs call it, so creation and edit ingest cannot drift. The edit
CLI accepts repeatable `--image` / `--image-label` /
`--image-role` triples (counts must match exactly; roles
creation|entry|close|review; multiple images per invocation) and
appends the entries to `images`. Attach is allowed in any status
(waiting, in_trade, terminal) because it is documentation, never
trading terms; a `completed/` setup's image lands in `completed/`
beside its file, and decorating a completed setup (review by
`--set`, images by flag) now goes through the edit CLI. Direct-
write exceptions for setup files and images: none.

All-or-nothing with the rest of the invocation, under the run
lock after any `pending_op` repair: image validation failure
means no field edits and no venue action; copies are made before
the venue step and removed, with no entries appended, if the
venue step or the save fails. Images never ride a `pending_op`
`also` record, so repair cannot record entries for removed
copies. Duplicate destinations and already-recorded role+label
pairs refuse loudly; `--set`/`--unset images` refuses, and image
removal is not built (a separate decision). `--dry-run` validates
and previews, copying nothing. Residual accepted: a crash
between copy and save can orphan an image file that references
nothing and harms nothing.

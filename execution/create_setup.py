#!/usr/bin/env python3
"""Create a setup through the one sanctioned creation path.

Tony's agent-boundary principle (ADR-0011, extended by ADR-0017):
agents supply intent, deterministic code enforces invariants. This
CLI closes the last direct-write surface, setup creation. The Trade
Assistant never writes a setup file directly; it runs, from the repo
root:

  python3 execution/create_setup.py - <<'JSON'
  { ...setup intent... }
  JSON

or passes a JSON intent file as the positional argument instead of
`-` (stdin). Intent is the trade's terms only (skill section 1):
identity and user-owned fields. Runtime state is refused, not
ignored: status/created are stamped here, and monitor-owned fields
(order ids, watermarks, pending_op, placement_intent, attempts, ...)
and unknown fields (typo protection) refuse the whole creation with
every bad field named and nothing written.

Validation is all-or-nothing and happens before any write:
lib/setup.py validate_setup (the same pure validator load uses)
plus creation-only rules load deliberately does not retroactively
impose on legacy files: instrument_class/chart_feed/anchor_check
must be present, chart_feed/anchor_check must match whether a line
is present, nested line/exit objects carry no unknown keys, and
unsupported instrument classes (us_equity/us_option, not built)
refuse loudly instead of writing an untradeable setup.

The duplicate-id scan (both venue dirs and completed/, Batch G
semantics), the atomic write into data/setups/<venue>/<id>.json,
and creation placement for limit/line-limit setups all run under
the monitor run lock, so creation can never interleave with a
monitor run, an edit, or another creation. Placement reuses
execution/place.py exactly (same guards, account state, and
write-back); trigger and market entries are not placed here, the
monitor places them. A placement refusal/failure does not roll
back the created setup: it stays watching and the monitor retries,
exactly as the old write-then-place flow behaved, and the result
reports both halves separately.

Creation screenshots (Tony's Dec 3 rule) ride flags, not intent:
repeat --image <source-path> with a matching --image-label
"<Tony's words>" per image (order pairs them; --image-role may be
repeated too and must be "creation" at creation). The CLI copies
the bytes itself next to the setup file as
<setup-id>-creation-<short-label>.<ext> and records the images
entries; an `images` field in intent still refuses loudly, so the
file can never record a screenshot this CLI did not copy. Intent
plus images validate all-or-nothing before any write; images copy
first (exclusive create, never overwrite) and the setup file
writes last, so a failure leaves neither a setup referencing a
missing image nor orphan image files.

--dry-run / --validate-only validates (image sources included)
and duplicate-checks and reports WOULD create/place, writing and
copying nothing. It does not simulate placement guards or venue
state; that is a stated limitation, not a silent gap.

Prints one JSON object: setup_id, path, result (created |
would_create | refused | error), status, entry_type, saved,
errors [{field, error}], reason, placement (the place.py result
object, or a not_applicable / not_requested / would_place stub),
images (the recorded entries), notes. Exit code 0 when created (for a limit/line-limit setup:
placed at creation, or placement not requested) or when a dry-run
validates; 1 when refused before writing, or created but placement
was not placed/refused (the setup exists and the monitor retries);
2 on an error (unreadable input, lock failure, write failure, or
placement error after creation).
"""

import argparse
import copy
import datetime as dt
import json
import os
import re
import shutil
import stat
import sys

BIN_DIR = os.path.dirname(os.path.abspath(__file__))
if BIN_DIR not in sys.path:
    sys.path.insert(0, BIN_DIR)
import monitor  # noqa: E402  (puts lib/ on sys.path)
import atomic  # noqa: E402  (lib/atomic.py)
import edit as edit_ops  # noqa: E402  (field classification)
import place as placement_cli  # noqa: E402  (execution/place.py)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)
import setup as store  # noqa: E402  (lib/setup.py)

# Same bound and reasoning as creation placement / edits: a monitor
# run normally takes seconds; 120s covers a slow run. Past the
# bound creation declines rather than waiting longer in chat.
LOCK_TIMEOUT_SECONDS = 120.0

# Intent fields: setup identity (except `created`, stamped here)
# plus user-owned terms (except `review`, closed setups only, and
# `images`, which arrive via --image flags so the CLI copies the
# bytes itself). Derived from the edit CLI's
# classification so the two CLIs can never drift on what a field is.
INTENT_FIELDS = (
    (edit_ops.IDENTITY_FIELDS - {"created"})
    | (edit_ops.EDITABLE_FIELDS - {"review", "images"}))

# Required in every creation intent. category is asked at creation
# and never defaulted; chart_feed/anchor_check are required keys
# even when their value is null / "not_applicable" (skill section 1
# templates), so omitting them is a stated choice, never an accident.
REQUIRED_FIELDS = (
    "id", "symbol", "venue", "instrument_class", "chart_symbol",
    "chart_feed", "anchor_check", "timeframe", "direction",
    "category", "size")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_LINE_KEYS = {"kind", "scale", "anchor1", "anchor2",
              "log_slope_per_bar"}
_ANCHOR_KEYS = {"price", "time_utc", "time_pt"}
_EXIT_KEYS = {"price", "line", "timeframe"}

# Creation image ingest (Dec 3 rule). Screenshots only: a chart
# capture is png/jpg in practice; webp/gif accepted, anything else
# refuses rather than filing an unrenderable attachment. The size
# cap is generous for a screenshot and stops a stray video or
# archive being copied into the trade record.
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
IMAGE_MAX_BYTES = 20 * 1024 * 1024
IMAGE_LABEL_MAX_CHARS = 200
IMAGE_SLUG_MAX_CHARS = 40


def _anchor_status(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("status")
    return None


def _validate_line_shape(cfg, field, err):
    """Creation-strict line shape: required keys, no unknown keys.
    Value validation (anchor prices/times, slope finite, scale log)
    is validate_setup's job; this only refuses what it tolerates
    for legacy files: missing kind/scale and typo'd extra keys."""
    if not isinstance(cfg, dict):
        return  # validate_setup names it
    for key in sorted(set(cfg) - _LINE_KEYS):
        err("%s.%s" % (field, key), "unknown field; refusing to "
            "write it (typo protection)")
    for key in ("kind", "scale", "anchor1", "anchor2",
                "log_slope_per_bar"):
        if key not in cfg:
            err("%s.%s" % (field, key), "is required at creation")
    if cfg.get("scale") is not None and cfg["scale"] != "log":
        err(field + ".scale", "is always log, got %r" % (cfg["scale"],))
    for anchor in ("anchor1", "anchor2"):
        a = cfg.get(anchor)
        if not isinstance(a, dict):
            continue
        for key in sorted(set(a) - _ANCHOR_KEYS):
            err("%s.%s.%s" % (field, anchor, key),
                "unknown field; refusing to write it (typo protection)")
        for key in ("price", "time_utc"):
            if key not in a:
                err("%s.%s.%s" % (field, anchor, key),
                    "is required at creation")
        if a.get("time_pt") is not None:
            try:
                dt.datetime.strptime(str(a["time_pt"]), "%Y-%m-%d %H:%M")
            except (ValueError, TypeError):
                err("%s.%s.time_pt" % (field, anchor),
                    "must be 'YYYY-MM-DD HH:MM', got %r"
                    % (a["time_pt"],))


def _validate_intent(intent, now):
    """Validate creation intent and stamp runtime fields. Returns
    (setup, errors): setup is the complete file dict when errors
    is empty, else None and errors names every bad field."""
    errors = []

    def err(field, message):
        item = {"field": field, "error": message}
        if item not in errors:
            errors.append(item)

    if not isinstance(intent, dict):
        return None, [{"field": "setup",
                       "error": "intent must be a JSON object, got %r"
                                % (intent,)}]

    for key in sorted(intent):
        if key == "created" or key in edit_ops.MONITOR_OWNED_FIELDS:
            err(key, "is runtime state stamped/written by the "
                "system, never creation intent; remove it")
        elif key == "images":
            err(key, "images arrive via --image/--image-label "
                "flags so the CLI copies the bytes itself; "
                "refusing to record a screenshot file from "
                "intent alone")
        elif key == "review":
            err(key, "belongs on a closed setup only, never at "
                "creation")
        elif key not in INTENT_FIELDS:
            err(key, "is not a setup field the create CLI knows; "
                "refusing to write it (typo protection)")
    for field in REQUIRED_FIELDS:
        if field not in intent:
            err(field, "is required at creation"
                + (" (asked, never defaulted)"
                   if field == "category" else ""))

    sid = intent.get("id")
    if isinstance(sid, str) and sid and (
            not _ID_RE.match(sid) or ".." in sid or len(sid) > 200):
        err("id", "must be a filename-safe id "
            "([A-Za-z0-9][A-Za-z0-9._-]*, no '..'), got %r" % (sid,))
    symbol = intent.get("symbol")
    if isinstance(symbol, str) and symbol and (
            any(c.isspace() for c in symbol) or "/" in symbol
            or "\\" in symbol):
        err("symbol", "must be a bare exec symbol with no "
            "whitespace or path separators, got %r" % (symbol,))
    instrument_class = intent.get("instrument_class")
    if instrument_class in store.INSTRUMENT_CLASSES and \
            instrument_class not in store.SUPPORTED_INSTRUMENT_CLASSES:
        err("instrument_class",
            "%r is not built (no checker or order flow); refusing "
            "to create an untradeable setup" % (instrument_class,))
    if intent.get("venue") == "ibkr":
        for field in ("leverage", "margin_mode"):
            if intent.get(field) is not None:
                err(field, "is Bitunix only; setup venue is 'ibkr'")

    # Nested shapes, strict at creation.
    for field in ("line", "line_limit"):
        if intent.get(field) is not None:
            _validate_line_shape(intent[field], field, err)
    exit_cfg = intent.get("exit")
    if exit_cfg is not None and isinstance(exit_cfg, dict):
        for key in sorted(set(exit_cfg) - _EXIT_KEYS):
            err("exit." + key, "unknown field; refusing to write "
                "it (typo protection)")
        if "timeframe" not in exit_cfg:
            err("exit.timeframe", "is required at creation when an "
                "exit is declared (no silent default to the trigger "
                "timeframe)")
        if exit_cfg.get("line") is not None:
            _validate_line_shape(exit_cfg["line"], "exit.line", err)
    if intent.get("line_timeframe") is not None and \
            intent.get("line") is None and \
            intent.get("line_limit") is None:
        err("line_timeframe", "belongs to a line/line-limit entry; "
            "this setup has no entry line")

    # Pairing identity must match whether a line is present
    # (skill section 1 templates): a line arms only with a feed and
    # a verified anchor record; a market/limit entry declares
    # chart_feed null and anchor_check not_applicable explicitly.
    has_line = (
        intent.get("line") is not None
        or intent.get("line_limit") is not None
        or (isinstance(exit_cfg, dict)
            and exit_cfg.get("line") is not None))
    entry_fields = store.present_entry_types(intent)
    entry_type = entry_fields[0] if len(entry_fields) == 1 else (
        "market" if not entry_fields else None)
    if not has_line and entry_type in ("market", "limit_price") \
            and intent.get("chart_feed") is not None:
        err("chart_feed", "is null for a %s entry with no line "
            "(skill section 1); got %r"
            % ("market" if entry_type == "market" else "limit",
               intent.get("chart_feed")))
    if "anchor_check" in intent:
        status = _anchor_status(intent["anchor_check"])
        if has_line and status not in ("ok", "verified"):
            err("anchor_check", "must record ok/verified when a "
                "line is present (both anchors verified against "
                "the chart feed); got status %r" % (status,))
        if not has_line and status != "not_applicable":
            err("anchor_check", "must be not_applicable when no "
                "line is present; got status %r" % (status,))

    # Wrong-side levels against a fixed entry reference refuse at
    # creation, like the edit CLI refuses them on edit. A line
    # entry has no fixed reference; the placement guard and
    # past-target rule cover it at trigger time.
    direction = intent.get("direction")
    reference = intent.get("limit_price")
    if reference is None:
        reference = intent.get("trigger_price")
    if isinstance(direction, str) \
            and direction.lower() in store.DIRECTIONS \
            and store._is_number(reference):
        long = direction.lower() == "long"
        target = intent.get("target")
        if store._is_number(target) and (
                target <= reference if long else target >= reference):
            err("target", "is on the wrong side of the entry "
                "reference %r for a %s setup" % (reference, direction))
        stop = intent.get("stop")
        if store._is_number(stop) and (
                stop >= reference if long else stop <= reference):
            err("stop", "is on the wrong side of the entry "
                "reference %r for a %s setup" % (reference, direction))
        if isinstance(exit_cfg, dict) \
                and store._is_number(exit_cfg.get("price")) and (
                    exit_cfg["price"] >= reference if long
                    else exit_cfg["price"] <= reference):
            err("exit.price", "is on the wrong side of the entry "
                "reference %r for a %s setup" % (reference, direction))

    setup = copy.deepcopy(intent)
    # Canonicalize the case-insensitive enums validate_setup
    # accepts, so the file the monitor trades is exact.
    for field in ("direction", "timeframe", "line_timeframe"):
        if isinstance(setup.get(field), str):
            setup[field] = setup[field].lower()
    if isinstance(setup.get("exit"), dict) and isinstance(
            setup["exit"].get("timeframe"), str):
        setup["exit"]["timeframe"] = setup["exit"]["timeframe"].lower()
    setup["status"] = "watching"
    setup["created"] = now.astimezone(store.PT).isoformat(
        timespec="seconds")
    setup["entry_attempts"] = 0
    setup["last_entry_attempt"] = None
    setup["last_entry_error"] = None
    setup["watermarks"] = {}
    for item in store.validate_setup(setup):
        # A missing required field is already named above with the
        # creation-specific reason; do not name it twice.
        if item["field"] in REQUIRED_FIELDS \
                and item["field"] not in intent:
            continue
        err(item["field"], item["error"])
    if errors:
        return None, errors
    return setup, []


def _image_slug(label):
    """Deterministic short-label slug for the destination filename:
    lowercase ASCII alphanumerics joined by single hyphens, capped.
    Tony's exact words stay in the entry's label; only the filename
    is slugified. Empty when the label has no usable characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return slug[:IMAGE_SLUG_MAX_CHARS].strip("-")


def _validate_images(images, sid, now):
    """Validate creation image requests before any write. Each is
    {"source", "role", "label"}; role defaults to "creation" and
    only "creation" is accepted here (entry/close/review images
    are decoration on an existing setup, never creation intent).
    Returns (planned, errors): planned entries carry the schema
    record plus source/destination filename, errors name every
    bad image. Destination existence is checked under the lock in
    create_setup; everything about the source is checked here."""
    planned, errors, seen = [], [], set()
    added_at = now.astimezone(store.PT).isoformat(timespec="seconds")
    for i, image in enumerate(images or []):
        field = "images[%d]" % i
        if not isinstance(image, dict):
            errors.append({"field": field, "error":
                           "image request must be an object with "
                           "source/role/label, got %r" % (image,)})
            continue
        source = image.get("source")
        role = image.get("role") or "creation"
        label = image.get("label")
        ok = True
        if role != "creation":
            errors.append({"field": field + ".role", "error":
                           "only role 'creation' is ingested at "
                           "creation, got %r; entry/close/review "
                           "images decorate an existing setup"
                           % (role,)})
            ok = False
        if not isinstance(label, str) or not label.strip():
            errors.append({"field": field + ".label", "error":
                           "label is required (Tony's words for "
                           "what the image shows, never invented)"})
            ok = False
        elif len(label) > IMAGE_LABEL_MAX_CHARS:
            errors.append({"field": field + ".label", "error":
                           "label is %d chars, cap is %d"
                           % (len(label), IMAGE_LABEL_MAX_CHARS)})
            ok = False
        slug = _image_slug(label) if isinstance(label, str) else ""
        if isinstance(label, str) and label.strip() and not slug:
            errors.append({"field": field + ".label", "error":
                           "label %r has no filename-usable "
                           "characters" % (label,)})
            ok = False
        ext = ""
        if not isinstance(source, str) or not source:
            errors.append({"field": field + ".source", "error":
                           "source path is required"})
            ok = False
        else:
            ext = os.path.splitext(source)[1].lower()
            if ext not in IMAGE_EXTENSIONS:
                errors.append({"field": field + ".source", "error":
                               "extension %r is not an image type "
                               "the journal renders (%s)"
                               % (ext or "(none)",
                                  ", ".join(sorted(
                                      IMAGE_EXTENSIONS)))})
                ok = False
            try:
                st = os.stat(source)
            except OSError as e:
                errors.append({"field": field + ".source", "error":
                               "source %s is not readable: %s"
                               % (source, e)})
                ok = False
            else:
                if not stat.S_ISREG(st.st_mode):
                    errors.append({"field": field + ".source",
                                   "error": "source %s is not a "
                                            "regular file" % source})
                    ok = False
                elif st.st_size == 0:
                    errors.append({"field": field + ".source",
                                   "error": "source %s is empty"
                                            % source})
                    ok = False
                elif st.st_size > IMAGE_MAX_BYTES:
                    errors.append({"field": field + ".source",
                                   "error": "source %s is %d bytes, "
                                            "cap is %d"
                                            % (source, st.st_size,
                                               IMAGE_MAX_BYTES)})
                    ok = False
        if not ok or not isinstance(sid, str) or not sid:
            continue
        name = "%s-%s-%s%s" % (sid, role, slug, ext)
        if len(name.encode("utf-8")) > 240:
            errors.append({"field": field, "error":
                           "destination filename %r is too long"
                           % name})
            continue
        if name in seen:
            errors.append({"field": field, "error":
                           "two images map to the same destination "
                           "filename %s; give them distinct labels"
                           % name})
            continue
        seen.add(name)
        planned.append({
            "source": source,
            "entry": {"file": name, "role": role,
                      "label": label.strip(),
                      "added_at": added_at}})
    return planned, errors


def _copy_image_exclusive(source, dest):
    """Copy source to dest, refusing to overwrite: O_EXCL create,
    so an existing destination (or a racer outside the lock) fails
    loudly instead of clobbering a trade record image. A failed
    copy removes its partial destination."""
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "wb") as out_f, open(source, "rb") as in_f:
            shutil.copyfileobj(in_f, out_f)
            out_f.flush()
            os.fsync(out_f.fileno())
    except BaseException:
        try:
            os.unlink(dest)
        except OSError:
            pass
        raise



def _duplicate_path(setups_root, sid):
    """The existing file carrying `sid` in either venue dir or its
    completed/ (Batch G semantics: identity is the recorded id,
    falling back to the filename stem for an unreadable file), or
    None. Examples/ is never scanned: it is documentation, and its
    ids are not live identity."""
    for venue in store.VENUES:
        for sub in ("", "completed"):
            directory = os.path.join(setups_root, venue, sub)
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            for name in names:
                if not name.endswith(".json"):
                    continue
                path = os.path.join(directory, name)
                try:
                    other = store.load_setup(
                        path, validate=False).get("id")
                except (OSError, ValueError, store.SetupError):
                    other = None
                if (other or name[:-5]) == sid:
                    return path
    return None


def create_setup(intent, now=None, dry_run=False, place=True,
                 checker_mock=None, venue_mock=None, brokers=None,
                 repo_root=None, lock_dir=None, lock_timeout=None,
                 ignore_ibkr_file=None, bitunix_defaults_file=None,
                 images=None):
    """Create one setup from intent, optionally ingesting creation
    images ([{"source", "role", "label"}]; the CLI copies bytes).
    Returns (exit_code, result). `brokers` (testing only) seeds
    placement's fake Brokers, like place_setup. The run lock covers
    duplicate scan, image copy, write, and placement; released on
    every path."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=store.PT)
    repo_root = os.path.abspath(
        repo_root or os.path.dirname(BIN_DIR))
    setups_root = os.path.join(repo_root, "data", "setups")
    state_dir = os.path.join(repo_root, "data", "state")
    lock_dir = lock_dir or state_dir
    out = {"setup_id": None, "path": None, "dry_run": dry_run,
           "result": None, "status": None, "entry_type": None,
           "saved": False, "errors": [], "reason": None,
           "placement": None, "images": [], "notes": []}

    def finish(code, result, reason=None):
        out["result"] = result
        if reason is not None:
            out["reason"] = reason
        return code, out

    setup, errors = _validate_intent(intent, now)
    if isinstance(intent, dict) and isinstance(intent.get("id"), str):
        out["setup_id"] = intent["id"]
    # Images validate with intent, all-or-nothing, every bad field
    # named in one refusal. The sid for destination names comes
    # from intent even when other intent fields are invalid.
    planned_images, image_errors = _validate_images(
        images, out["setup_id"], now)
    errors = errors + image_errors
    if errors:
        out["errors"] = errors
        return finish(
            1, "refused",
            "invalid creation intent/images; nothing written: "
            + "; ".join("%s: %s" % (e["field"], e["error"])
                        for e in errors))
    if planned_images:
        setup["images"] = [p["entry"] for p in planned_images]
        out["images"] = setup["images"]
        # The stamped file, images included, must pass the same
        # pure validator load uses before anything writes.
        residual = store.validate_setup(setup)
        if residual:
            out["errors"] = residual
            return finish(1, "refused",
                          "stamped setup invalid; nothing written: "
                          + "; ".join(
                              "%s: %s" % (e["field"], e["error"])
                              for e in residual))
    sid = setup["id"]
    venue = setup["venue"]
    out["setup_id"] = sid
    out["status"] = setup["status"]
    out["entry_type"] = store.entry_type(setup)
    path = os.path.join(setups_root, venue, sid + ".json")
    out["path"] = path
    placeable = out["entry_type"] in ("limit", "line_limit")

    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None \
        else lock_timeout
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(
            lock_dir, timeout=timeout,
            filename=(runlock.DRY_LOCK_FILENAME if dry_run
                      else runlock.LOCK_FILENAME))
    except (runlock.LockError, OSError) as e:
        return finish(2, "error",
                      "cannot acquire monitor lock in %s: %s; "
                      "not creating without the monitor lock"
                      % (lock_dir, e))
    if lock_fd is None:
        return finish(1, "refused",
                      "monitor lock still held after waiting %gs; "
                      "nothing written, retry when the run finishes"
                      % timeout)
    try:
        duplicate = _duplicate_path(setups_root, sid)
        if duplicate is not None:
            out["errors"] = [{
                "field": "id",
                "error": "duplicate setup id %s already in %s; "
                         "neither places until resolved "
                         "(NEEDS AGENT)" % (sid, duplicate)}]
            return finish(1, "refused", out["errors"][0]["error"])
        for planned in planned_images:
            name = planned["entry"]["file"]
            for directory in (os.path.dirname(path),
                              os.path.join(os.path.dirname(path),
                                           "completed")):
                dest = os.path.join(directory, name)
                if os.path.exists(dest):
                    out["errors"] = [{
                        "field": "images",
                        "error": "image destination %s already "
                                 "exists; refusing to overwrite "
                                 "it" % dest}]
                    return finish(1, "refused",
                                  out["errors"][0]["error"])
        if dry_run:
            if placeable and place:
                out["placement"] = {
                    "result": "would_place",
                    "reason": "dry-run: creation placement would "
                              "run through place.py; guards and "
                              "venue state are not simulated"}
            elif placeable:
                out["placement"] = {
                    "result": "not_requested",
                    "reason": "--no-place: the monitor places a "
                              "watching limit with no order_id on "
                              "its next run"}
            else:
                out["placement"] = {
                    "result": "not_applicable",
                    "reason": "%s entries place in the monitor, "
                              "not at creation" % out["entry_type"]}
            out["notes"].append(
                "WOULD create %s (status watching, created %s); "
                "nothing written" % (path, setup["created"]))
            for planned in planned_images:
                out["notes"].append(
                    "WOULD copy image %s -> %s"
                    % (planned["source"], os.path.join(
                        os.path.dirname(path),
                        planned["entry"]["file"])))
            return finish(0, "would_create")
        copied = []
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path):
                out["errors"] = [{
                    "field": "id",
                    "error": "setup file %s already exists; "
                             "refusing to overwrite it" % path}]
                return finish(1, "refused", out["errors"][0]["error"])
            # Images first, setup file last: the setup never
            # references a missing image, and any failure removes
            # the copies so no orphan image files remain. A crash
            # between copy and setup write can still orphan an
            # image; it references nothing and harms nothing.
            for planned in planned_images:
                dest = os.path.join(os.path.dirname(path),
                                    planned["entry"]["file"])
                _copy_image_exclusive(planned["source"], dest)
                copied.append(dest)
            atomic.atomic_write_json(path, setup)
        except OSError as e:
            for dest in copied:
                try:
                    os.unlink(dest)
                except OSError:
                    pass
            return finish(2, "error",
                          "setup file not written: %s" % str(e)[:300])
        out["saved"] = True
        if not placeable:
            out["placement"] = {
                "result": "not_applicable",
                "reason": "%s entries place in the monitor, not "
                          "at creation" % out["entry_type"]}
            return finish(0, "created")
        if not place:
            out["placement"] = {
                "result": "not_requested",
                "reason": "--no-place: the monitor places a "
                          "watching limit with no order_id on its "
                          "next run"}
            return finish(0, "created")
        try:
            code, placement = placement_cli.place_setup(
                path, now=now, dry_run=False,
                checker_mock=checker_mock, venue_mock=venue_mock,
                ignore_ibkr_file=ignore_ibkr_file or os.path.join(
                    state_dir, "ignore-ibkr"),
                bitunix_defaults_file=bitunix_defaults_file
                or os.path.join(state_dir, "bitunix-defaults.json"),
                brokers=brokers, lock_dir=lock_dir,
                lock_timeout=lock_timeout, lock_held=True)
        except Exception as e:  # setup exists; say so loudly
            out["placement"] = {
                "result": "error",
                "reason": "%s: %s" % (type(e).__name__, str(e)[:300])}
            return finish(
                2, "created",
                "setup created at %s but creation placement "
                "errored; the monitor retries a watching limit "
                "with no order_id (NEEDS AGENT)" % path)
        out["placement"] = placement
        out["status"] = placement.get("status") or out["status"]
        if code != 0:
            out["notes"].append(
                "setup created; placement %s (%s); the monitor "
                "retries a watching limit with no order_id"
                % (placement.get("result"), placement.get("reason")))
        return finish(code, "created")
    finally:
        runlock.release(lock_fd)


def _parse_intent(text):
    """Parse intent JSON strictly: duplicate keys and NaN/Infinity
    literals are refused, never silently last-wins/defaulted."""
    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate key %r in intent" % key)
            obj[key] = value
        return obj

    def reject_constant(name):
        raise ValueError("invalid JSON constant %s in intent" % name)

    return json.loads(text, object_pairs_hook=no_duplicates,
                      parse_constant=reject_constant)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Create a setup from JSON intent (lock, "
                    "validate, write, place limit entries).")
    ap.add_argument("input", nargs="?", default="-",
                    help="intent JSON file, or - for stdin (default)")
    ap.add_argument("--dry-run", "--validate-only", action="store_true",
                    dest="dry_run",
                    help="validate and duplicate-check; write and "
                         "place nothing")
    ap.add_argument("--image", action="append", default=[],
                    metavar="PATH",
                    help="creation screenshot to copy next to the "
                         "setup file; repeat per image, paired in "
                         "order with --image-label")
    ap.add_argument("--image-label", action="append", default=[],
                    metavar="LABEL",
                    help="Tony's words for the matching --image; "
                         "one per --image, same order, never "
                         "invented")
    ap.add_argument("--image-role", action="append", default=[],
                    metavar="ROLE",
                    help="role for the matching --image; only "
                         "'creation' at creation (default when "
                         "omitted for all images)")
    ap.add_argument("--no-place", action="store_true",
                    help="create only; the monitor places a limit "
                         "entry on its next run")
    ap.add_argument("--now", default=None,
                    help="run as if the time were this ISO timestamp "
                         "(testing)")
    ap.add_argument("--mock-checker", default=None,
                    help="JSON file mapping setup id -> canned "
                         "checker output (testing only)")
    ap.add_argument("--mock-venue", default=None,
                    help="JSON file mapping 'METHOD path' -> canned "
                         "venue response (testing only)")
    ap.add_argument("--ignore-ibkr-file", default=None,
                    help="path of the IBKR skip flag file (testing "
                         "only)")
    ap.add_argument("--bitunix-defaults-file", default=None,
                    help="path of the Bitunix leverage defaults file "
                         "(testing only)")
    ap.add_argument("--lock-dir", default=None,
                    help="directory holding the monitor run lock "
                         "(testing only; default data/state)")
    ap.add_argument("--repo-root", default=None,
                    help="repo root holding data/setups (testing "
                         "only)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="seconds to wait for the monitor run lock "
                         "(testing only; default %g)"
                         % LOCK_TIMEOUT_SECONDS)
    args = ap.parse_args(argv)
    try:
        if args.input == "-":
            text = sys.stdin.read()
        else:
            with open(args.input, "r", encoding="utf-8") as f:
                text = f.read()
        intent = _parse_intent(text)
        now = store.parse_iso(args.now) if args.now else None
        checker_mock = (monitor.load_mock(args.mock_checker)
                        if args.mock_checker else None)
        venue_mock = (monitor.load_mock(args.mock_venue)
                      if args.mock_venue else None)
    except (OSError, ValueError) as e:
        print(json.dumps({
            "setup_id": None, "path": None, "dry_run": args.dry_run,
            "result": "error", "status": None, "entry_type": None,
            "saved": False,
            "errors": [{"field": "input", "error": str(e)[:300]}],
            "reason": "creation intent unreadable: %s" % str(e)[:300],
            "placement": None, "images": [], "notes": []},
            indent=2))
        return 2
    # Flag pairing is part of the contract: labels pair with
    # images in order, roles either omitted for all or paired.
    # A mismatch refuses loudly; guessing which label belongs to
    # which screenshot would mislabel Tony's record.
    if len(args.image_label) != len(args.image) or (
            args.image_role
            and len(args.image_role) != len(args.image)):
        print(json.dumps({
            "setup_id": None, "path": None, "dry_run": args.dry_run,
            "result": "refused", "status": None, "entry_type": None,
            "saved": False,
            "errors": [{"field": "images", "error":
                        "--image (%d), --image-label (%d), and "
                        "--image-role (%d) must pair up: one label "
                        "per image, roles omitted or one per image"
                        % (len(args.image), len(args.image_label),
                           len(args.image_role))}],
            "reason": "image flags do not pair up; nothing written",
            "placement": None, "images": [], "notes": []}, indent=2))
        return 1
    images = [{"source": source,
               "role": (args.image_role[i] if args.image_role
                        else "creation"),
               "label": args.image_label[i]}
              for i, source in enumerate(args.image)]
    code, out = create_setup(
        intent, now=now, dry_run=args.dry_run,
        place=not args.no_place, checker_mock=checker_mock,
        venue_mock=venue_mock, repo_root=args.repo_root,
        lock_dir=args.lock_dir, lock_timeout=args.lock_timeout,
        ignore_ibkr_file=args.ignore_ibkr_file,
        bitunix_defaults_file=args.bitunix_defaults_file,
        images=images)
    print(json.dumps(out, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())

"""Shared chart-image ingest for the create and edit CLIs.

One implementation, two doors (ADR-0017): creation attaches role
`creation` screenshots, the edit CLI attaches any role to an
existing setup. Both validate identically and copy identically, so
the rules can never drift between them:

  validate_image(source, label, role, setup_id, ...) -> plan
  validate_images(images, setup_id, now, ...) -> (plans, errors)
  copy_images(plans, dest_dir) -> entries

A plan is {"source": <path>, "entry": {file, role, label,
added_at}}: the entry is the exact record appended to the setup's
`images` list, `file` is filename only, sitting next to the setup
file. Validation checks everything about the source (regular file,
extension the journal renders, non-empty, size cap), the label
(Tony's words, required, filename-usable), and the role, before any
write. Dedup is by destination name, recorded entry (file or
role+label), and content hash (sha256 of the source bytes, computed
at attach time and never stored): identical bytes under a new label
refuse, in one batch and against recorded images. Copying is
exclusive-create (never overwrites a trade-record image) and
all-or-nothing: a failed copy removes the copies this call already
made. A crash between copy and the caller's setup-file
save can still orphan an image file; it references nothing and
harms nothing (stated residual, ADR-0017).
"""

import hashlib
import os
import re
import shutil
import stat

import setup as store  # lib/setup.py (PT, for added_at)

ROLES = ("creation", "entry", "close", "review")

# Screenshots only: a chart capture is png/jpg in practice;
# webp/gif accepted, anything else refuses rather than filing an
# unrenderable attachment. The size cap is generous for a
# screenshot and stops a stray video or archive being copied into
# the trade record.
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
IMAGE_MAX_BYTES = 20 * 1024 * 1024
IMAGE_LABEL_MAX_CHARS = 200
IMAGE_SLUG_MAX_CHARS = 40


class ImageRefused(Exception):
    """One image request is invalid. `errors` is a list of
    (suffix, message): suffix is ".role"/".label"/".source" for a
    field of the request, "" for the request as a whole. Callers
    prefix the request's field path (images[<i>])."""

    def __init__(self, errors):
        super().__init__("; ".join(m for _s, m in errors))
        self.errors = errors


def image_slug(label):
    """Deterministic short-label slug for the destination filename:
    lowercase ASCII alphanumerics joined by single hyphens, capped.
    Tony's exact words stay in the entry's label; only the filename
    is slugified. Empty when the label has no usable characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return slug[:IMAGE_SLUG_MAX_CHARS].strip("-")


def _sha256_file(path):
    """sha256 hex digest of a file, streamed in bounded chunks.
    Callers only hash files already size-capped (source) or checked
    against the cap (recorded), so this never reads unbounded."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_image(source, label, role, setup_id, now,
                   allowed_roles=ROLES):
    """Validate one image request; return its plan. Raises
    ImageRefused naming every bad part. Destination existence is
    the caller's check (it knows the directories); everything
    about the source, label, and role is checked here."""
    errors = []
    if role not in allowed_roles:
        if tuple(allowed_roles) == ("creation",):
            errors.append((".role",
                           "only role 'creation' is ingested at "
                           "creation, got %r; entry/close/review "
                           "images attach to an existing setup "
                           "through the edit CLI"
                           % (role,)))
        else:
            errors.append((".role",
                           "role must be %s, got %r"
                           % ("|".join(allowed_roles), role)))
    if not isinstance(label, str) or not label.strip():
        errors.append((".label",
                       "label is required (Tony's words for "
                       "what the image shows, never invented)"))
    elif len(label) > IMAGE_LABEL_MAX_CHARS:
        errors.append((".label",
                       "label is %d chars, cap is %d"
                       % (len(label), IMAGE_LABEL_MAX_CHARS)))
    slug = image_slug(label) if isinstance(label, str) else ""
    if isinstance(label, str) and label.strip() and not slug:
        errors.append((".label",
                       "label %r has no filename-usable "
                       "characters" % (label,)))
    ext = ""
    if not isinstance(source, str) or not source:
        errors.append((".source", "source path is required"))
    else:
        ext = os.path.splitext(source)[1].lower()
        if ext not in IMAGE_EXTENSIONS:
            errors.append((".source",
                           "extension %r is not an image type "
                           "the journal renders (%s)"
                           % (ext or "(none)",
                              ", ".join(sorted(IMAGE_EXTENSIONS)))))
        try:
            st = os.stat(source)
        except OSError as e:
            errors.append((".source",
                           "source %s is not readable: %s"
                           % (source, e)))
        else:
            if not stat.S_ISREG(st.st_mode):
                errors.append((".source",
                               "source %s is not a "
                               "regular file" % source))
            elif st.st_size == 0:
                errors.append((".source",
                               "source %s is empty" % source))
            elif st.st_size > IMAGE_MAX_BYTES:
                errors.append((".source",
                               "source %s is %d bytes, "
                               "cap is %d"
                               % (source, st.st_size,
                                  IMAGE_MAX_BYTES)))
    if errors or not isinstance(setup_id, str) or not setup_id:
        raise ImageRefused(errors)
    name = "%s-%s-%s%s" % (setup_id, role, slug, ext)
    if len(name.encode("utf-8")) > 240:
        raise ImageRefused([("", "destination filename %r is too "
                                 "long" % name)])
    # Hash only after every cheaper check passed, so validation
    # order and error naming are unchanged; the digest lives on
    # the plan for dedup and is never stored in the setup file.
    try:
        digest = _sha256_file(source)
    except OSError as e:
        raise ImageRefused([(".source",
                             "source %s is not readable: %s"
                             % (source, e))])
    return {"source": source, "sha256": digest,
            "entry": {"file": name, "role": role,
                      "label": label.strip(),
                      "added_at": now.astimezone(store.PT).isoformat(
                          timespec="seconds")}}


def _same_record(entry, other):
    """True when `other` (an existing images entry) already records
    the same screenshot as plan `entry`: same destination file, or
    same role with the same label (a re-attach under a different
    extension is still a double-record)."""
    if not isinstance(other, dict):
        return False
    if other.get("file") == entry["file"]:
        return True
    label = other.get("label")
    return (other.get("role") == entry["role"]
            and isinstance(label, str)
            and image_slug(label)
            and image_slug(label) == image_slug(entry["label"]))


def _existing_content_match(plan, existing, existing_dir, cache):
    """The recorded entry whose file beside the setup has bytes
    identical to `plan`, else None. A recorded file that is
    missing, unreadable, not a regular file, or over the size cap
    (so it cannot equal a capped source) is skipped, never a
    crash: name/record dedup still applies to it, content dedup
    cannot (stated limitation). Digests cache per path for the
    batch; nothing is stored in the setup file."""
    if not existing or not existing_dir:
        return None
    for other in existing:
        if not isinstance(other, dict):
            continue
        fname = other.get("file")
        if not isinstance(fname, str) or not fname:
            continue
        path = os.path.join(existing_dir, os.path.basename(fname))
        if path not in cache:
            try:
                st = os.stat(path)
                cache[path] = (_sha256_file(path)
                               if stat.S_ISREG(st.st_mode)
                               and st.st_size <= IMAGE_MAX_BYTES
                               else None)
            except OSError:
                cache[path] = None
        if cache[path] is not None and cache[path] == plan["sha256"]:
            return other
    return None


def validate_images(images, setup_id, now, allowed_roles=ROLES,
                    default_role=None, existing=None,
                    existing_dir=None):
    """Validate a batch of image requests ([{"source", "role",
    "label"}]) before any write. Returns (planned, errors):
    planned is the plans that validated, errors names every bad
    image as {"field": "images[<i>]...", "error": ...}. Two images
    mapping to one destination filename refuse. When `existing`
    (the setup's recorded entries) is given, a plan that duplicates
    a recorded image, or an earlier plan in the same batch by
    role+label, also refuses: never double-record. Identical
    content (sha256) refuses too, within the batch at both doors
    and, when `existing_dir` names where recorded files sit beside
    the setup (edit door), against recorded images. Creation
    passes existing=None (no record yet) and
    default_role="creation"."""
    planned, errors, seen = [], [], set()
    seen_hashes, existing_hashes = {}, {}
    for i, image in enumerate(images or []):
        field = "images[%d]" % i
        if not isinstance(image, dict):
            errors.append({"field": field, "error":
                           "image request must be an object with "
                           "source/role/label, got %r" % (image,)})
            continue
        try:
            plan = validate_image(
                image.get("source"), image.get("label"),
                image.get("role") or default_role, setup_id, now,
                allowed_roles=allowed_roles)
        except ImageRefused as e:
            errors.extend({"field": field + suffix, "error": message}
                          for suffix, message in e.errors)
            continue
        name = plan["entry"]["file"]
        if name in seen:
            errors.append({"field": field, "error":
                           "two images map to the same destination "
                           "filename %s; give them distinct labels"
                           % name})
            continue
        if existing is not None and any(
                _same_record(plan["entry"], other)
                for other in list(existing)
                + [p["entry"] for p in planned]):
            errors.append({"field": field, "error":
                           "image %s (role %s, label %r) is already "
                           "recorded on this setup; refusing to "
                           "double-record it"
                           % (name, plan["entry"]["role"],
                              plan["entry"]["label"])})
            continue
        earlier = seen_hashes.get(plan["sha256"])
        if earlier is not None:
            errors.append({"field": field, "error":
                           "image %s has identical content to %s "
                           "(role %s, label %r) in this batch; "
                           "refusing to double-record it"
                           % (name, earlier["file"],
                              earlier["role"], earlier["label"])})
            continue
        recorded = _existing_content_match(
            plan, existing, existing_dir, existing_hashes)
        if recorded is not None:
            errors.append({"field": field, "error":
                           "image %s has identical content to "
                           "recorded image %s (role %s, label %r); "
                           "refusing to double-record it"
                           % (name, recorded.get("file"),
                              recorded.get("role"),
                              recorded.get("label"))})
            continue
        seen.add(name)
        seen_hashes[plan["sha256"]] = plan["entry"]
        planned.append(plan)
    return planned, errors


def destination_error(plans, directories):
    """The refusal error dict when any plan's destination already
    exists in any of `directories` (the setup's dir plus its
    archive counterpart, so archiving can never collide), else
    None. Checked under the caller's run lock."""
    for plan in plans:
        name = plan["entry"]["file"]
        for directory in directories:
            dest = os.path.join(directory, name)
            if os.path.exists(dest):
                return {"field": "images",
                        "error": "image destination %s already "
                                 "exists; refusing to overwrite "
                                 "it" % dest}
    return None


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


def copy_images(plans, dest_dir):
    """Copy every plan's source into dest_dir under its entry
    filename; return the entries. All-or-nothing: on any failure
    the copies this call made are removed and the exception
    propagates. A destination that already exists is never
    overwritten and never removed by the cleanup (only files this
    call created are)."""
    copied = []
    try:
        for plan in plans:
            dest = os.path.join(dest_dir, plan["entry"]["file"])
            _copy_image_exclusive(plan["source"], dest)
            copied.append(dest)
    except BaseException:
        for dest in copied:
            try:
                os.unlink(dest)
            except OSError:
                pass
        raise
    return [plan["entry"] for plan in plans]


def remove_copied(plans, dest_dir):
    """Remove copies a successful copy_images made, when a later
    step of the caller's invocation fails (all-or-nothing). Only
    call after copy_images returned: then every destination is a
    file this invocation created."""
    for plan in plans:
        try:
            os.unlink(os.path.join(dest_dir, plan["entry"]["file"]))
        except OSError:
            pass

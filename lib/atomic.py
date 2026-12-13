"""Atomic state-file writes (concurrency hardening, Dec 11, 2026).

Every state file the system writes (setup files, the monitor handoff
and run log, the journal sync metadata and staged copies) goes through
here instead of open(path, "w"): truncating in place means a crash or
VM replacement mid-write corrupts the file, and a concurrent reader
(sync, digest) can read torn JSON.

The write goes to a temp file in the same directory, is flushed and
fsynced, then os.replace()d onto the target. Readers see the old file
or the new file, never a torn one; a crash mid-write leaves the
previous file byte-intact and at worst an orphaned temp file. The
fsync before the replace (plus a best-effort directory fsync after)
makes the new content durable across a VM crash, not just visible:
without it a crash could leave the replaced name pointing at a
zero-length or stale file. These files are small and written at most
a few times per run, so the cost is negligible.

Permissions: an existing target keeps its mode; a new file gets
0o644 (the mode open("w") produced under the usual umask), except
atomic_copy_file, where a new destination takes the source's mode
(the shutil.copy behavior it replaces). A symlinked target is
written through to its real path, so the link itself survives.
"""

import json
import os
import shutil
import stat
import tempfile


def _temp_prefix(path):
    """Temp-file prefix naming the target, truncated so a long
    basename cannot push the temp name past the filesystem's
    255-byte component limit (Batch H P2: a setup id near the
    limit made mkstemp fail with ENAMETOOLONG, so the state file
    could not be saved at all). mkstemp appends 8 random chars
    plus our ".tmp" suffix; 100 prefix bytes leaves ample room
    while keeping orphaned temps attributable to their target."""
    name = os.path.basename(path).encode("utf-8", "surrogateescape")
    return (b"." + name[:98] + b".").decode("utf-8", "ignore")


def _target_mode(path, default=0o644):
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return default


def atomic_write(path, write_fn, default_mode=0o644):
    """Write `path` atomically. `write_fn(fileobj)` writes the content
    to a binary temp file in the target's directory; on success the
    temp file replaces the target. Any exception (from write_fn or
    the filesystem) removes the temp file and leaves the previous
    target untouched."""
    if os.path.islink(path):
        path = os.path.realpath(path)
    directory = os.path.dirname(os.path.abspath(path))
    mode = _target_mode(path, default_mode)
    fd, tmp = tempfile.mkstemp(
        dir=directory, prefix=_temp_prefix(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            write_fn(f)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        tmp = None
        _fsync_dir(directory)
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _fsync_dir(directory):
    """Best-effort fsync of a directory so the rename itself is
    durable. Some filesystems refuse directory fsync; the replace is
    still atomic for readers either way."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_text(path, text, encoding="utf-8"):
    atomic_write(path, lambda f: f.write(text.encode(encoding)))


def atomic_write_json(path, obj, indent=2, trailing_newline=True):
    """json.dump with the same formatting the direct writes used
    (indent=2, optional trailing newline). Serialization happens
    before the temp file is created, so an unserializable object
    fails without touching the filesystem."""
    text = json.dumps(obj, indent=indent)
    if trailing_newline:
        text += "\n"
    atomic_write_text(path, text)


def atomic_copy_file(src, dst):
    """Copy src onto dst atomically (the shutil.copyfile/copy
    replacement). A new destination takes the source's mode; an
    existing destination keeps its own."""
    def _copy(f):
        with open(src, "rb") as sf:
            shutil.copyfileobj(sf, f)
    atomic_write(dst, _copy, default_mode=_target_mode(src))

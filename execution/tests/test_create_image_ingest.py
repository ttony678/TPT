#!/usr/bin/env python3
"""Tests for creation image ingest in execution/create_setup.py.

Tony's Dec 3 rule: a picture posted for a trend-line setup is
captured and saved with the trade. The create CLI copies the bytes
itself (--image/--image-label flags); intent `images` still
refuses, so the file never records a screenshot the CLI did not
copy. All-or-nothing with creation, under the run lock, against a
throwaway repo root. No live setup file is touched.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, load_lib, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
from test_create_cli import intent  # noqa: E402

load_monitor()
import create_setup  # noqa: E402
import image_ingest  # noqa: E402  (shared ingest, lib/)
store = load_lib("setup")

NOW = ter.utc(2026, 12, 13, 10, 15)
CREATE = os.path.join(EXECUTION_DIR, "create_setup.py")
PNG = b"\x89PNG\r\n\x1a\n" + b"fake-chart-bytes"


class ImageCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="img-ingest-")
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        self.config = os.path.join(self.root, "config")
        os.makedirs(self.state)
        os.makedirs(self.config)
        with open(os.path.join(self.config, "bitunix-defaults.json"),
                  "w", encoding="utf-8") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)
        self.src_dir = os.path.join(self.root, "uploads")
        os.makedirs(self.src_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, name="chart.png", data=PNG):
        path = os.path.join(self.src_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def create(self, setup, images=None, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("tpt_home", self.root)
        kw.setdefault("lock_timeout", 0.2)
        kw.setdefault("place", False)
        return create_setup.create_setup(setup, images=images, **kw)

    def venue_dir(self, setup):
        return os.path.join(self.root, "setups",
                            setup["venue"])

    def assert_nothing_written(self, setup):
        directory = self.venue_dir(setup)
        names = os.listdir(directory) if os.path.isdir(directory) \
            else []
        self.assertEqual(names, [], names)


class HappyPathTests(ImageCase):
    def test_creation_with_image(self):
        setup = intent("line")
        src = self.source()
        code, out = self.create(setup, images=[{
            "source": src, "label": "4h rising line, second touch"}])
        self.assertEqual((code, out["result"]), (0, "created"), out)
        entry = {"file": setup["id"]
                 + "-creation-4h-rising-line-second-touch.png",
                 "role": "creation",
                 "label": "4h rising line, second touch",
                 "added_at": "2026-12-13T02:15:00-08:00"}
        self.assertEqual(out["images"], [entry])
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["images"], [entry])
        self.assertEqual(store.validate_setup(saved), [])
        dest = os.path.join(self.venue_dir(setup), entry["file"])
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), PNG)

    def test_multiple_images_distinct_labels(self):
        setup = intent("line")
        code, out = self.create(setup, images=[
            {"source": self.source("a.png"), "role": "creation",
             "label": "entry line"},
            {"source": self.source("b.jpg", b"\xff\xd8jpeg"),
             "label": "exit line!"}])
        self.assertEqual(code, 0, out)
        names = sorted(os.listdir(self.venue_dir(setup)))
        self.assertEqual(names, sorted([
            setup["id"] + ".json",
            setup["id"] + "-creation-entry-line.png",
            setup["id"] + "-creation-exit-line.jpg"]))

    def test_dry_run_copies_nothing(self):
        setup = intent("line")
        code, out = self.create(
            setup, dry_run=True,
            images=[{"source": self.source(), "label": "the line"}])
        self.assertEqual((code, out["result"]),
                         (0, "would_create"), out)
        self.assertTrue(any("WOULD copy image" in n
                            for n in out["notes"]), out)
        self.assert_nothing_written(setup)

    def test_cli_flags_subprocess(self):
        setup = intent("market")
        src = self.source()
        proc = subprocess.run(
            [sys.executable, CREATE, "--tpt-home", self.root,
             "--image", src, "--image-label", "my chart", "-"],
            input=json.dumps(setup), capture_output=True, text=True,
            timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "created")
        self.assertEqual(out["images"][0]["file"],
                         setup["id"] + "-creation-my-chart.png")
        self.assertTrue(os.path.exists(os.path.join(
            self.venue_dir(setup), out["images"][0]["file"])))

    def test_cli_flag_mismatch_refuses(self):
        setup = intent("market")
        proc = subprocess.run(
            [sys.executable, CREATE, "--tpt-home", self.root,
             "--image", self.source(), "-"],
            input=json.dumps(setup), capture_output=True, text=True,
            timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "refused")
        self.assert_nothing_written(setup)

    def test_ingested_image_archives_and_missing_never_blocks(self):
        setup = intent("line")
        code, out = self.create(setup, images=[
            {"source": self.source(), "label": "the line"},
            {"source": self.source("b.png", PNG + b"2"),
             "label": "second"}])
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        # One listed image vanishes before archive; the other must
        # still move and the archive must not block.
        os.unlink(os.path.join(self.venue_dir(setup),
                               saved["images"][1]["file"]))

        class Ctx:
            def __init__(self):
                self.logs, self.errors = [], []

            def log(self, msg):
                self.logs.append(msg)

            def error(self, sid, kind, msg):
                self.errors.append((sid, kind, msg))

            def would(self, sid, msg):
                self.logs.append(msg)

        ctx = Ctx()
        dest = store.move_to_completed(out["path"], dry_run=False)
        store.move_setup_images(out["path"], saved, False, ctx,
                                setup["id"])
        self.assertTrue(os.path.exists(dest))
        moved = os.path.join(os.path.dirname(dest),
                             saved["images"][0]["file"])
        self.assertTrue(os.path.exists(moved))
        self.assertEqual(ctx.errors, [])


class RefusalTests(ImageCase):
    def assert_refused(self, images, field, setup=None):
        setup = setup or intent("line")
        code, out = self.create(setup, images=images)
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "refused", False), out)
        self.assertIn(field, [e["field"] for e in out["errors"]], out)
        self.assert_nothing_written(setup)
        return out

    def test_same_bytes_within_batch_refused(self):
        # Identical content under distinct labels is a
        # double-record (sha256 dedup), refused at creation too.
        out = self.assert_refused(
            [{"source": self.source("a.png"), "label": "one"},
             {"source": self.source("b.png"), "label": "two"}],
            "images[1]")
        self.assertIn("identical content", out["reason"])

    def test_missing_source(self):
        self.assert_refused(
            [{"source": os.path.join(self.src_dir, "nope.png"),
              "label": "gone"}], "images[0].source")

    def test_bad_extension(self):
        self.assert_refused(
            [{"source": self.source("chart.txt", b"text"),
              "label": "not an image"}], "images[0].source")

    def test_empty_and_oversize(self):
        self.assert_refused(
            [{"source": self.source("empty.png", b""),
              "label": "empty"}], "images[0].source")
        big = self.source("big.png", b"x" * 64)
        with mock.patch.object(image_ingest, "IMAGE_MAX_BYTES", 32):
            self.assert_refused(
                [{"source": big, "label": "big"}],
                "images[0].source")

    def test_directory_source(self):
        self.assert_refused(
            [{"source": self.src_dir, "label": "dir"}],
            "images[0].source")

    def test_label_required_and_usable(self):
        self.assert_refused(
            [{"source": self.source(), "label": "  "}],
            "images[0].label")
        self.assert_refused(
            [{"source": self.source(), "label": "!!!"}],
            "images[0].label")

    def test_non_creation_role_refused(self):
        self.assert_refused(
            [{"source": self.source(), "role": "review",
              "label": "later"}], "images[0].role")

    def test_duplicate_destination_refused(self):
        self.assert_refused([
            {"source": self.source("a.png"), "label": "same label"},
            {"source": self.source("b.png"), "label": "Same  label!"}],
            "images[1]")

    def test_existing_destination_never_overwritten(self):
        setup = intent("line")
        directory = self.venue_dir(setup)
        os.makedirs(directory)
        dest = os.path.join(
            directory, setup["id"] + "-creation-the-line.png")
        with open(dest, "wb") as f:
            f.write(b"original")
        code, out = self.create(
            setup, images=[{"source": self.source(),
                            "label": "the line"}])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"original")
        self.assertFalse(os.path.exists(
            os.path.join(directory, setup["id"] + ".json")))

    def test_intent_images_field_still_refused(self):
        setup = intent("line", images=[])
        code, out = self.create(
            setup, images=[{"source": self.source(),
                            "label": "the line"}])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("images", [e["field"] for e in out["errors"]])
        self.assert_nothing_written(setup)

    def test_invalid_intent_and_image_named_together(self):
        setup = intent("line")
        del setup["category"]
        code, out = self.create(
            setup, images=[{"source": "/nonexistent/x.png",
                            "label": "gone"}])
        fields = [e["field"] for e in out["errors"]]
        self.assertIn("category", fields)
        self.assertIn("images[0].source", fields)
        self.assert_nothing_written(setup)


class FailureCleanupTests(ImageCase):
    def test_setup_write_failure_removes_copied_images(self):
        setup = intent("line")
        with mock.patch.object(
                create_setup.atomic, "atomic_write_json",
                side_effect=OSError("disk full")):
            code, out = self.create(setup, images=[
                {"source": self.source(), "label": "the line"}])
        self.assertEqual((code, out["result"]), (2, "error"), out)
        self.assert_nothing_written(setup)

    def test_second_copy_failure_removes_first(self):
        setup = intent("line")
        real_copy = image_ingest._copy_image_exclusive
        calls = []

        def flaky(source, dest):
            calls.append(dest)
            if len(calls) == 2:
                raise OSError("copy failed")
            return real_copy(source, dest)

        with mock.patch.object(image_ingest, "_copy_image_exclusive",
                               flaky):
            code, out = self.create(setup, images=[
                {"source": self.source("a.png"), "label": "one"},
                {"source": self.source("b.png", PNG + b"2"),
                 "label": "two"}])
        self.assertEqual((code, out["result"]), (2, "error"), out)
        self.assert_nothing_written(setup)


if __name__ == "__main__":
    unittest.main()

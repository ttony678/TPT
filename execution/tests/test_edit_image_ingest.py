#!/usr/bin/env python3
"""Tests for edit-CLI image ingest + the shared lib/image_ingest.py.

Creation ingest is covered by test_create_image_ingest.py through
the create door; this file covers the shared module directly and
the edit door: repeatable --image/--image-label/--image-role
triples, all roles, any status, all-or-nothing with field edits
and venue action, duplicates refused, dry-run copies nothing.
All venue contact is the edit suite's StatefulBroker; no network,
no live setup file touched.
"""
import json
import os
import subprocess
import sys
import unittest
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/

from _harness import load_lib, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
from test_edit_cli import (  # noqa: E402
    EditCliCase, NOW, position, tp_row)

load_monitor()
import edit_setup  # noqa: E402
import image_ingest  # noqa: E402
store = load_lib("setup")

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-chart-bytes"
EDIT_CLI = os.path.join(os.path.dirname(HERE), "edit_setup.py")


class ImageEditCase(EditCliCase):
    def setUp(self):
        super().setUp()
        self.src_dir = os.path.join(self.dir, "uploads")
        os.makedirs(self.src_dir)

    def source(self, name="chart.png", data=PNG):
        path = os.path.join(self.src_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def edit(self, sets=(), unsets=(), dry_run=False,
             lock_timeout=0.2, images=None):
        return edit_setup.edit_setup(
            self.path, list(sets), list(unsets), now=NOW,
            dry_run=dry_run, brokers={"bitunix": self.broker,
                                      "ibkr": self.broker},
            lock_dir=self.lock_dir, lock_timeout=lock_timeout,
            images=images)

    def img(self, name="chart.png", label="the line", role="entry",
            data=PNG):
        return {"source": self.source(name, data), "label": label,
                "role": role}

    def dest(self, entry, directory=None):
        return os.path.join(directory or os.path.dirname(self.path),
                            entry["file"])

    def in_trade(self, **kw):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=100.0,
                            target=110.0, **kw)
        self.broker.positions_list = [position()]
        self.broker.tpsl_rows = [tp_row(110.0)]
        return s


class SharedModuleTests(ImageEditCase):
    def test_validate_image_plan_and_errors(self):
        plan = image_ingest.validate_image(
            self.source(), "  second touch ", "entry", "btc-x", NOW)
        self.assertEqual(plan["entry"], {
            "file": "btc-x-entry-second-touch.png", "role": "entry",
            "label": "second touch",
            "added_at": "2026-12-11T14:00:00-08:00"})
        with self.assertRaises(image_ingest.ImageRefused) as cm:
            image_ingest.validate_image(
                "/nonexistent/x.txt", " ", "photo", "btc-x", NOW)
        suffixes = [s for s, _m in cm.exception.errors]
        self.assertEqual(suffixes, [".role", ".label", ".source",
                                    ".source"])

    def test_copy_images_all_or_nothing_and_never_overwrites(self):
        plans, errors = image_ingest.validate_images(
            [self.img("a.png", "one"),
             self.img("b.png", "two", data=PNG + b"2")],
            "btc-x", NOW, existing=[])
        self.assertEqual(errors, [])
        dest_dir = os.path.join(self.dir, "dest")
        os.makedirs(dest_dir)
        # A pre-existing destination is never overwritten and never
        # removed by the failure cleanup.
        clash = os.path.join(dest_dir, plans[1]["entry"]["file"])
        with open(clash, "wb") as f:
            f.write(b"original")
        with self.assertRaises(FileExistsError):
            image_ingest.copy_images(plans, dest_dir)
        self.assertEqual(os.listdir(dest_dir),
                         [plans[1]["entry"]["file"]])
        with open(clash, "rb") as f:
            self.assertEqual(f.read(), b"original")
        os.unlink(clash)
        entries = image_ingest.copy_images(plans, dest_dir)
        self.assertEqual(entries, [p["entry"] for p in plans])
        self.assertEqual(sorted(os.listdir(dest_dir)), sorted(
            p["entry"]["file"] for p in plans))


class HappyPathTests(ImageEditCase):
    def test_multiple_images_all_roles_one_invocation(self):
        existing = {"file": "btc-long-limit-creation-first.png",
                    "role": "creation", "label": "first",
                    "added_at": "2026-12-09T10:00:00-08:00"}
        self.write(ter.limit_setup(images=[existing]))
        code, out = self.edit(images=[
            self.img("a.png", "creation again", "creation"),
            self.img("b.png", "entry fill", "entry", PNG + b"entry"),
            self.img("c.jpg", "close out", "close", b"\xff\xd8jpg"),
            self.img("d.webp", "review notes", "review", b"webp")])
        self.assertEqual((code, out["result"]), (0, "edited"), out)
        self.assertEqual([e["role"] for e in out["images"]],
                         ["creation", "entry", "close", "review"])
        saved = self.read()
        self.assertEqual(saved["images"][0], existing)
        self.assertEqual(saved["images"][1:], out["images"])
        self.assertEqual(store.validate_setup(saved), [])
        for entry in out["images"]:
            self.assertTrue(os.path.exists(self.dest(entry)), entry)
        changes = {c["field"]: c for c in out["changes"]}
        self.assertEqual(changes["images"]["old"], [existing])
        self.assertEqual(changes["images"]["new"], saved["images"])
        self.assertEqual(self.broker.calls, [])

    def test_terminal_completed_setup_attach_lands_beside_file(self):
        completed = os.path.join(self.dir, "completed")
        os.makedirs(completed)
        self.path = os.path.join(completed, "s.json")
        self.write(ter.limit_setup(status="closed_other"))
        code, out = self.edit(
            [("review", {"direction": "right", "exit": "right"})],
            images=[self.img(label="how it ended", role="review")])
        self.assertEqual(code, 0, out)
        entry = out["images"][0]
        self.assertTrue(os.path.exists(self.dest(entry, completed)))
        self.assertFalse(os.path.exists(self.dest(entry, self.dir)))
        self.assertEqual(self.read()["review"]["direction"], "right")

    def test_terminal_trading_field_with_image_refused(self):
        before = self.write(ter.limit_setup(status="closed_other"))
        code, out = self.edit([("target", 120.0)],
                              images=[self.img()])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(out["images"], [])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])

    def test_in_trade_image_only_attach(self):
        self.write(self.in_trade())
        code, out = self.edit(images=[self.img()])
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))
        self.assertEqual(self.broker.calls, [])

    def test_dry_run_validates_and_previews_copies_nothing(self):
        before = self.write(self.in_trade())
        code, out = self.edit(
            [("target", 120.0)], dry_run=True,
            images=[self.img("a.png", "one"),
                    self.img("b.png", "two", "close", PNG + b"2")])
        self.assertEqual((code, out["result"]), (0, "edited"), out)
        self.assertEqual(len(out["images"]), 2)
        self.assertEqual(
            sum("WOULD copy image" in n for n in out["notes"]), 2, out)
        self.assertEqual(self.bytes(), before)
        for entry in out["images"]:
            self.assertFalse(os.path.exists(self.dest(entry)))
        self.assertEqual(self.broker.calls, [])

    def test_pending_op_repaired_first_then_image_attaches(self):
        s = self.in_trade()
        s["pending_op"] = {"kind": "tpsl", "from": {"target": 110.0},
                           "to": {"target": 120.0},
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        self.broker.tpsl_rows = []  # cancelled, crash before place
        self.write(s)
        code, out = self.edit(images=[self.img()])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["target"], 120.0)
        self.assertNotIn("pending_op", got)
        self.assertEqual(got["images"], out["images"])
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))

    def test_resting_order_tp_edit_with_image(self):
        self.write(ter.limit_setup(order_id="ord-1",
                                   limit_price=100.0, target=110.0))
        code, out = self.edit([("target", 120.0)],
                              images=[self.img()])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["pending_op"]["kind"], "replace_entry")
        self.assertEqual(got["images"], out["images"])
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))

    def test_ingested_images_archive_with_setup(self):
        self.write(ter.limit_setup())
        code, out = self.edit(images=[
            self.img("a.png", "one"),
            self.img("b.png", "two", "close", PNG + b"2")])
        self.assertEqual(code, 0, out)
        saved = self.read()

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
        dest = store.move_to_completed(self.path, dry_run=False)
        store.move_setup_images(self.path, saved, False, ctx,
                                saved["id"])
        self.assertEqual(ctx.errors, [])
        for entry in out["images"]:
            self.assertTrue(os.path.exists(
                os.path.join(os.path.dirname(dest), entry["file"])))
            self.assertFalse(os.path.exists(self.dest(entry)))


class RefusalTests(ImageEditCase):
    def assert_refused_nothing_copied(self, code, out, before):
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(out["images"], [])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(
            [n for n in os.listdir(os.path.dirname(self.path))
             if n.rsplit(".", 1)[-1] in ("png", "jpg", "webp")], [])

    def test_duplicate_recorded_role_label_refused(self):
        existing = {"file": "btc-long-limit-entry-the-line.png",
                    "role": "entry", "label": "the line",
                    "added_at": "2026-12-09T10:00:00-08:00"}
        before = self.write(ter.limit_setup(images=[existing]))
        # Same role+label under a different extension is still a
        # double-record.
        code, out = self.edit(images=[
            self.img("again.jpg", "The  line", "entry", b"\xff\xd8")])
        self.assert_refused_nothing_copied(code, out, before)
        self.assertIn("already recorded", out["reason"])

    def test_existing_destination_never_overwritten(self):
        before = self.write(ter.limit_setup())
        dest = os.path.join(
            self.dir, "btc-long-limit-entry-the-line.png")
        with open(dest, "wb") as f:
            f.write(b"original")
        code, out = self.edit(images=[self.img()])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(self.bytes(), before)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"original")

    def test_duplicate_within_batch_refused(self):
        before = self.write(ter.limit_setup())
        code, out = self.edit(images=[
            self.img("a.png", "same", "entry"),
            self.img("b.jpg", "same", "entry", b"\xff\xd8")])
        self.assert_refused_nothing_copied(code, out, before)

    def test_bad_role_and_missing_source_refused(self):
        before = self.write(ter.limit_setup())
        code, out = self.edit(images=[self.img(role="photo")])
        self.assert_refused_nothing_copied(code, out, before)
        self.assertIn("images[0].role", out["reason"])
        code, out = self.edit(images=[{
            "source": os.path.join(self.src_dir, "nope.png"),
            "label": "gone", "role": "entry"}])
        self.assert_refused_nothing_copied(code, out, before)
        self.assertIn("images[0].source", out["reason"])

    def test_set_and_unset_images_refused(self):
        before = self.write(ter.limit_setup(images=[]))
        code, out = self.edit([("images", [{
            "file": "x.png", "role": "entry", "label": "x",
            "added_at": "2026-12-11T14:00:00-08:00"}])])
        self.assert_refused_nothing_copied(code, out, before)
        self.assertIn("--image", out["reason"])
        code, out = self.edit([], ["images"])
        self.assert_refused_nothing_copied(code, out, before)

    def test_malformed_existing_images_refused(self):
        before = self.write(ter.limit_setup(images="chart.png"))
        code, out = self.edit(images=[self.img()])
        self.assert_refused_nothing_copied(code, out, before)
        self.assertIn("malformed", out["reason"])


class AtomicityTests(ImageEditCase):
    def test_image_validation_failure_blocks_tp_edit_and_venue(self):
        before = self.write(self.in_trade())
        code, out = self.edit(
            [("target", 120.0)],
            images=[{"source": "/nonexistent/x.png",
                     "label": "gone", "role": "entry"}])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.broker.calls, [])

    def test_tp_edit_with_image_success_both_land(self):
        self.write(self.in_trade())
        code, out = self.edit([("target", 120.0), ("note", "moved")],
                              images=[self.img()])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["target"], 120.0)
        self.assertEqual(got["images"], out["images"])
        self.assertNotIn("pending_op", got)
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))

    def test_venue_verify_failure_removes_copies_no_entries(self):
        self.write(self.in_trade())
        self.broker.verify_fail = True
        code, out = self.edit([("target", 120.0), ("note", "moved")],
                              images=[self.img()])
        self.assertEqual((code, out["result"]), (2, "error"), out)
        self.assertEqual(out["images"], [])
        got = self.read()
        self.assertEqual(got["target"], 110.0)
        self.assertNotIn("images", got)
        # Non-image fields ride pending_op for repair; images do not.
        self.assertEqual(got["pending_op"]["also"], {"note": "moved"})
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])

    def test_position_gone_removes_copies_no_entries(self):
        self.write(self.in_trade())
        self.broker.positions_list = []
        code, out = self.edit([("target", 120.0)],
                              images=[self.img()])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        got = self.read()
        self.assertNotIn("images", got)
        self.assertNotIn("pending_op", got)
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])

    def test_save_failure_removes_copies_no_entries(self):
        before = self.write(ter.limit_setup())
        with mock.patch.object(edit_setup.store, "save_setup",
                               side_effect=OSError("disk full")):
            code, out = self.edit([("note", "x")],
                                  images=[self.img()])
        self.assertEqual((code, out["result"]), (2, "error"), out)
        self.assertEqual(out["images"], [])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])

    def test_second_copy_failure_blocks_field_edit(self):
        before = self.write(ter.limit_setup())
        real_copy = image_ingest._copy_image_exclusive
        calls = []

        def flaky(source, dest):
            calls.append(dest)
            if len(calls) == 2:
                raise OSError("copy failed")
            return real_copy(source, dest)

        with mock.patch.object(image_ingest, "_copy_image_exclusive",
                               flaky):
            code, out = self.edit(
                [("note", "x")],
                images=[self.img("a.png", "one"),
                        self.img("b.png", "two", "close",
                                 PNG + b"2")])
        self.assertEqual((code, out["result"]), (2, "error"), out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])


class ContentHashTests(ImageEditCase):
    """Identical bytes under a new label refuse (sha256 dedup),
    in one batch and against recorded images; a recorded file
    that is missing or unreadable is skipped, never a crash."""

    def recorded(self, data=PNG, write_file=True):
        existing = {"file": "btc-long-limit-entry-the-line.png",
                    "role": "entry", "label": "the line",
                    "added_at": "2026-12-09T10:00:00-08:00"}
        before = self.write(ter.limit_setup(images=[existing]))
        if write_file:
            with open(os.path.join(self.dir, existing["file"]),
                      "wb") as f:
                f.write(data)
        return existing, before

    def test_same_bytes_different_label_vs_recorded_refused(self):
        existing, before = self.recorded()
        code, out = self.edit(images=[
            self.img("again.png", "a new name", "review")])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(out["images"], [])
        self.assertEqual(self.bytes(), before)
        self.assertIn("identical content", out["reason"])
        self.assertIn(existing["file"], out["reason"])
        # Only the recorded file sits beside the setup.
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [existing["file"]])

    def test_same_bytes_within_batch_refused(self):
        before = self.write(ter.limit_setup())
        code, out = self.edit(images=[
            self.img("a.png", "one", "entry"),
            self.img("b.png", "two", "close")])
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertIn("identical content", out["reason"])
        self.assertIn("in this batch", out["reason"])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(
            [n for n in os.listdir(self.dir) if n.endswith(".png")],
            [])

    def test_missing_recorded_file_does_not_block_attach(self):
        _existing, _before = self.recorded(write_file=False)
        code, out = self.edit(images=[
            self.img("new.png", "a new name", "review")])
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))
        self.assertEqual(len(self.read()["images"]), 2)

    def test_unreadable_recorded_file_does_not_block_attach(self):
        # A directory where the recorded file should be: stat
        # succeeds, hashing is skipped, attach proceeds.
        existing, _before = self.recorded(write_file=False)
        os.makedirs(os.path.join(self.dir, existing["file"]))
        code, out = self.edit(images=[
            self.img("new.png", "a new name", "review")])
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))

    def test_distinct_bytes_attach_fine_beside_recorded(self):
        self.recorded()
        code, out = self.edit(images=[
            self.img("new.png", "a new name", "review",
                     PNG + b"different")])
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(self.dest(out["images"][0])))


class CliTests(ImageEditCase):
    def live_path(self, completed=False):
        d = os.path.join(self.dir, "data", "setups", "bitunix",
                         *(["completed"] if completed else []))
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, "s.json")
        return self.path

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, EDIT_CLI, self.path, "--repo-root",
             self.dir, "--lock-dir", self.lock_dir,
             "--lock-timeout", "5"] + list(args),
            capture_output=True, text=True, timeout=60)

    def test_cli_multiple_images_subprocess(self):
        self.live_path()
        self.write(ter.limit_setup())
        a = self.source("a.png")
        b = self.source("b.png", PNG + b"b")
        proc = self.run_cli(
            "--image", a, "--image-label", "entry shot",
            "--image-role", "entry",
            "--image", b, "--image-label", "close shot",
            "--image-role", "close")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([e["role"] for e in out["images"]],
                         ["entry", "close"])
        for entry in out["images"]:
            self.assertTrue(os.path.exists(self.dest(entry)))

    def test_cli_flag_mismatch_refuses(self):
        self.live_path()
        before = self.write(ter.limit_setup())
        src = self.source()
        for args in (["--image", src, "--image-label", "x"],
                     ["--image", src, "--image-role", "entry"],
                     ["--image-label", "x", "--image-role", "entry"],
                     ["--image", src, "--image-label", "x",
                      "--image-role", "entry", "--image-role", "close"]):
            with self.subTest(args=args):
                proc = self.run_cli(*args)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                out = json.loads(proc.stdout)
                self.assertEqual(out["result"], "refused")
                self.assertIn("pair up", out["reason"])
                self.assertEqual(self.bytes(), before)


if __name__ == "__main__":
    unittest.main()

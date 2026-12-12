#!/usr/bin/env python3
"""Truth-table test for the shared entry-type dispatch (Dec 9, item 5).

The Bitunix checker (check_setup.py) and the monitor (monitor.py) each
define present_entry_types / validate_single_entry_type over the same
ENTRY_TYPE_FIELDS. They are two copies of one rule (the checker is a
standalone script and the monitor cannot import it without making a
checker syntax error a systemic monitor failure), so this test pins
both to identical behavior: for every subset of the four entry-type
fields, both must report the same present list and the same validation
error (or None), and the monitor's entry_type must return the matching
type or raise with the same message. A fifth entry type must be added
in both places, or this test fails.

The single-entry rule is a property of the current single-stage
schema, not a permanent invariant: a future pipeline of sequential
conditions (e.g. a close over a trend, then a line limit on the same
line) can replace the validation without rewriting the detection.

All exchange calls are mocked/faked; no real orders, no live state.

Run from the trading goal dir:
    python3 tests/test_entry_dispatch.py
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker, load_monitor

monitor = load_monitor()
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
BITUNIX = load_checker("bitunix")

# One representative present value per field (presence is what matters).
FIELD_VALUES = {
    "line": {},
    "limit_price": 1.0,
    "trigger_price": 1.0,
    "line_limit": {},
}

EXPECTED_TYPE = {
    "line": "line",
    "line_limit": "line_limit",
    "limit_price": "limit",
    "trigger_price": "price",
}


def setup_for(fields):
    """A setup dict with exactly `fields` present, venue bitunix."""
    setup = {"venue": "bitunix"}
    for f in fields:
        setup[f] = FIELD_VALUES[f]
    return setup


class TestEntryDispatchTruthTable(unittest.TestCase):
    def test_field_lists_match(self):
        # Both modules name the fields in the same order.
        self.assertEqual(list(BITUNIX.ENTRY_TYPE_FIELDS),
                         list(store.ENTRY_TYPE_FIELDS))
        self.assertEqual(list(BITUNIX.ENTRY_TYPE_FIELDS),
                         ["line", "limit_price", "trigger_price",
                          "line_limit"])

    def test_present_and_validate_agree_on_every_subset(self):
        # All 16 subsets of the four entry-type fields.
        fields = list(FIELD_VALUES)
        for n in range(0, 5):
            for subset in itertools.combinations(fields, n):
                setup = setup_for(subset)
                self.assertEqual(
                    BITUNIX.present_entry_types(setup),
                    store.present_entry_types(setup),
                    "present_entry_types differ for %s" % (subset,))
                self.assertEqual(
                    BITUNIX.validate_single_entry_type(setup),
                    store.validate_single_entry_type(setup),
                    "validate_single_entry_type differs for %s" % (subset,))

    def test_entry_type_returns_the_single_type(self):
        self.assertEqual(store.entry_type(setup_for([])), "market")
        for field, want in EXPECTED_TYPE.items():
            self.assertEqual(store.entry_type(setup_for([field])), want,
                             "entry_type for %s" % field)

    def test_entry_type_raises_with_the_shared_message(self):
        # Every multi-field subset: entry_type raises SetupError with
        # exactly the message the checker's validation returns.
        fields = list(FIELD_VALUES)
        for n in range(2, 5):
            for subset in itertools.combinations(fields, n):
                setup = setup_for(subset)
                want = BITUNIX.validate_single_entry_type(setup)
                self.assertIsNotNone(want, "no error for %s" % (subset,))
                with self.assertRaises(store.SetupError) as cm:
                    store.entry_type(setup)
                self.assertEqual(str(cm.exception), want,
                                 "message differs for %s" % (subset,))

    def test_legacy_line_plus_limit_price_message(self):
        # The legacy pair keeps its exact message in both places.
        setup = setup_for(["line", "limit_price"])
        want = "setup has both line and limit_price; never both"
        self.assertEqual(BITUNIX.validate_single_entry_type(setup), want)
        self.assertEqual(store.validate_single_entry_type(setup), want)
        with self.assertRaises(store.SetupError) as cm:
            store.entry_type(setup)
        self.assertEqual(str(cm.exception), want)

    def test_line_limit_bitunix_only(self):
        # A line-limit setup on another venue is refused at validation
        # with a clear message (not the old "limit_price parity" text).
        setup = setup_for(["line_limit"])
        setup["venue"] = "ibkr"
        with self.assertRaises(store.SetupError) as cm:
            store.entry_type(setup)
        self.assertIn("Bitunix only", str(cm.exception))
        self.assertIn("ibkr", str(cm.exception))
        self.assertNotIn("parity", str(cm.exception))
        # And a venue-less line-limit setup is refused too.
        setup = setup_for(["line_limit"])
        del setup["venue"]
        with self.assertRaises(store.SetupError) as cm:
            store.entry_type(setup)
        self.assertIn("Bitunix only", str(cm.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)

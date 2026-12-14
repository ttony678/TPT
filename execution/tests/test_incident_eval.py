#!/usr/bin/env python3
"""Guards for the incident/revert eval registry (ADR-0021).

The eval itself runs on demand (evals/run_incident_eval.py); the
suite pins the registry's integrity so a stale revert patch fails
here, loudly and by name, instead of silently measuring nothing:
ids unique, every fixed snippet matches exactly once in the
current tree, every expected test file exists. One end-to-end
incident runs through the runner to prove caught detection works.
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "evals"))
from incidents import INCIDENTS  # noqa: E402
import run_incident_eval as runner  # noqa: E402


class TestIncidentRegistry(unittest.TestCase):
    def test_ids_unique_and_fields_present(self):
        ids = [i["id"] for i in INCIDENTS]
        self.assertEqual(len(ids), len(set(ids)))
        for incident in INCIDENTS:
            for field in ("date", "fix", "description", "revert",
                          "tests"):
                self.assertTrue(incident.get(field),
                                "%s missing %s" % (incident["id"], field))

    def test_revert_snippets_match_exactly_once(self):
        for incident in INCIDENTS:
            for rel, fixed, buggy in incident["revert"]:
                with open(os.path.join(ROOT, rel)) as f:
                    text = f.read()
                self.assertEqual(
                    text.count(fixed), 1,
                    "%s: stale revert snippet in %s"
                    % (incident["id"], rel))
                self.assertNotEqual(fixed, buggy)

    def test_expected_test_files_exist(self):
        for incident in INCIDENTS:
            for rel in incident["tests"]:
                self.assertTrue(
                    os.path.isfile(os.path.join(ROOT, rel)),
                    "%s: missing test file %s" % (incident["id"], rel))

    def test_one_incident_end_to_end_is_caught(self):
        incident = [i for i in INCIDENTS
                    if i["id"] == "cap-counts-resting-orders"][0]
        caught, detail = runner.run_incident(incident)
        self.assertTrue(caught, detail)


if __name__ == "__main__":
    unittest.main()

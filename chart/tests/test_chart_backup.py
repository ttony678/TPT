# Epic 7.1: backup + counts of today's chart files, verified
# by re-reading the copy; source untouched, no overwrite.
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import backup_chart  # noqa: E402


def _seed(home):
    chart = os.path.join(home, "chart")
    os.makedirs(chart)
    json.dump({"drawings": [{"id": 28}, {"id": 29}], "nextId": 30},
              open(os.path.join(chart, "drawings.json"), "w"))
    json.dump({"setups": [{"id": 7}], "nextId": 8},
              open(os.path.join(chart, "setups.json"), "w"))
    json.dump({"indicators": {"fvg": True},
               "lastView": {"symbol": "ETHUSDT", "tf": "1d"}},
              open(os.path.join(chart, "prefs.json"), "w"))
    return chart


def test_backup_counts_and_verify(tmp_path):
    home = str(tmp_path)
    _seed(home)
    dest = os.path.join(home, "backup1")
    manifest = backup_chart.backup(home=home, dest=dest)
    files = manifest["files"]
    assert files["drawings.json"]["rows"] == 2
    assert files["drawings.json"]["nextId"] == 30
    assert files["setups.json"]["rows"] == 1
    assert files["prefs.json"]["hasIndicators"] is True
    assert files["prefs.json"]["hasLastView"] is True
    # Copy verifies against the manifest hashes.
    assert backup_chart.counts(dest) == files
    assert os.path.isfile(os.path.join(dest, "manifest.json"))


def test_backup_refuses_overwrite_and_missing_source(tmp_path):
    home = str(tmp_path)
    _seed(home)
    dest = os.path.join(home, "backup1")
    backup_chart.backup(home=home, dest=dest)
    try:
        backup_chart.backup(home=home, dest=dest)
        raise AssertionError("overwrite not refused")
    except SystemExit:
        pass
    try:
        backup_chart.backup(home=os.path.join(home, "nope"),
                            dest=os.path.join(home, "b2"))
        raise AssertionError("missing source not refused")
    except SystemExit:
        pass


def test_backup_missing_file_counts_none(tmp_path):
    home = str(tmp_path)
    chart = os.path.join(home, "chart")
    os.makedirs(chart)
    json.dump({"drawings": [], "nextId": 1},
              open(os.path.join(chart, "drawings.json"), "w"))
    manifest = backup_chart.backup(home=home,
                                   dest=os.path.join(home, "b"))
    assert manifest["files"]["setups.json"] is None
    assert manifest["files"]["prefs.json"] is None
    assert manifest["files"]["drawings.json"]["rows"] == 0

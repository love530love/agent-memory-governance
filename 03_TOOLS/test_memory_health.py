#!/usr/bin/env python
"""Tests for memory_health.py: --unit (Qoder budgets are BYTES) and stdout safety."""
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "memory_health.py")


def run(args, env=None):
    p = subprocess.run([sys.executable, TOOL] + args, capture_output=True, env=env)
    return SimpleNamespace(rc=p.returncode,
                           out=p.stdout.decode("utf-8", "replace"),
                           err=p.stderr.decode("utf-8", "replace"))


class UnitFlag(unittest.TestCase):
    def setUp(self):
        # CJK costs 3 bytes per char: 10_000 chars -> 30_000 bytes.
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "MEMORY.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("记" * 10_000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_unit_stays_chars_for_existing_callers(self):
        r = run(["--memory", self.path, "--budget", "25000"])
        self.assertEqual(r.rc, 0, r.err)
        self.assertIn("字符数为准", r.out)

    def test_bytes_unit_sees_the_same_file_as_over_budget(self):
        r = run(["--memory", self.path, "--budget", "25000", "--unit", "bytes"])
        self.assertEqual(r.rc, 1, r.out)
        self.assertIn("字节数为准", r.out)

    def test_the_two_units_disagree_on_one_file(self):
        c = run(["--memory", self.path, "--budget", "25000", "--unit", "chars"])
        b = run(["--memory", self.path, "--budget", "25000", "--unit", "bytes"])
        self.assertEqual((c.rc, b.rc), (0, 1))

    def test_unknown_unit_is_rejected(self):
        self.assertNotEqual(run(["--memory", self.path, "--unit", "lines"]).rc, 0)

    def test_over_budget_names_the_worst_sections(self):
        r = run(["--memory", self.path, "--budget", "1000", "--unit", "bytes"])
        self.assertEqual(r.rc, 1)
        self.assertIn("超预算", r.out)


class StdoutSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "MEMORY.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("- [x](notes/gone.md)\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_survives_a_cp1252_stdio(self):
        # Crashing while printing turns the gate red for the wrong reason; here it must
        # still exit 1 for the real dangling link, with no traceback on stderr.
        notes = os.path.join(self.tmp.name, "notes")
        os.mkdir(notes)
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        r = run(["--memory", self.path, "--notes", notes, "--budget", "25000"], env=env)
        self.assertEqual(r.rc, 1, r.out + r.err)
        self.assertNotIn("UnicodeEncodeError", r.err)
        self.assertIn("索引断链", r.out)

    def test_dangling_link_still_detected(self):
        notes = os.path.join(self.tmp.name, "notes")
        os.mkdir(notes)
        r = run(["--memory", self.path, "--notes", notes])
        self.assertEqual(r.rc, 1)
        self.assertIn("索引断链", r.out)


if __name__ == "__main__":
    unittest.main()

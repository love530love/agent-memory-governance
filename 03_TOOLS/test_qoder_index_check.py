#!/usr/bin/env python
"""Tests for qoder_index_check.py -- the byte-budget authority for Qoder hot layers."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "qoder_index_check.py")
LINE = "- [标题](deep-a.md) — 摘要\n"


def run(args, env=None):
    p = subprocess.run([sys.executable, TOOL] + args, capture_output=True, env=env)
    return SimpleNamespace(rc=p.returncode,
                           out=p.stdout.decode("utf-8", "replace"),
                           err=p.stderr.decode("utf-8", "replace"),
                           json=_last_json(p.stdout.decode("utf-8", "replace")))


def _last_json(text):
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    return None


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.bl = os.path.join(self.tmp.name, "baseline.json")
        self.write("MEMORY.md", "# index\n\n" + LINE)
        self.write("deep-a.md", "body\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        with open(os.path.join(self.root, name), "w", encoding="utf-8") as f:
            f.write(text)

    def check(self, extra=()):
        return run(["--root", self.root] + list(extra))


class HappyPath(Fixture):
    def test_clean_root_is_healthy(self):
        r = self.check()
        self.assertEqual(r.rc, 0, r.out)

    def test_json_names_every_metric(self):
        d = self.check(["--json"]).json
        for key in ("bytes", "budget", "entries", "long_lines", "dangling",
                    "unregistered", "shards", "verdicts"):
            self.assertIn(key, d)


class HardFailures(Fixture):
    """These always block: a byte overflow silently deletes future entries."""

    def test_over_byte_budget_blocks(self):
        text = "# index\n\n" + LINE * 800
        self.assertGreater(len(text.encode("utf-8")), 25_000)  # premise, so the test can't go vacuous
        self.write("MEMORY.md", text)
        r = self.check()
        self.assertEqual(r.rc, 1)
        self.assertIn("OVER-BUDGET", r.out)

    def test_dangling_target_blocks(self):
        self.write("MEMORY.md", "# index\n\n- [x](missing.md) — y\n")
        self.assertEqual(self.check().rc, 1)
        self.assertIn("DANGLING", self.check().out)

    def test_budget_is_measured_in_bytes_not_chars(self):
        # 9,000 CJK chars = 27,000 bytes: over the real limit, under a char limit.
        self.write("MEMORY.md", "# 记" * 9000)
        self.assertIn("OVER-BUDGET", self.check().out)

    def test_json_bytes_is_the_raw_on_disk_size(self):
        # Universal-newline reads drop one byte per CRLF, so a text-mode count is not the file size.
        text = "# index\n\n" + LINE * 200
        crlf = text.replace("\n", "\r\n").encode("utf-8")
        self.assertGreater(len(crlf), len(text.encode("utf-8")))  # premise: the two readings differ
        with open(os.path.join(self.root, "MEMORY.md"), "wb") as f:
            f.write(crlf)
        d = self.check(["--json"]).json
        self.assertEqual(d["roots"][0]["bytes"], len(crlf))

    def test_crlf_only_overflow_blocks(self):
        # 24,999 B normalized, 25,171 B on disk: a text-mode count reads green while the slice cuts entries.
        unit = "- [标题](deep-a.md) — " + "甲" * 40 + "\n"
        text = "# index\n\n" + unit * 170
        crlf = text.replace("\n", "\r\n").encode("utf-8")
        self.assertLessEqual(len(text.encode("utf-8")), 25_000)
        self.assertGreater(len(crlf), 25_000)
        with open(os.path.join(self.root, "MEMORY.md"), "wb") as f:
            f.write(crlf)
        r = self.check()
        self.assertEqual(r.rc, 1, r.out)
        self.assertIn("OVER-BUDGET", r.out)


class Ratchet(Fixture):
    """Style debt that predates the baseline is reported, not blocked."""

    def test_first_run_records_debt_without_blocking(self):
        self.write("MEMORY.md", "# index\n\n- [" + "长" * 200 + "](deep-a.md)\n")
        r = self.check(["--baseline", self.bl])
        self.assertEqual(r.rc, 0, r.out)
        self.assertIn("DEBT", r.out)

    def test_rebase_then_new_violation_blocks(self):
        self.check(["--baseline", self.bl, "--rebase"])
        self.assertTrue(os.path.exists(self.bl))
        self.write("MEMORY.md", "# index\n\n" + LINE + "- [" + "长" * 200 + "](deep-a.md)\n")
        r = self.check(["--baseline", self.bl])
        self.assertEqual(r.rc, 1, r.out)
        self.assertIn("LONG-LINE", r.out)

    def test_rebase_freezes_existing_debt(self):
        self.write("MEMORY.md", "# index\n\n" + LINE + "- [" + "长" * 200 + "](deep-a.md)\n")
        self.check(["--baseline", self.bl, "--rebase"])
        self.assertEqual(self.check(["--baseline", self.bl]).rc, 0)

    def test_line_limit_is_measured_on_content_not_storage_width(self):
        # The 150-char limit describes the line's characters; the budget describes disk bytes.
        # Counting the CR as a character turns an exactly-150 line into fake LONG-LINE debt.
        prefix = "- [标题](deep-a.md) — "
        at_limit = prefix + "甲" * (150 - len(prefix)) + "\n"
        over = prefix + "甲" * (151 - len(prefix)) + "\n"
        self.assertEqual(len(at_limit.rstrip("\n")), 150)  # premise: this line sits on the limit
        crlf = ("# index\n\n" + at_limit + over).replace("\n", "\r\n").encode("utf-8")
        with open(os.path.join(self.root, "MEMORY.md"), "wb") as f:
            f.write(crlf)
        counts = re.search(r"long lines\s+(\d+)\s+.*fat titles\s+(\d+)", self.check().out)
        self.assertIsNotNone(counts, self.check().out)
        self.assertEqual(counts.group(1), "1")
        self.assertEqual(self.check(["--json"]).json["roots"][0]["bytes"], len(crlf))

    def test_unregistered_file_blocks_once_rebased(self):
        self.check(["--baseline", self.bl, "--rebase"])
        self.write("deep-new.md", "nobody points here\n")
        r = self.check(["--baseline", self.bl])
        self.assertEqual(r.rc, 1, r.out)
        self.assertIn("UNREGISTERED", r.out)


class StatsSwitch(Fixture):
    """The hook path must be able to skip body reads without hiding hard failures."""

    def test_no_stats_skips_body_metrics(self):
        self.write("huge.md", "x" * 2000 + "\n")
        full = self.check().out
        fast = self.check(["--no-stats"]).out
        self.assertRegex(full, r"unpageable\s+1\b")
        self.assertIn("skipped: --no-stats", fast)
        self.assertNotIn("skipped", full)

    def test_no_stats_still_blocks_a_dangling_route(self):
        self.write("MEMORY.md", "# index\n\n- [x](missing.md) — y\n")
        self.assertEqual(self.check(["--no-stats"]).rc, 1)


class Reachability(Fixture):
    def test_cjk_adjacent_filename_still_counts_as_registered(self):
        # Real index lines glue the target to CJK punctuation; a name that has to be pure
        # ASCII would report these as lost files and train everyone to ignore the gate.
        self.write("MEMORY.md", "# index\n\n- [见](deep-a.md)，另见 `deep-b.md`。\n")
        self.write("deep-b.md", "body\n")
        self.assertEqual(self.check().rc, 0)

    def test_shard_mention_counts_as_registered(self):
        self.write("MEMORY.md", "# index\n\n" + LINE + "- [分片](MEMORY-x.md) — 域\n")
        self.write("MEMORY-x.md", "## TOC\n- 标题 → `deep-b.md`\n")
        self.write("deep-b.md", "body\n")
        self.assertEqual(self.check().rc, 0)

    def test_shard_not_named_by_hot_layer_is_invisible(self):
        self.write("MEMORY-x.md", "- 标题 → `deep-b.md`\n")
        self.write("deep-b.md", "body\n")
        out = self.check(["--baseline", self.bl, "--rebase"]).out
        self.assertIn("UNLISTED-SHARD", out)
        self.assertIn("UNREGISTERED", self.check(["--baseline", self.bl]).out)

    def test_snapshot_target_lost_after_restructure_is_reach_break(self):
        snap = os.path.join(self.tmp.name, "old.md")
        self.write("MEMORY.md", "# index\n\n" + LINE + "- [分片](MEMORY-x.md) — 域\n")
        self.write("MEMORY-x.md", "## TOC\n- 标题 → `deep-a.md`\n")
        with open(snap, "w", encoding="utf-8") as f:
            f.write("- [a](deep-a.md)\n- [lost](deep-lost.md)\n")
        self.write("deep-lost.md", "body\n")
        r = self.check(["--check-reach", snap])
        self.assertEqual(r.rc, 1, r.out)
        self.assertIn("REACH-BREAK", r.out)
        self.assertIn("deep-lost.md", r.out)

    def test_reach_snapshot_targets_still_listed_pass(self):
        snap = os.path.join(self.tmp.name, "old.md")
        with open(snap, "w", encoding="utf-8") as f:
            f.write("- [a](deep-a.md)\n")
        self.assertEqual(self.check(["--check-reach", snap]).rc, 0)

    def test_reach_reports_how_many_routes_it_actually_checked(self):
        # Exit 0 with no tally is indistinguishable from a reach check that never ran.
        snap = os.path.join(self.tmp.name, "old.md")
        with open(snap, "w", encoding="utf-8") as f:
            f.write("- [a](deep-a.md)\n- [b](deep-a.md)\n")
        out = self.check(["--check-reach", snap]).out
        self.assertIn("reach", out)
        self.assertRegex(out.replace(" ", ""), r"reach\d+/2")

    def test_one_snapshot_cannot_be_judged_against_another_layer(self):
        # A snapshot describes one hot layer. Applied to every root it invents REACH-BREAK
        # on unrelated layers, which reads as a real rescue failure.
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        for d in (self.root, other):
            with open(os.path.join(d, "MEMORY.md"), "w", encoding="utf-8") as f:
                f.write("# index\n\n" + LINE)
            with open(os.path.join(d, "deep-a.md"), "w", encoding="utf-8") as f:
                f.write("body\n")
        snap = os.path.join(self.tmp.name, "old.md")
        with open(snap, "w", encoding="utf-8") as f:
            f.write("- [a](deep-a.md)\n")
        r = run(["--root", self.root, "--root", other, "--check-reach", snap])
        self.assertEqual(r.rc, 2, r.out)
        self.assertIn("--check-reach", r.out)
        self.assertNotIn("REACH-BREAK", r.out)

    def test_reach_snapshot_with_no_routes_cannot_read_as_verified(self):
        snap = os.path.join(self.tmp.name, "old.md")
        with open(snap, "w", encoding="utf-8") as f:
            f.write("# just a heading, no routes\n")
        out = self.check(["--check-reach", snap]).out
        self.assertRegex(out.replace(" ", ""), r"reach0")
        self.assertIn("notverified", out.replace(" ", "").lower())


class Safety(Fixture):
    def test_missing_root_is_reported_not_silently_zero(self):
        r = run(["--root", os.path.join(self.tmp.name, "nope")])
        self.assertEqual(r.rc, 1)
        self.assertIn("MISSING", r.out)

    def test_report_survives_a_cp1252_stdio(self):
        self.write("MEMORY.md", "# index\n\n- [中文" + "标题" * 60 + "](deep-a.md)\n")
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        r = run(["--root", self.root], env=env)
        self.assertNotIn("UnicodeEncodeError", r.err)

    def test_reads_and_writes_nothing_by_default(self):
        before = sorted(os.listdir(self.root))
        self.check()
        self.assertEqual(sorted(os.listdir(self.root)), before)


class MachineInterface(Fixture):
    """The Stop hook has to name the lost files, so the JSON must carry them."""

    def test_json_names_the_files_behind_each_finding(self):
        self.write("orphan.md", "nobody points here\n")
        d = self.check(["--json"]).json
        self.assertEqual(len(d["roots"]), 1)
        r = d["roots"][0]
        for key in ("label", "bytes", "entries", "hidden", "unregistered_names",
                    "dangling_names", "hard"):
            self.assertIn(key, r)
        self.assertIn("orphan.md", r["unregistered_names"])

    def test_json_reports_the_label_of_each_root(self):
        other = os.path.join(self.tmp.name, "second")
        os.mkdir(other)
        with open(os.path.join(other, "MEMORY.md"), "w", encoding="utf-8") as f:
            f.write("# index\n\n" + LINE)
        r = run(["--root", self.root, "--root", other, "--json"])
        self.assertEqual(sorted(x["label"] for x in r.json["roots"]),
                         sorted([os.path.basename(self.root), "second"]))


if __name__ == "__main__":
    unittest.main()

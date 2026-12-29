#!/usr/bin/env python
"""Tests for hooks/gate.py -- the enforcement half of the Qoder memory adapter.

Two contracts matter more than the wording: the hook must never block a session,
and it must never be silent about its own failure to run. A gate that quietly
didn't run is indistinguishable from a gate that found nothing.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from pathlib import Path
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(os.path.dirname(HERE), "hooks", "gate.py")
LINE = "- [标题](deep-a.md) — 摘要\n"


def load_gate():
    """Import hooks/gate.py as a module so tests can call its functions directly."""
    spec = importlib.util.spec_from_file_location("gate", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.qoder = self.tmp / ".qoder"
        self.mem = self.qoder / "memory"
        self.mem.mkdir(parents=True)
        self.repo = self.tmp / "repo"
        (self.repo / "03_TOOLS").mkdir(parents=True)
        shutil.copy(os.path.join(HERE, "qoder_index_check.py"), self.repo / "03_TOOLS")
        self.gate_module = load_gate()
        self.write("MEMORY.md", "# index\n\n" + LINE)
        self.write("deep-a.md", "body\n")

    def write(self, name, text):
        (self.mem / name).write_text(text, encoding="utf-8")

    def gate(self, mode, extra=(), repo=None, stdin=None):
        cmd = [sys.executable, GATE, mode, "--qoder", str(self.qoder),
               "--repo", str(repo if repo is not None else self.repo)] + list(extra)
        p = subprocess.run(cmd, capture_output=True,
                           input=stdin.encode("utf-8") if stdin else b"")
        return SimpleNamespace(rc=p.returncode,
                               out=p.stdout.decode("utf-8", "replace"),
                               err=p.stderr.decode("utf-8", "replace"))


class SessionStart(Fixture):
    def test_prints_the_injection_contract_in_bytes(self):
        r = self.gate("session-start")
        self.assertEqual(r.rc, 0, r.out + r.err)
        self.assertIn("25,000", r.out)
        self.assertIn("MEMORY.md", r.out)

    def test_prints_a_reading_per_root(self):
        self.assertRegex(self.gate("session-start").out, r"user .*\d+ B")

    def test_names_the_authority_it_ran(self):
        self.assertIn("qoder_index_check.py", self.gate("session-start").out)

    def test_still_exits_zero_when_the_index_is_broken(self):
        # A red hot layer must not stop the session from starting; it gets reported instead.
        self.write("MEMORY.md", "# index\n\n" + LINE * 800)
        r = self.gate("session-start")
        self.assertEqual(r.rc, 0, r.out)
        self.assertIn("OVER-BUDGET", r.out)

    def test_announces_that_it_could_not_run(self):
        empty = self.tmp / "norepo"
        empty.mkdir()
        r = self.gate("session-start", repo=empty)
        self.assertEqual(r.rc, 0)
        self.assertIn("体检未运行", r.out)

    def test_writes_nothing(self):
        before = sorted(os.listdir(self.mem))
        self.gate("session-start")
        self.assertEqual(sorted(os.listdir(self.mem)), before)


class Stop(Fixture):
    def test_clean_index_says_nothing(self):
        r = self.gate("stop")
        self.assertEqual(r.rc, 0, r.out + r.err)
        self.assertEqual(r.out.strip(), "")

    def test_unregistered_file_is_named_with_where_to_register_it(self):
        self.write("windows-quirks.md", "body\n")
        r = self.gate("stop")
        self.assertEqual(r.rc, 0)
        self.assertIn("windows-quirks.md", r.out)
        self.assertIn("TOC", r.out)

    def test_entry_past_the_slice_is_reported_as_lost(self):
        # The worst failure mode is an entry that never got written at all.
        self.write("MEMORY.md", "# index\n\n" + LINE * 800)
        r = self.gate("stop")
        self.assertIn("OVER-BUDGET", r.out)
        self.assertIn("静默拒写", r.out)

    def test_dangling_route_is_named(self):
        self.write("MEMORY.md", "# index\n\n- [x](gone.md) — y\n")
        self.assertIn("gone.md", self.gate("stop").out)

    def test_announces_that_it_could_not_run(self):
        empty = self.tmp / "norepo"
        empty.mkdir()
        self.assertIn("体检未运行", self.gate("stop", repo=empty).out)

    def test_workspace_cwd_selects_the_project_root(self):
        proj = self.qoder / "projects" / "H--X" / "memory"
        proj.mkdir(parents=True)
        (proj / "MEMORY.md").write_text("# index\n\n- [x](gone.md)\n", encoding="utf-8")
        self.assertIn("gone.md", self.gate("stop", extra=["--cwd", "H:\\X"]).out)

    def test_cwd_comes_from_the_hook_payload_on_stdin(self):
        proj = self.qoder / "projects" / "H--X" / "memory"
        proj.mkdir(parents=True)
        (proj / "MEMORY.md").write_text("# index\n\n- [x](gone.md)\n", encoding="utf-8")
        r = self.gate("stop", stdin=json.dumps({"cwd": "H:\\X"}))
        self.assertIn("gone.md", r.out)


class Slug(unittest.TestCase):
    """The project layer is only found if the slug rule matches Qoder's byte for byte."""

    def setUp(self):
        self.gate = load_gate()

    def test_every_non_alnum_char_becomes_its_own_dash(self):
        # Collapsing runs is the failure mode: a user-home path reads as one separator
        # but `\. ` is two characters, so the real dir is C--Users-me--qoder-...  # leak-fixture
        self.assertEqual(self.gate.project_slug(r"C:\Users\me\.qoder\memory"),  # leak-fixture
                         "C--Users-me--qoder-memory")
        self.assertEqual(self.gate.project_slug(r"D:\dev\Alpha_Project"),
                         "D--dev-Alpha-Project")

    def test_trailing_separator_is_not_part_of_the_name(self):
        self.assertEqual(self.gate.project_slug(r"D:\dev\Alpha\\"),
                         self.gate.project_slug(r"D:\dev\Alpha"))


class Labels(Fixture):
    def test_each_layer_is_named_by_which_layer_it_is(self):
        # Both layers live in a directory literally called "memory"; if the report inherits
        # the basename, a red project layer is indistinguishable from a red user layer.
        proj = self.qoder / "projects" / "H--X" / "memory"
        proj.mkdir(parents=True)
        (proj / "MEMORY.md").write_text("# index\n\n" + LINE, encoding="utf-8")
        r = self.gate("session-start", extra=["--cwd", "H:\\X"])
        self.assertIn("user ", r.out)
        self.assertIn("project:H--X ", r.out)
        self.assertEqual(r.out.count("memory "), 0)


    def test_on_disk_case_wins_over_the_derived_slug(self):
        # Qoder wrote this layer as k--... while the cwd is K:\... . Path lookups succeed on
        # either case, so a derived K-- label becomes a different baseline key and every
        # already-frozen finding reads as new debt -- which is how a gate gets ignored.
        (self.qoder / "projects" / "h--x" / "memory").mkdir(parents=True)
        (self.qoder / "projects" / "h--x" / "memory" / "MEMORY.md").write_text(
            "# index\n\n" + LINE, encoding="utf-8")
        roots = self.gate_module.roots_for(self.qoder, "H:\\X")
        self.assertEqual([r[0] for r in roots], ["user", "project:h--x"])
        self.assertEqual(roots[1][1].parent.name, "h--x")


class Manifest(Fixture):
    """The publishable half: if the manifest is wrong, the gate simply never runs in a session."""

    def setUp(self):
        super().setUp()
        self.root = os.path.dirname(os.path.dirname(os.path.abspath(GATE)))
        with open(os.path.join(self.root, "hooks", "hooks.json"), encoding="utf-8") as f:
            self.hooks = json.load(f)["hooks"]
        with open(os.path.join(self.root, ".qoder-plugin", "plugin.json"), encoding="utf-8") as f:
            self.plugin = json.load(f)

    def entries(self):
        for event, groups in self.hooks.items():
            for group in groups:
                for h in group.get("hooks", []):
                    yield event, group, h

    def test_gate_runs_on_open_and_on_close(self):
        self.assertIn("SessionStart", self.hooks)
        self.assertIn("Stop", self.hooks)

    def test_every_entry_is_a_bounded_command_pointing_at_real_files(self):
        # An unbounded hook can hang the client, and a path that drifted in a refactor makes
        # the gate silently never run -- which reads exactly like a clean index.
        seen = 0
        for event, _group, h in self.entries():
            seen += 1
            self.assertEqual(h["type"], "command", event)
            self.assertIsInstance(h.get("timeout"), int, event)
            self.assertLessEqual(h["timeout"], 10, event)
            argv = [h["command"]] + h.get("args", [])
            files = [a for a in argv if "${QODER_PLUGIN_ROOT}" in a]
            self.assertTrue(files, argv)
            for f in files:
                real = f.replace("${QODER_PLUGIN_ROOT}", self.root).replace("\\", "/")
                self.assertTrue(os.path.isfile(real), real)
        self.assertGreaterEqual(seen, 2)

    def test_the_stop_hook_does_not_hold_the_turn_open(self):
        # Stop output arrives after the reply; making it synchronous taxes every turn for a report.
        for event, group, _h in self.entries():
            if event == "Stop":
                self.assertTrue(group.get("async"), group)

    def test_plugin_manifest_is_installable(self):
        self.assertTrue(self.plugin.get("name"))
        self.assertRegex(self.plugin.get("version", r""), r"^\d+\.\d+\.\d+$")
        self.assertIn("qoder-plugin", self.plugin.get("keywords", []))


class Wrapper(Fixture):
    def test_wrapper_is_safe_to_checkout_on_windows(self):
        # autocrlf=true rewrites LF to CRLF on checkout, and bash reads the CR as part of the
        # command -- so a fresh install of this plugin would fail to run at all, quietly.
        raw = Path(os.path.join(os.path.dirname(GATE), "run.sh")).read_bytes()
        self.assertNotIn(b"\r", raw)
        attrs = Path(os.path.dirname(os.path.dirname(GATE))) / ".gitattributes"
        self.assertTrue(attrs.is_file(), "no .gitattributes")
        self.assertRegex(attrs.read_text(encoding="utf-8"), r"(?m)^\*\.sh\s+.*eol=lf")

    def test_wrapper_reports_its_own_crash_and_still_exits_zero(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash unavailable")
        copy = self.tmp / "plug"
        shutil.copytree(os.path.dirname(os.path.dirname(GATE)), copy,
                        ignore=shutil.ignore_patterns(".git"))
        (copy / "hooks" / "gate.py").write_text("this is not python", encoding="utf-8")
        p = subprocess.run([bash, str(copy / "hooks" / "run.sh"), "session-start"],
                           capture_output=True, input=b"")
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        self.assertIn("体检未运行".encode("utf-8"), p.stdout)


class Safety(Fixture):
    def test_gate_source_has_no_egress_or_shell(self):
        src = Path(GATE).read_text(encoding="utf-8")
        for bad in ("urllib", "http.client", "requests", "socket", "shell=True", "curl"):
            self.assertNotIn(bad, src, bad)

    def test_report_survives_a_cp1252_stdio(self):
        self.write("中文记忆件.md", "body\n")
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        p = subprocess.run([sys.executable, GATE, "stop", "--qoder", str(self.qoder),
                            "--repo", str(self.repo)], capture_output=True, env=env, input=b"")
        self.assertNotIn(b"UnicodeEncodeError", p.stderr)
        self.assertEqual(p.returncode, 0)

    def test_mode_is_required(self):
        self.assertNotEqual(subprocess.run([sys.executable, GATE], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()

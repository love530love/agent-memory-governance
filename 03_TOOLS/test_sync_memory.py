#!/usr/bin/env python
"""Tests for the qoder-app mirror preset and the public-repo leak gate.

The mirror is the only place where memory *bodies* leave this machine, so the
interesting behaviour is all in the guards: what refuses to run, what gets
stripped, and what stays byte-identical when nothing changed.
"""
import ast
import importlib.util
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "sync_memory.py")
_spec = importlib.util.spec_from_file_location("sync_memory", TOOL)
sm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sm)


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


def make_root(base, files):
    root = base / "memory"
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


class PublicGate(Temp):
    """Nothing machine-specific may reach the public governance repo."""

    def scan(self, body, names=()):
        gov = self.tmp / "gov"
        (gov / "01_DESIGN").mkdir(parents=True, exist_ok=True)
        (gov / "01_DESIGN" / "doc.md").write_text(body, encoding="utf-8")
        return sm.scan_public(gov, names)

    def scan_at(self, rel, body):
        gov = self.tmp / ("gov-" + rel.replace("/", "-"))
        f = gov / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
        return sm.scan_public(gov, ())

    def test_fixture_marker_silences_only_the_scanner_own_tests(self):
        # Without a hatch the gate can never test its own user-path rule; with an unbounded one,
        # a marker on a real leak is how the gate gets quietly turned off.
        hits = self.scan_at("03_TOOLS/test_x.py", 'assert "C:/Users/x" in s  # leak-fixture\n')
        self.assertEqual(hits, [])
        doc = self.scan_at("01_DESIGN/notes.md", "see C:/Users/x  # leak-fixture\n")
        self.assertTrue(doc, "marker exempted a non-test file")

    def test_absolute_user_path_is_a_leak(self):
        hits = self.scan("run C:\\Users\\someone\\script.py now\n")
        self.assertTrue(hits)
        self.assertIn("doc.md:1", hits[0])

    def test_forward_slash_user_path_is_a_leak_too(self):
        self.assertTrue(self.scan("see C:/Users/someone/x.md\n"))  # leak-fixture

    def test_private_memory_filename_is_a_leak(self):
        hits = self.scan("moved the record to windows-quirks.md\n", ["windows-quirks.md"])
        self.assertTrue(hits)
        self.assertIn("windows-quirks.md", hits[0])

    def test_generic_hot_layer_name_is_not_a_leak(self):
        # Every public doc talks about MEMORY.md; flagging it trains people to ignore
        # the gate, which is worse than having no gate.
        self.assertEqual(self.scan("the hot layer MEMORY.md is capped\n", ["MEMORY.md"]), [])

    def test_token_shapes_are_a_leak(self):
        for secret in ("ghp_" + "A" * 36, "sk-" + "a" * 20, "Bearer " + "t" * 24):
            self.assertTrue(self.scan("auth " + secret + "\n"), secret)

    def test_clean_doc_passes(self):
        body = ("# design\n\nbudget is 25,000 bytes; the hot layer MEMORY.md holds\n"
                "route lines only, shards carry the TOC.\n")
        self.assertEqual(self.scan(body, ["deep-topic.md", "MEMORY-x.md"]), [])

    def test_only_tracked_files_are_scanned(self):
        gov = self.tmp / "gov"
        (gov / ".gov").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(gov)], check=True)
        (gov / ".gitignore").write_text(".gov/\n", encoding="utf-8")
        (gov / ".gov" / "state.json").write_text('{"p":"C:\\\\Users\\\\x\\\\a"}\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(gov), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(gov), "commit", "-qm", "init"], check=True)
        self.assertEqual(sm.scan_public(gov, []), [])


class MirrorTree(Temp):
    def test_copies_markdown_preserving_relative_paths(self):
        src = make_root(self.tmp, {"MEMORY.md": "# idx\n", "notes/deep.md": "body\n"})
        dst = self.tmp / "mirror"
        r = sm.mirror_tree(src, dst)
        self.assertEqual(r["copied"], 2)
        self.assertEqual((dst / "notes" / "deep.md").read_text(encoding="utf-8"), "body\n")

    def test_live_wal_and_other_non_markdown_files_are_not_copied(self):
        # A copied -wal next to a snapshot db reads as a consistent pair; it is not.
        src = make_root(self.tmp, {"MEMORY.md": "# idx\n"})
        (src / "memory.db").write_bytes(b"SQLite format 3\x00")
        (src / "memory.db-wal").write_bytes(b"junk")
        (src / "notes.txt").write_text("plain\n", encoding="utf-8")
        r = sm.mirror_tree(src, self.tmp / "mirror")
        self.assertEqual(r["copied"], 1)
        self.assertFalse((self.tmp / "mirror" / "memory.db-wal").exists())

    def test_unchanged_tree_writes_nothing(self):
        src = make_root(self.tmp, {"MEMORY.md": "# idx\n", "a.md": "1\n"})
        dst = self.tmp / "mirror"
        sm.mirror_tree(src, dst)
        second = sm.mirror_tree(src, dst)
        self.assertEqual(second["copied"], 0)
        self.assertEqual(second["same"], 2)

    def test_changed_file_is_rewritten_byte_for_byte(self):
        src = make_root(self.tmp, {"a.md": "old\n"})
        dst = self.tmp / "mirror"
        sm.mirror_tree(src, dst)
        (src / "a.md").write_bytes("新内容\n".encode("utf-8"))
        self.assertEqual(sm.mirror_tree(src, dst)["copied"], 1)
        self.assertEqual((dst / "a.md").read_bytes(), src.joinpath("a.md").read_bytes())

    def test_upstream_deletion_is_reported_not_deleted(self):
        src = make_root(self.tmp, {"a.md": "1\n", "gone.md": "2\n"})
        dst = self.tmp / "mirror"
        sm.mirror_tree(src, dst)
        (src / "gone.md").unlink()
        r = sm.mirror_tree(src, dst)
        self.assertEqual(r["stale"], ["gone.md"])
        self.assertTrue((dst / "gone.md").exists())


class DbSnapshot(Temp):
    def make_db(self, tables):
        path = self.tmp / "memory.db"
        con = sqlite3.connect(str(path))
        for name, rows in tables.items():
            con.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY, body TEXT)")
            con.executemany(f"INSERT INTO {name} (body) VALUES (?)", [(r,) for r in rows])
        con.commit()
        con.close()
        return path

    def snapshot(self, tables):
        src = self.make_db(tables)
        dst = self.tmp / "app"
        return src, sm.db_snapshot(src, dst)

    def test_snapshot_keeps_whitelisted_rows(self):
        src, r = self.snapshot({"system_config": ["a", "b"]})
        self.assertEqual(r["status"], "ok", r)
        con = sqlite3.connect(str(self.tmp / "app" / "memory.db"))
        self.assertEqual([x[0] for x in con.execute("SELECT body FROM system_config ORDER BY id")],
                         ["a", "b"])
        con.close()

    def test_session_bodies_are_stripped_but_the_table_survives(self):
        # Schema must stay so the store can be reopened; the 39 chat bodies must not ship.
        src, r = self.snapshot({"chat_session": ["我的私聊正文", "另一段正文"]})
        self.assertEqual(r["status"], "ok", r)
        con = sqlite3.connect(str(self.tmp / "app" / "memory.db"))
        self.assertEqual(con.execute("SELECT count(*) FROM chat_session").fetchone()[0], 0)
        con.close()
        self.assertEqual(r["stripped"].get("chat_session"), 2)

    def test_manifest_is_deterministic_across_rounds(self):
        src, r = self.snapshot({"system_rule": ["x"], "chat_session": ["y"]})
        first = (self.tmp / "app" / "manifest.txt").read_bytes()
        sm.db_snapshot(src, self.tmp / "app")
        second = (self.tmp / "app" / "manifest.txt").read_bytes()
        # A timestamp in the manifest would make every round look like a change and
        # destroy the idempotence the pipeline depends on.
        self.assertEqual(first, second)
        self.assertIn(b"chat_session", first)
        self.assertIn(b"EXCLUDED", first)
        self.assertNotRegex(first.decode("utf-8"), r"\d{4}-\d{2}-\d{2}T")

    def test_sentinel_table_with_rows_blocks_the_snapshot(self):
        src, r = self.snapshot({"agent_trace": ["noise"]})
        self.assertEqual(r["status"], "SKIPPED")
        self.assertIn("agent_trace", r["reason"])
        self.assertFalse((self.tmp / "app" / "memory.db").exists())

    def test_unreadable_source_is_skipped_not_guessed(self):
        bad = self.tmp / "memory.db"
        bad.write_bytes(b"this is not a database")
        r = sm.db_snapshot(bad, self.tmp / "app")
        self.assertEqual(r["status"], "SKIPPED")
        self.assertFalse((self.tmp / "app" / "memory.db").exists())

    def test_snapshot_never_opens_the_source_for_writing(self):
        src, r = self.snapshot({"system_config": ["a"]})
        con = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
        self.assertEqual(con.execute("SELECT count(*) FROM system_config").fetchone()[0], 1)
        con.close()

    def test_cloud_account_sentinel_holds_even_against_include_chat(self):
        # The opt-in flag only relaxes chat bodies; it must not be able to bulldoze the
        # sync-state sentinel, which exists so a half-written store never gets archived.
        src = self.make_db({"chat_session": ["私聊正文"], "memory_cloud_account": ["acct"]})
        dst = self.tmp / "app"
        r = sm.db_snapshot(src, dst, include_chat=True)
        self.assertEqual(r["status"], "SKIPPED")
        self.assertIn("memory_cloud_account", r["reason"])
        self.assertFalse((dst / "memory.db").exists())

    def test_excluded_row_counts_the_snapshot_not_the_source(self):
        # The count column means "rows in this snapshot" for every other table. If the
        # excluded line printed the pre-strip count there, a cold reader restoring the db
        # would look for rows that were deliberately deleted.
        src, r = self.snapshot({"chat_session": ["我的私聊正文", "另一段正文"]})
        self.assertEqual(r["status"], "ok", r)
        line = [l for l in (self.tmp / "app" / "manifest.txt").read_text(encoding="utf-8")
                .splitlines() if l.startswith("chat_session")][0]
        cols = line.split("\t")
        self.assertEqual(cols[1], "0", cols)
        self.assertIn("2", cols[2], cols)

    def test_include_chat_keeps_bodies_and_labels_the_manifest(self):
        src = self.make_db({"chat_session": ["私聊正文"]})
        dst = self.tmp / "app"
        r = sm.db_snapshot(src, dst, include_chat=True)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["stripped"], {})
        con = sqlite3.connect(str(dst / "memory.db"))
        self.assertEqual(con.execute("SELECT count(*) FROM chat_session").fetchone()[0], 1)
        con.close()
        self.assertIn("INCLUDED-by-flag", (dst / "manifest.txt").read_text(encoding="utf-8"))

    def test_wal_and_shm_sidecars_never_reach_the_mirror(self):
        src = self.make_db({"system_config": ["a"]})
        live = sqlite3.connect(str(src))
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("INSERT INTO system_config (body) VALUES ('b')")
        live.commit()
        live.close()
        dst = self.tmp / "app"
        sm.db_snapshot(src, dst)
        self.assertEqual([p.name for p in dst.iterdir()], ["manifest.txt", "memory.db"])


    def test_snapshot_leaves_no_wal_and_invites_none(self):
        # Closing the source checkpoints its WAL, so the test above passed without ever
        # reproducing the real state: a live writer holding un-checkpointed rows -- which is
        # exactly where the freshest conversation content sits.
        src = self.make_db({"chat_session": ["我的私聊正文"]})
        live = sqlite3.connect(str(src))
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("INSERT INTO chat_session (body) VALUES ('刚打的字，还没落主库')")
        live.commit()
        try:
            dst = self.tmp / "app"
            sm.db_snapshot(src, dst)
            con = sqlite3.connect(str(dst / "memory.db"))
            try:
                mode = con.execute("PRAGMA journal_mode").fetchone()[0]
            finally:
                con.close()
            self.assertNotEqual(mode, "wal", "a WAL-mode snapshot regrows sidecars on read")
            self.assertEqual(sorted(p.name for p in dst.iterdir()),
                             ["manifest.txt", "memory.db"])
        finally:
            live.close()


class PrivateGate(Temp):
    def gate(self, remote, private, gh_rc=0, expected="agent-memory-vault"):
        vault = self.tmp / "vault"
        vault.mkdir()
        gh = (gh_rc, '{"isPrivate": %s}' % str(private).lower())
        seen = []

        def runner(cmd, cwd=None):
            seen.append(cmd)
            if cmd[:3] == ["git", "remote", "get-url"]:
                return (0, remote)
            return gh

        return sm.private_gate(vault, expected, runner), seen

    def test_public_target_repo_is_refused(self):
        (ok, why), _ = self.gate("https://github.com/me/agent-memory-vault.git", False)
        self.assertFalse(ok)
        self.assertIn("private", why.lower())

    def test_unexpected_origin_is_refused(self):
        (ok, why), _ = self.gate("https://github.com/me/some-other-repo.git", True)
        self.assertFalse(ok)
        self.assertIn("origin", why)

    def test_unusable_gh_is_refused_instead_of_assumed_private(self):
        # Fail-closed: "could not tell" must not read as "safe to push".
        (ok, why), _ = self.gate("https://github.com/me/agent-memory-vault.git", True, gh_rc=127)
        self.assertFalse(ok)

    def test_expected_private_repo_passes(self):
        (ok, why), _ = self.gate("git@github.com:me/agent-memory-vault.git", True)
        self.assertTrue(ok, why)


class MirrorRound(Temp):
    def setUp(self):
        super().setUp()
        self.user = make_root(self.tmp / "user", {"MEMORY.md": "# idx\n", "deep.md": "d\n"})
        self.proj = make_root(self.tmp / "proj", {"MEMORY.md": "# p\n"})
        self.app = self.tmp / "app" / "memory"
        make_root(self.tmp / "app", {"MEMORY.md": "# a\n"})
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        for cmd in (["init", "-q"], ["config", "user.email", "t@example.invalid"],
                    ["config", "user.name", "t"], ["config", "commit.gpgsign", "false"]):
            subprocess.run(["git", "-C", str(self.vault), *cmd], check=True)
        self.dest = self.vault / "07_qoder_raw"

    def roots(self):
        return [("user", self.user), ("projects/p1", self.proj), ("app", self.app)]

    def test_dry_run_writes_nothing(self):
        r = sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=False, push=False)
        self.assertFalse(self.dest.exists())
        self.assertIn("dry-run", r["result"])

    def test_files_land_under_the_mirror_subtree(self):
        sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=True, push=False)
        self.assertEqual((self.dest / "user" / "deep.md").read_text(encoding="utf-8"), "d\n")
        self.assertEqual((self.dest / "projects" / "p1" / "MEMORY.md").read_text(encoding="utf-8"), "# p\n")

    def test_second_round_reports_no_change(self):
        sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=True, push=False)
        r = sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=True, push=False)
        self.assertEqual(r["changed"], 0)

    def test_sidecars_present_in_the_tree_are_never_staged(self):
        # Opening the snapshot creates memory.db-wal/-shm beside it. The add is a subtree
        # pathspec, so without an exclusion the next round commits un-checkpointed rows.
        sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=True, push=False)
        db = self.dest / "app" / "db"
        db.mkdir(parents=True, exist_ok=True)
        for junk in ("memory.db-wal", "memory.db-shm"):
            (db / junk).write_bytes(b"\x00un-checkpointed chat body\x00")
        sm.mirror_round(self.vault, self.roots(), sm.MIRROR_SUBTREE, write=True, push=False)
        listed = subprocess.run(["git", "-C", str(self.vault), "ls-files"],
                                capture_output=True, text=True).stdout
        self.assertNotIn("memory.db-wal", listed)
        self.assertNotIn("memory.db-shm", listed)


class QoderApp(Temp):
    """The preset is the only thing that carries memory bodies off this machine."""

    def setUp(self):
        super().setUp()
        self.qoder = self.tmp / "qoder"
        (self.qoder / "memory").mkdir(parents=True)
        (self.qoder / "memory" / "MEMORY.md").write_text("# idx\n", encoding="utf-8")
        (self.qoder / "memories").mkdir(parents=True)
        (self.qoder / "memories" / "note.md").write_text("app body\n", encoding="utf-8")
        self.gov = self.tmp / "gov"
        (self.gov / "01_DESIGN").mkdir(parents=True)
        (self.gov / "01_DESIGN" / "readme.md").write_text("# public design\n", encoding="utf-8")
        self.vault = self.tmp / "agent-memory-vault"
        self.vault.mkdir()
        for cmd in (["init", "-q"], ["config", "user.email", "t@example.invalid"],
                    ["config", "user.name", "t"], ["config", "commit.gpgsign", "false"]):
            subprocess.run(["git", "-C", str(self.vault), *cmd], check=True)

    def gate(self, private=True):
        def runner(cmd, cwd=None):
            if cmd[:3] == ["git", "remote", "get-url"]:
                return (0, "git@github.com:me/agent-memory-vault.git")
            return (0, '{"isPrivate": %s}' % str(private).lower())
        return runner

    def sync(self, **kw):
        return sm.qoder_app(self.vault, self.gov, self.qoder, push=False, gate_runner=self.gate(), **kw)

    def test_private_gate_runs_before_any_write(self):
        def runner(cmd, cwd=None):
            if cmd[:3] == ["git", "remote", "get-url"]:
                return (0, "https://github.com/me/agent-memory-vault.git")
            return (0, '{"isPrivate": false}')
        rc = sm.qoder_app(self.vault, self.gov, self.qoder, push=False, gate_runner=runner)
        self.assertEqual(rc, 1)
        self.assertFalse((self.vault / sm.MIRROR_SUBTREE).exists())
        self.assertEqual(sm.git(self.vault, "status", "--porcelain")[1].strip(), "")

    def test_mirrors_all_layers_under_the_subtree(self):
        self.assertEqual(self.sync(), 0)
        dest = self.vault / sm.MIRROR_SUBTREE
        self.assertEqual((dest / "user" / "MEMORY.md").read_text(encoding="utf-8"), "# idx\n")
        self.assertEqual((dest / "app" / "note.md").read_text(encoding="utf-8"), "app body\n")

    def test_writes_one_commit_and_idempotent_next_round(self):
        self.sync()
        first = sm.git(self.vault, "rev-list", "--count", "HEAD")[1].strip()
        self.assertEqual(self.sync(), 0)
        self.assertEqual(sm.git(self.vault, "rev-list", "--count", "HEAD")[1].strip(), first)

    def test_dry_run_leaves_the_vault_untouched(self):
        self.assertEqual(self.sync(write=False), 0)
        self.assertFalse((self.vault / sm.MIRROR_SUBTREE).exists())

    def test_a_leak_in_the_public_repo_fails_the_round(self):
        (self.gov / "01_DESIGN" / "readme.md").write_text(
            "see C:\\Users\\me\\x.md for details\n", encoding="utf-8")
        self.assertEqual(self.sync(), 1)


class SourceSafety(unittest.TestCase):
    """Hooks run unattended: the file must be provably free of egress and of shell."""

    def test_no_network_or_shell_primitives(self):
        # git and gh are the only outbound path by design. A string scan false-positives
        # on the prose that documents the rule, so the claim is checked as syntax.
        tree = ast.parse(Path(TOOL).read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                self.assertFalse(node.value.id == "os" and node.attr in ("system", "popen", "execv"),
                                 "os level shell execution")
            elif isinstance(node, ast.Call):
                for kw in node.keywords:
                    self.assertNotEqual(kw.arg, "shell", "a call passes shell=")
        self.assertFalse(mods & {"urllib", "http", "requests", "socket", "ftplib", "telnetlib",
                                 "smtplib", "webbrowser", "socketserver"}, sorted(mods))

    def test_cli_flags_are_advertised(self):
        p = subprocess.run([sys.executable, TOOL, "--help"], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        help_text = p.stdout.decode("utf-8", "replace")
        for flag in ("qoder-app", "--check-public", "--include-chat", "--no-push", "--qoder-dir"):
            self.assertIn(flag, help_text, flag)

    def test_cp1252_stdio_does_not_kill_the_report(self):
        # A scheduled task inherits no PYTHONIOENCODING; the CJK report used to crash it.
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        p = subprocess.run([sys.executable, TOOL, "--help"], capture_output=True, env=env)
        self.assertNotIn(b"UnicodeEncodeError", p.stderr)
        self.assertEqual(p.returncode, 0)

    def test_import_under_cp1252_keeps_cjk_printable(self):
        # The guard has to live at import scope: the mirror functions also print CJK when
        # they are called in-process, where main() never ran.
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        p = subprocess.run([sys.executable, "-c",
                            "import sync_memory; print('镜像源 · 私有性闸门 · 未推送')"],
                           cwd=HERE, capture_output=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        self.assertIn("镜像源".encode("utf-8"), p.stdout)


class CLIRouting(Temp):
    """The flags have to reach the new code paths, not just the help text."""

    def setUp(self):
        super().setUp()
        self.gov = self.tmp / "gov"
        (self.gov / "01_DESIGN").mkdir(parents=True)
        self.doc = self.gov / "01_DESIGN" / "d.md"
        self.doc.write_text("# clean\n\nThe hot layer MEMORY.md holds route lines only.\n",
                            encoding="utf-8")
        self.qoder = self.tmp / "qoder"
        (self.qoder / "memory").mkdir(parents=True)
        (self.qoder / "memory" / "windows-quirks.md").write_text("body\n", encoding="utf-8")

    def check_public(self):
        return subprocess.run([sys.executable, TOOL, "--check-public", "--gov-dir", str(self.gov),
                               "--qoder-dir", str(self.qoder)], capture_output=True)

    def test_check_public_passes_a_clean_repo(self):
        p = self.check_public()
        self.assertEqual(p.returncode, 0, p.stdout.decode("utf-8", "replace"))

    def test_check_public_exits_one_and_names_the_machine_path(self):
        self.doc.write_text("run C:\\Users\\me\\x.py\n", encoding="utf-8")
        p = self.check_public()
        self.assertEqual(p.returncode, 1)
        out = p.stdout.decode("utf-8", "replace")
        self.assertIn("d.md:1", out)
        self.assertIn("机器绝对路径", out)

    def test_check_public_names_a_private_memory_file(self):
        self.doc.write_text("detail moved to windows-quirks.md\n", encoding="utf-8")
        p = self.check_public()
        self.assertEqual(p.returncode, 1)
        self.assertIn("windows-quirks.md", p.stdout.decode("utf-8", "replace"))

    def test_qoder_app_is_fail_closed_without_an_origin(self):
        # No remote means the private flag cannot even be asked; the preset must refuse
        # before touching gh, so this round needs zero network.
        vault = self.tmp / "agent-memory-vault"
        vault.mkdir()
        for cmd in (["init", "-q"], ["config", "user.email", "t@example.invalid"],
                    ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(vault), *cmd], check=True)
        p = subprocess.run([sys.executable, TOOL, "--preset", "qoder-app",
                            "--vault-dir", str(vault), "--gov-dir", str(self.gov),
                            "--qoder-dir", str(self.qoder)], capture_output=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("零写入", p.stdout.decode("utf-8", "replace"))
        self.assertFalse((vault / sm.MIRROR_SUBTREE).exists())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
r"""Qoder memory-index gate -- the hook half of the memory adapter (PROTOCOL v1.2).

SessionStart injects a short reading of the hot layers; Stop reports only what needs an
action. Both always exit 0: a gate that blocks a session gets deleted, and the loss it
warns about (entries silently refused past the 25,000-byte injection slice) is recoverable
while a refused session is not. Enforcement belongs in the report, not the exit code.

The ruler is not duplicated here. This file loads `03_TOOLS/qoder_index_check.py` from the
governance repo and reads its `--json` projection, so budget constants stay single-sourced
and a fix to the authority reaches every machine on the next sync.

Zero egress by construction: file reads, one import, no subprocess, no network module.

Usage:
  python gate.py session-start [--qoder DIR] [--repo DIR] [--cwd PATH] [json payload on stdin]
  python gate.py stop          [--qoder DIR] [--repo DIR] [--cwd PATH]
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import threading
from pathlib import Path

AUTHORITY = "qoder_index_check.py"
CONTRACT = ("Qoder 只注入 MEMORY.md 前 25,000 字节（行 ≤150 / 标题 ≤60 字符）；"
            "超出的条目是静默拒写，不是隐藏可读。")
SELF_BUDGET = 700          # chars: this hook's own SessionStart output cost context every session
STDIN_WAIT = 0.25          # s: a payload is a bonus, never a dependency
MISSING_AUTHORITY = "体检未运行"


def project_slug(cwd: str) -> str:
    """Every non-alphanumeric character becomes its own dash: paths are NOT collapsed.

    Verified against the live dirs under ~/.qoder/projects (2026-12-29). The giveaway is
    C:\\Users\\me\\.qoder\\... -> C--Users-me--qoder-... : the two chars `\\. ` become two
    dashes, so a regex that collapses runs would silently find no project layer.
    """
    return re.sub(r"[^0-9A-Za-z]", "-", str(cwd).rstrip("\\/"))


def hook_cwd(args) -> str:
    """cwd may arrive as a flag, as a JSON payload on stdin, or as the process cwd."""
    if args.cwd:
        return args.cwd
    payload = _read_stdin()
    for key in ("cwd", "workspaceDir", "project_dir", "projectPath"):
        val = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(val, str) and val.strip():
            return val.strip()
    return os.getcwd()


def _read_stdin():
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    box = {}

    def drain():
        try:
            box["raw"] = sys.stdin.read()
        except Exception:
            box["raw"] = ""

    t = threading.Thread(target=drain, daemon=True)
    t.start()
    t.join(STDIN_WAIT)
    if "raw" not in box:
        return {}
    try:
        return json.loads(box.get("raw") or "{}")
    except ValueError:
        return {}


def project_layer(qoder: Path, cwd: str):
    """This workspace's memory directory, spelled the way it actually exists on disk.

    Qoder named some layers in lowercase where the cwd starts uppercase, and on Windows a
    wrong-case lookup still succeeds -- so keeping the derived spelling yields a baseline key
    that never matches the frozen one, and already-frozen debt re-reports as new every round.
    """
    wanted = project_slug(cwd).lower()
    projects = qoder / "projects"
    if not projects.is_dir():
        return None
    for d in sorted(projects.iterdir()):
        if d.name.lower() == wanted and (d / "memory").is_dir():
            return d / "memory"
    return None


def roots_for(qoder: Path, cwd: str) -> list[tuple[str, Path]]:
    """The two layers a session can actually lose to: the user root and this workspace's."""
    roots = [("user", qoder / "memory")]
    proj = project_layer(qoder, cwd)
    if proj is not None:
        roots.append(("project:" + proj.parent.name, proj))
    return roots


def load_authority(repo: Path):
    path = Path(repo) / "03_TOOLS" / AUTHORITY
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("qoder_index_check", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(mod, roots, baseline) -> dict:
    argv = ["--baseline", str(baseline)] if baseline else []
    for _, r in roots:
        argv += ["--root", str(r)]
    argv += ["--no-stats", "--json"]
    buf = io.StringIO()
    saved, sys.argv = sys.argv, ["qoder_index_check.py"] + argv
    try:
        with contextlib.redirect_stdout(buf):
            mod.main()
    finally:
        sys.argv = saved
    for line in reversed(buf.getvalue().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {}


def fmt_root(r) -> str:
    state = " ".join(r.get("hard") or []) or "OK"
    return "%s %s / %d entries / %d shards -> %s" % (
        r["label"], f"{r['bytes']:,} B", r["entries"], r.get("shards", 0), state)


def relabel(roots, data) -> list:
    """Restore which layer is which.

    The authority derives labels from the path basename when given --root, and every layer's
    memory directory is literally named "memory", so both rows would print identically and a
    red project layer would be indistinguishable from a red user layer. Its --json roots list
    is 1:1 with the --root flags and in the same order, so zip the names back on.
    """
    rows = data.get("roots", [])
    for row, (label, _) in zip(rows, roots):
        row["label"] = label
    return rows


def session_start(roots, data, budget) -> int:
    print(f"[memory-gate] {CONTRACT}")
    print(f"[memory-gate] {AUTHORITY} --no-stats over {len(roots)} layer(s):")
    for r in data.get("roots", []):
        print("  " + fmt_root(r))
    over = [r["label"] for r in data.get("roots", []) if r.get("hard")]
    if over:
        print("[memory-gate] 热层需要瘦身：%s（收工前处理，别在新会话里重复踩）" % " ".join(over))
    return 0


def stop(roots, data, budget) -> int:
    lines = []
    for r in data.get("roots", []):
        label = r["label"]
        if "OVER-BUDGET" in (r.get("hard") or []):
            lines.append(f"  {label}: OVER-BUDGET {r['bytes']:,} B > {budget:,} B —— "
                         "超出切片的条目会被静默拒写（现在写的知识不会落盘）")
        if "MISSING" in (r.get("hard") or []):
            lines.append(f"  {label}: MISSING —— 该层没有 MEMORY.md")
        for name in r.get("dangling_names") or []:
            lines.append(f"  {label}: DANGLING {name} —— 路由指向不存在的文件，补文件或改路由")
        unreg = r.get("unregistered") or len(r.get("unregistered_names") or [])
        if unreg:
            names = " ".join(r.get("unregistered_names") or [])
            more = "" if unreg <= len(r.get("unregistered_names") or []) else \
                f" 等 {unreg} 个"
            lines.append(f"  {label}: UNREGISTERED {names}{more} —— 没有任何路由提到它；"
                         "在 MEMORY.md 加一条索引行，或由分片 ## TOC 认领")
        for tok in r.get("owing") or []:
            if tok in ("LONG-LINE", "FAT-TITLE", "UNLISTED-SHARD", "UNPAGEABLE", "FAT-TARGET"):
                lines.append(f"  {label}: {tok} 首次记录为 DEBT（python {AUTHORITY} --rebase 冻结）")
    if not lines:
        return 0
    print("[memory-gate] 记忆索引需要处理（本轮不阻断会话）：")
    print("\n".join(lines[:12]))
    if len(lines) > 12:
        print(f"  …另有 {len(lines) - 12} 条，跑 python 03_TOOLS/{AUTHORITY} 看全量")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["session-start", "stop"])
    ap.add_argument("--qoder", default=None)
    ap.add_argument("--repo", default=None, help="governance repo holding 03_TOOLS")
    ap.add_argument("--cwd", default=None)
    a = ap.parse_args()

    # The report names CJK memory files; a cp1252 console must not kill it at the moment
    # it has something to say.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    qoder = Path(a.qoder) if a.qoder else Path.home() / ".qoder"
    repo = Path(a.repo) if a.repo else Path(__file__).resolve().parent.parent
    mod = load_authority(repo)
    if mod is None:
        print(f"[memory-gate] {MISSING_AUTHORITY}：{repo / '03_TOOLS' / AUTHORITY} 不存在"
              "（公开仓未就位，索引预算无法核对）")
        return 0

    roots = roots_for(qoder, hook_cwd(a))
    present = [(l, p) for l, p in roots if p.is_dir()]
    if not present:
        return 0
    baseline = qoder / "memory" / ".index-baseline.json"
    data = check(mod, present, baseline if baseline.is_file() else None)
    relabel(present, data)
    budget = data.get("budget", mod.BUDGET)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        (session_start if a.mode == "session-start" else stop)(present, data, budget)
    text = out.getvalue()
    if a.mode == "session-start" and len(text) > SELF_BUDGET:
        keep = text.splitlines()[:2]
        text = "\n".join(keep) + f"\n[memory-gate] 明细省略（本 hook 自身限 {SELF_BUDGET} 字符）\n"
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

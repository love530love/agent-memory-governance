#!/usr/bin/env python
"""记忆治理三层同步流水线（PROTOCOL v1.1）

L1 热更新（全自动，可信边界）：
  体检闸门 → hash 去重 → 本地无远端 git 快照 → 私人仓元数据状态 commit/tag/push

L2 元数据同步（默认 dry-run，跨信任边界）：
  仅白名单字段 → 严格校验 → 预览；--apply-metadata 才写入公开仓对齐日志

L3 协议升级：只做版本差异检测，落地须人工确认（本脚本不修改热层正文）。

`--preset qoder-app`（PROTOCOL v1.2）：把 Qoder 三层记忆源全保真镜像进**私有仓**子树，
并对应用级库做在线一致快照（`Connection.backup()`）。这是本流水线唯一会搬运记忆正文
的路径，因此它只认私有仓：目标非私有、origin 不符、`gh` 不可用一律 fail-closed 零写入。

安全不变量：
  - 体检 FAIL 即阻断（fail-closed），不提交、不推送
  - 本地快照 git 必须无远端，否则拒绝
  - 私人仓与公开仓之间永不搬运正文、路径、账号、配置
  - 镜像前必过私有性门禁；会话正文默认剥离（schema 保留）
  - 无 shell=True，无令牌打印，无文件删除

用法：
  python sync_memory.py --preset workbuddy-user            # 体检 + L1 + L2 dry-run
  python sync_memory.py --preset workbuddy-user --daily-check
  python sync_memory.py --preset workbuddy-user --apply-metadata
  python sync_memory.py --preset workbuddy-user --check-protocol
  python sync_memory.py --preset workbuddy-user --dry-run-l1
  python sync_memory.py --check-public                     # 公开仓泄漏面（退出码即结论）
  python sync_memory.py --preset qoder-app --dry-run-l1    # 只报计划，零写入
  python sync_memory.py --preset qoder-app                 # 镜像 + commit + push + 回读
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

OK, WARN, BAD = "  ok  ", " warn ", " FAIL "
ALLOWED_PROTOCOL = re.compile(r"^PROTOCOL v\d+\.\d+$")
SAFE_TAG = re.compile(r"^v\d{4}\.\d{2}\.\d{2}(?:-\d+)?$")
# L2 白名单：只允许枚举状态、数字、日期、版本号；禁止任何路径 / 账号 / 令牌
WHITELIST_KEYS = (
    "protocol", "date", "hot_chars", "budget", "usage_pct",
    "health", "indexed_topics", "vault_tag",
)
BANNED_PATTERNS = (
    re.compile(r"[\\/]"), re.compile(r"@"), re.compile(r"gho_|sk-|[A-Za-z0-9]{32,}"),
    re.compile(r"[\u4e00-\u9fff]{4,}"),  # 禁止中文正文段落
)

# --- qoder-app mirror (PROTOCOL v1.2) ---
MIRROR_SUBTREE = "07_qoder_raw"
APP_LABEL = "app"
EXPECTED_VAULT_REPO = "agent-memory-vault"
# 会话正文隐私密度最高：默认只保留 schema，行内容一律剥离（--include-chat 才逐次放开）
EXCLUDED_TABLES = ("chat_session",)
# 前哨表：本机实测 0 行。一旦非 0，说明库里长出了运行噪声或凭据线索 → 跳过快照等人工裁定
SENTINEL_TABLES = ("memory_cloud_account", "memory_lock", "memory_cloud_lease",
                   "agent_trace", "task_run", "operation_log")
HOME_PATH = re.compile(r"[A-Za-z]:[\\/](?:Users|ProgramData)[\\/]|/home/[A-Za-z0-9._-]+/")
LEAK_FIXTURE = "# leak-fixture"
TOKEN_SHAPE = re.compile(r"(?:gh[pous]|github_pat|xox[bp])[-_][A-Za-z0-9]|sk-[A-Za-z0-9]{12,}"
                         r"|Bearer\s+[A-Za-z0-9._-]{16,}")
SCAN_EXT = (".md", ".py", ".json", ".yaml", ".yml", ".txt", ".sh", ".ps1", ".bat", ".toml")

# A scheduled task inherits cp1252 stdio, and this report is written in CJK: the crash
# turned the gate red for the wrong reason (rc=1, empty stdout). Import scope, because the
# mirror functions are also called in-process and have to survive the same console.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")



def run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout + p.stderr).strip()


def git(cwd: Path, *args: str) -> tuple[int, str]:
    return run(["git", *args], cwd=cwd)


def today() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d")


def short_tag() -> str:
    return "v" + dt.datetime.now().strftime("%Y.%m.%d")


def hash_members(memory: Path, notes: Path) -> str:
    h = hashlib.sha256()
    h.update(memory.read_bytes())
    for f in sorted(notes.glob("*.md")):
        h.update(f.name.encode("utf-8"))
        h.update(f.read_bytes())
    return h.hexdigest()


def health_check(health_script: Path, memory: Path, notes: Path, budget: int) -> dict:
    """调用体检脚本并解析结果；任何异常一律视为 FAIL（fail-closed）。"""
    if not health_script.exists() or not memory.exists():
        return {"health": "FAIL", "reason": "missing health script or memory file"}
    rc, out = run([sys.executable, str(health_script), "--budget", str(budget)])
    m = re.search(r"(\d+)\s+字符\s*/\s*\d+\s+字节", out)
    chars = int(m.group(1)) if m else -1
    refs = re.search(r"索引引用\s+(\d+)\s+个主题文件", out)
    indexed = int(refs.group(1)) if refs else -1
    health = "ok" if (rc == 0 and chars >= 0 and "全部健康" in out) else "FAIL"
    return {
        "health": health,
        "hot_chars": chars,
        "usage_pct": round(100.0 * chars / budget, 1) if chars >= 0 else -1,
        "budget": budget,
        "indexed_topics": indexed,
        "raw_tail": out.splitlines()[-1] if out else "",
    }


def validate_metadata(meta: dict) -> None:
    """L2 出仓前硬校验：字段白名单 + 内容白名单，任何违规即拒绝。"""
    extra = set(meta) - set(WHITELIST_KEYS)
    if extra:
        raise ValueError(f"白名单外字段被拒绝: {sorted(extra)}")
    for k, v in meta.items():
        s = str(v)
        for pat in BANNED_PATTERNS:
            if pat.search(s):
                raise ValueError(f"字段 {k} 含疑似隐私/正文内容，拒绝出仓")
    if not ALLOWED_PROTOCOL.match(str(meta["protocol"])):
        raise ValueError("protocol 字段格式不合法")
    if not SAFE_TAG.match(str(meta["vault_tag"])):
        raise ValueError("vault_tag 字段格式不合法")
    if str(meta["health"]) not in ("ok", "FAIL"):
        raise ValueError("health 字段不合法")


def l1_local_snapshot(memory: Path, notes: Path, snapshots: Path, content_hash: str) -> str:
    """归档当前热层并在本地无远端 git 提交；返回 commit 摘要。"""
    rc, remotes = git(notes, "remote", "-v")
    if rc != 0 or remotes.strip():
        raise RuntimeError("本地快照 git 存在远端，拒绝提交（防外泄）")
    snapshots.mkdir(parents=True, exist_ok=True)
    name = f"MEMORY_{today()}_{content_hash[:8]}.md"
    dst = snapshots / name
    if not dst.exists():
        dst.write_bytes(memory.read_bytes())
    rc, _ = git(notes, "add", "-A")
    if rc != 0:
        raise RuntimeError("本地快照 git add 失败")
    rc, out = git(notes, "commit", "-m", f"chore(memory): 自动快照 {today()} {content_hash[:8]}")
    return "committed" if rc == 0 else ("no-change" if "nothing to commit" in out else "ERROR")


def l1_private_sync(vault: Path, meta: dict, dry: bool) -> str:
    """仅写脱敏元数据状态到私人仓并打日期 tag；不搬运任何正文。"""
    if not vault.is_dir() or not (vault / ".git").is_dir():
        return "skipped (vault not found)"
    state = vault / "04_governance" / "sync-state.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    old = state.read_text(encoding="utf-8") if state.exists() else ""
    new = json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if old == new:
        return "no-change"
    if dry:
        return "dry-run (would update sync-state.json)"
    state.write_text(new, encoding="utf-8")
    git(vault, "add", "--", "04_governance/sync-state.json")
    rc, out = git(vault, "commit", "-m", f"chore(memory): 自动对齐 {meta['date']}")
    if rc != 0 and "nothing to commit" not in out:
        return "commit-error"
    # tag 只用于协议/治理里程碑（人工打），自动对齐不打 tag，避免 tag 泛滥
    rc, out = git(vault, "push")
    if rc != 0:
        return "push-failed (marked for retry)"
    return "pushed (no new tag)"


def l2_metadata(governance: Path, meta: dict, apply: bool) -> str:
    """跨边界仅输出白名单元数据；默认 dry-run。"""
    validate_metadata(meta)
    line = "| {protocol} | `{vault_tag}` | {date} | hot={hot_chars}/{budget} ({usage_pct}%) health={health} topics={indexed_topics} |".format(**meta)
    if apply:
        log = governance / "02_COORDINATION" / "alignment-log.md"
        if not log.exists():
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("# 脱敏对齐日志（仅元数据，自动写入）\n\n"
                           "| PROTOCOL | 私人仓 tag | 日期 | 指标 |\n|---|---|---|---|\n",
                           encoding="utf-8")
        if line not in log.read_text(encoding="utf-8"):
            with log.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            git(governance, "add", "--", "02_COORDINATION/alignment-log.md")
            rc, out = git(governance, "commit", "-m", f"chore(alignment): {meta['date']}")
            if rc == 0:
                git(governance, "push")
                return "applied & pushed"
            if "nothing to commit" in out:
                return "no-change"
            return "commit-error"
        return "no-change (already aligned)"
    return "DRY-RUN (未写入公开仓)：\n  " + line


def check_protocol(governance: Path, vault: Path) -> str:
    """L3 差异检测：只报告，不改任何文件。"""
    pub = governance / "00_PROTOCOL.md"
    pri = vault / "04_governance" / "memory-contract.md"
    if not (pub.exists() and pri.exists()):
        return "skipped (file missing)"
    p = re.search(r"PROTOCOL v\d+\.\d+", pub.read_text(encoding="utf-8"))
    v = re.search(r"PROTOCOL v\d+\.\d+", pri.read_text(encoding="utf-8"))
    if not (p and v):
        return "unknown (version not declared)"
    return ("aligned" if p.group(0) == v.group(0)
            else f"MISMATCH: public={p.group(0)} private={v.group(0)} (需人工确认后落地)")


def qoder_roots(qoder: Path | None = None) -> list[tuple[str, Path]]:
    """The three Qoder memory sources the mirror must cover, in stable order."""
    qoder = qoder or Path.home() / ".qoder"
    roots = []
    if (qoder / "memory").is_dir():
        roots.append(("user", qoder / "memory"))
    proj = qoder / "projects"
    if proj.is_dir():
        for d in sorted(p for p in proj.iterdir() if p.is_dir()):
            m = d / "memory"
            if m.is_dir():
                roots.append((f"projects/{d.name}", m))
    if (qoder / "memories").is_dir():
        roots.append((APP_LABEL, qoder / "memories"))
    return roots


def scan_public(gov_dir: Path, names) -> list[str]:
    """公开仓泄漏面：机器绝对路径、本机记忆件名、token 形状。返回 file:line: 原因。

    这条闸门存在的理由是真实事故：一次性把本机记忆件名和逐根字节数写进了公开仓
    CHANGELOG 并推送。文档纪律挡不住，机检才挡得住。

    闸门自己的测试必须能写出假的用户路径，否则这条规则无法被测。`# leak-fixture`
    是唯一的豁免，且只在 `03_TOOLS/test_*.py` 里生效——正文与文档没有豁免权。
    """
    hits: list[str] = []
    tracked = set()
    rc, out = run(["git", "-C", str(gov_dir), "ls-files"], cwd=None)
    if rc == 0:
        tracked = {l for l in out.splitlines() if l.strip()}
    files = [gov_dir / t for t in sorted(tracked)] if tracked else [
        p for p in gov_dir.rglob("*") if p.is_file() and ".git" not in p.parts]
    names = {n for n in names if n != "MEMORY.md"}
    for f in files:
        if f.suffix.lower() not in SCAN_EXT:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = f.relative_to(gov_dir).as_posix()
        fixture = rel.startswith("03_TOOLS/test_")
        for i, line in enumerate(text.splitlines(), 1):
            if fixture and LEAK_FIXTURE in line:
                continue
            if HOME_PATH.search(line):
                hits.append(f"{rel}:{i}: 机器绝对路径")
            elif TOKEN_SHAPE.search(line):
                hits.append(f"{rel}:{i}: 疑似令牌形状")
            else:
                leaked = [n for n in names if n in line]
                if leaked:
                    hits.append(f"{rel}:{i}: 本机记忆件名 {' '.join(sorted(leaked))}")
    return hits


def mirror_tree(src: Path, dst: Path, write: bool = True) -> dict:
    """逐字节复制 src 下所有 *.md（保相对路径）。只增改、绝不删除。"""
    r = {"copied": 0, "same": 0, "stale": [], "missing": ""}
    if not src.is_dir():
        r["missing"] = str(src)
        return r
    rels = sorted(p.relative_to(src).as_posix() for p in src.rglob("*.md") if p.is_file())
    for rel in rels:
        data = (src / rel).read_bytes()
        target = dst / rel
        if target.exists() and target.read_bytes() == data:
            r["same"] += 1
            continue
        r["copied"] += 1
        if write:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    if dst.is_dir():
        have = {p.relative_to(dst).as_posix() for p in dst.rglob("*.md")}
        r["stale"] = sorted(have - set(rels))
    return r


def _table_rows(con: sqlite3.Connection, name: str) -> int | None:
    """vec0 虚表在本机 stdlib 下不可查询（no such module），None 即"数不清"而非 0。"""
    try:
        return con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
    except sqlite3.Error:
        return None


def db_snapshot(src_db: Path, dst_dir: Path, include_chat: bool = False) -> dict:
    """在线一致快照 → 剥离会话正文 → 完整性校验 → 落盘 + manifest。

    只读打开活库（-wal/-shm 绝不复制），用 backup API 取一致副本；整库 .dump 不可行，
    因为 3 张 vec0 虚表在本机 stdlib 报 no such module。
    """
    out = {"status": "SKIPPED", "reason": "", "tables": 0, "stripped": {}, "sentinels": {}}
    if not src_db.exists():
        out["status"] = "absent"
        out["reason"] = "no db file"
        return out
    tmp = dst_dir / ".snapshot.tmp.db"
    src = dst = None
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(f"file:{Path(src_db).as_posix()}?mode=ro", uri=True)
        dst = sqlite3.connect(str(tmp))
        src.backup(dst)
    except sqlite3.Error as e:
        out["reason"] = f"backup failed: {e}"
        _close(src, dst)
        if tmp.exists():
            tmp.unlink()
        return out
    names = [n for (n,) in dst.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    counts = {n: _table_rows(dst, n) for n in names}
    armed = [n for n in SENTINEL_TABLES if counts.get(n)]
    if armed:
        out["reason"] = "前哨表非 0 行，跳过快照等人工裁定: " + " ".join(
            f"{n}={counts[n]}" for n in armed)
        out["sentinels"] = {n: counts[n] for n in armed}
        _close(src, dst)
        tmp.unlink()
        return out
    for t in EXCLUDED_TABLES:
        if t in counts and not include_chat:
            try:
                dst.execute(f'DELETE FROM "{t}"')
                out["stripped"][t] = counts[t]
                dst.commit()
            except sqlite3.Error as e:
                out["reason"] = f"strip {t} failed: {e}"
                _close(src, dst)
                tmp.unlink()
                return out
    ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        out["reason"] = f"integrity_check={ok}"
        _close(src, dst)
        tmp.unlink()
        return out
    # The backup inherits the live db's WAL mode, which leaves a sidecar holding rows that
    # never made it into memory.db -- including chat bodies the strip above just deleted from
    # the main file. Checkpointing into the db and dropping WAL mode is the only way the
    # shipped artifact cannot regrow one on the next open.
    dst.commit()
    dst.execute("PRAGMA journal_mode=DELETE")
    dst.commit()
    _close(src, dst)
    for suffix in ("-wal", "-shm"):
        Path(str(tmp) + suffix).unlink(missing_ok=True)
    lines = [f"# qoder-app sqlite snapshot · tables {len(names)}",
             "# table<TAB>rows in snapshot<TAB>disposition"]
    for n in names:
        if n in out["stripped"]:
            lines.append(f"{n}\t0\tEXCLUDED ({out['stripped'][n]} rows deleted, schema kept)")
        elif counts[n] is None:
            lines.append(f"{n}\t-\tVIRTUAL-unreadable")
        elif include_chat and n in EXCLUDED_TABLES:
            lines.append(f"{n}\t{counts[n]}\tINCLUDED-by-flag")
        else:
            lines.append(f"{n}\t{counts[n]}\tOK")
    body = "\n".join(lines) + "\n"
    os.replace(tmp, dst_dir / "memory.db")
    manifest = dst_dir / "manifest.txt"
    if not manifest.exists() or manifest.read_text(encoding="utf-8") != body:
        manifest.write_text(body, encoding="utf-8")
    out.update(status="ok", tables=len(names), rows=sum(c for c in counts.values() if c),
               integrity=ok)
    return out


def _close(*cons) -> None:
    for c in cons:
        if c is not None:
            c.close()


def repo_from_url(url: str) -> str:
    tail = url.strip().rstrip("/")
    tail = re.sub(r"^[a-z+]+://", "", tail)
    tail = re.sub(r"^[^/@]+@", "", tail)
    tail = tail.replace(":", "/", 1) if "@" not in tail and ":" in tail.split("/")[0] else tail
    return re.sub(r"\.git$", "", tail).strip("/")


def private_gate(vault: Path, expected: str, runner=None) -> tuple[bool, str]:
    """镜像是唯一搬运正文的路径，私有性是唯一防线 —— 证明不了就当不通过。"""
    runner = runner or run
    rc, url = runner(["git", "remote", "get-url", "origin"], cwd=vault)
    if rc != 0 or not (url or "").strip():
        return False, f"origin unreadable ({url or 'no remote configured'})"
    if expected.lower() not in url.lower():
        return False, f"origin {url} does not match expected repo {expected}"
    rc, out = runner(["gh", "repo", "view", repo_from_url(url), "--json", "isPrivate"], cwd=vault)
    if rc != 0:
        return False, "gh 不可用/查询失败：无法证明目标是私有仓（fail-closed，零写入）"
    if not re.search(r'"isPrivate"\s*:\s*true', out, re.I):
        return False, f"{repo_from_url(url)} isPrivate != true"
    return True, url


def mirror_round(vault: Path, roots, subtree: str = MIRROR_SUBTREE, db_src: Path | None = None,
                 write: bool = True, push: bool = True, include_chat: bool = False) -> dict:
    """三层镜像 + 库快照 + 一次提交 + 可选推送 + 回读；幂等（无变更即不提交）。"""
    dest = vault / subtree
    s = {"copied": 0, "same": 0, "stale": [], "db": "absent", "changed": 0,
         "result": "", "commit": "not-attempted", "readback": ""}
    for label, src in roots:
        r = mirror_tree(Path(src), dest / label, write=write)
        s["copied"] += r["copied"]
        s["same"] += r["same"]
        s["stale"] += [(label, f) for f in r["stale"]]
    if db_src and Path(db_src).exists():
        d = db_snapshot(Path(db_src), dest / APP_LABEL / "db", include_chat=include_chat)
        s["db"] = d["status"]
        s["db_detail"] = d
        if d["status"] == "SKIPPED":
            s["db_reason"] = d["reason"]
    elif db_src:
        s["db_reason"] = "no db file"
    s["changed"] = s["copied"]
    if not write:
        s["result"] = f"dry-run (would copy {s['copied']} files under {subtree})"
        return s
    git(vault, "add", "--", subtree,
        ":(exclude)*.db-wal", ":(exclude)*.db-shm", ":(exclude)*.tmp.db")
    rc, out = git(vault, "commit", "-m",
                  f"chore(qoder-mirror): {today()} {s['copied']} files db={s['db']}")
    if rc == 0:
        s["commit"] = "committed"
    elif "nothing to commit" in out or "nothing added" in out:
        s["commit"] = "no-change"
    else:
        s["commit"] = "commit-error: " + out.splitlines()[-1] if out else "commit-error"
    if push and s["commit"] == "committed":
        rc, out = git(vault, "push")
        s["result"] = "pushed" if rc == 0 else "push-failed: " + out[-200:]
    else:
        s["result"] = s["commit"]
    if not push:
        s["readback"] = "n/a (push disabled)"
    else:
        rc, out = git(vault, "log", "--branches", "--not", "--remotes", "--oneline")
        if rc != 0:
            s["readback"] = "skipped (no remote-tracking refs)"
        else:
            n = len([l for l in out.splitlines() if l.strip()])
            s["readback"] = "clean" if n == 0 else f"{n} UNPUSHED"
    return s


def local_memory_names(roots) -> list[str]:
    """本机记忆件名集合：公开仓闸门用它反查「有没有把私有文件名写进公开文档」。"""
    names = set()
    for _, src in roots:
        names.update(p.name for p in Path(src).rglob("*.md"))
    return sorted(names)


def public_check(gov: Path, roots) -> int:
    hits = scan_public(Path(gov), local_memory_names(roots))
    if hits:
        print(f"{BAD} 公开仓泄漏面 {len(hits)} 处（{gov.name}）：")
        for h in hits[:40]:
            print("  ", h)
        if len(hits) > 40:
            print(f"   …另有 {len(hits) - 40} 处")
        return 1
    print(f"{OK} 公开仓零泄漏面：{gov.name}")
    return 0


def qoder_app(vault: Path, gov: Path, qoder: Path | None = None, write: bool = True,
              push: bool = True, include_chat: bool = False, gate_runner=None) -> int:
    """三源全保真镜像 + 库快照进私有仓。私有性证明先于任何写入。"""
    roots = qoder_roots(qoder)
    if not roots:
        print(f"{BAD} 未发现任何 Qoder 记忆源（{qoder or Path.home() / '.qoder'}）")
        return 1
    ok, why = private_gate(Path(vault), EXPECTED_VAULT_REPO, gate_runner)
    if not ok:
        print(f"{BAD} 私有性闸门未通过，零写入：{why}")
        return 1
    app = dict(roots).get(APP_LABEL)
    db = Path(app) / "db" / "memory.db" if app else None
    print(f"镜像源 {len(roots)} 个 · 目标 {vault / MIRROR_SUBTREE} · origin {why}")
    s = mirror_round(Path(vault), roots, MIRROR_SUBTREE, db, write=write,
                     push=push, include_chat=include_chat)
    if not write:
        print(f"{WARN} {s['result']}")
        return 0
    mark = OK if s["result"] in ("committed", "no-change", "pushed") else BAD
    print(f"{mark} 镜像: copied={s['copied']} same={s['same']} db={s['db']} "
          f"commit={s['commit']} result={s['result']} 回读={s['readback']}")
    if s.get("db_reason"):
        print(f"{WARN} 库快照: {s['db_reason']}")
    if s["stale"]:
        print(f"{WARN} 上游已删但镜像保留（不自动删除，等人工裁定）: {len(s['stale'])} 个")
        for label, f in s["stale"][:10]:
            print(f"   {label}/{f}")
    rc = public_check(gov, roots)
    unpushed = s["readback"].endswith("UNPUSHED")
    bad = s["commit"].startswith("commit-error") or s["result"].startswith("push-failed") or unpushed
    if unpushed:
        print(f"{BAD} 回读有未推送提交：{s['readback']}")
    return 1 if bad or rc else 0


def main() -> int:
    ap = argparse.ArgumentParser()

    ap.add_argument("--preset", choices=["workbuddy-user", "qoder-app"], default="workbuddy-user")
    ap.add_argument("--budget", type=int, default=4000)
    ap.add_argument("--dry-run-l1", action="store_true", help="L1 只预览不提交不推送")
    ap.add_argument("--apply-metadata", action="store_true", help="允许 L2 写入公开仓（默认 dry-run）")
    ap.add_argument("--daily-check", action="store_true", help="每日兜底模式（同默认，显式标记）")
    ap.add_argument("--check-protocol", action="store_true", help="只检测协议版本差异")
    ap.add_argument("--check-public", action="store_true",
                    help="只扫公开仓泄漏面（机器路径 / 本机记忆件名 / 令牌形状），零写入")
    ap.add_argument("--gov-dir", help="公开仓目录（默认 ~/.workbuddy/agent-memory-governance）")
    ap.add_argument("--vault-dir", help="私人仓目录（默认 ~/.workbuddy/agent-memory-vault）")
    ap.add_argument("--qoder-dir", help="Qoder 根目录（默认 ~/.qoder）")
    ap.add_argument("--include-chat", action="store_true",
                    help="库快照保留 chat_session 正文（默认剥离）")
    ap.add_argument("--no-push", action="store_true", help="qoder-app：只落盘提交，不推送")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()

    wb = Path.home() / ".workbuddy"
    memory = wb / "MEMORY.md"
    notes = wb / "notes"
    health_script = notes / "memory_health.py"
    snapshots = notes / "snapshots"
    vault = Path(a.vault_dir) if a.vault_dir else wb / "agent-memory-vault"
    governance = Path(a.gov_dir) if a.gov_dir else wb / "agent-memory-governance"
    qoder = Path(a.qoder_dir) if a.qoder_dir else None

    if a.check_public:
        return public_check(governance, qoder_roots(qoder))

    if a.preset == "qoder-app":
        return qoder_app(vault, governance, qoder, write=not a.dry_run_l1,
                         push=not a.no_push, include_chat=a.include_chat)

    if a.check_protocol:
        print("L3 协议差异:", check_protocol(governance, vault))
        return 0

    h = health_check(health_script, memory, notes, a.budget)
    print("=" * 68)
    print(f"记忆同步流水线 · {today()} · {'每日兜底' if a.daily_check else '手动触发'}")
    print("=" * 68)
    print(f"{BAD if h['health']=='FAIL' else OK} 体检闸门: {h['health']} · "
          f"{h['hot_chars']} 字符 / {h['budget']} ({h['usage_pct']}%) · 索引 {h['indexed_topics']}")
    if h["health"] != "ok":
        print("⛔ FAIL-CLOSED：体检未通过，阻断一切提交与推送。请先外迁长条款。")
        print(h["raw_tail"])
        return 1

    content_hash = hash_members(memory, notes)
    state_file = snapshots / ".sync_hash.json"
    prev = {}
    if state_file.exists():
        try:
            prev = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    # 从公开仓读取当前协议版本
    pver = "PROTOCOL v1.0"
    pm = re.search(r"PROTOCOL v\d+\.\d+", (governance / "00_PROTOCOL.md").read_text(encoding="utf-8"))
    if pm:
        pver = pm.group(0)

    _, tag_out = git(vault, "tag", "-l", "v*")
    tags = sorted(t.strip() for t in tag_out.splitlines() if t.strip())
    actual_vault_tag = tags[-1] if tags else short_tag()

    # 复合状态键：正文 hash + 协议版本 + 对齐 tag（协议升级也能触发元数据刷新）
    reasons = []
    if content_hash != prev.get("hash"):
        reasons.append("内容变更")
    if pver != prev.get("protocol"):
        reasons.append("协议升级")
    if actual_vault_tag != prev.get("vault_tag"):
        reasons.append("tag 变更")
    changed = bool(reasons)
    print(f"{OK if changed else WARN} 状态键: {content_hash[:12]} / {pver} / {actual_vault_tag} "
          f"({'、'.join(reasons) if reasons else '无变更，跳过 L1'})")

    meta = {
        "protocol": pver,
        "date": today(),
        "hot_chars": h["hot_chars"],
        "budget": h["budget"],
        "usage_pct": h["usage_pct"],
        "health": h["health"],
        "indexed_topics": h["indexed_topics"],
        "vault_tag": actual_vault_tag,
    }

    if changed and not a.dry_run_l1:
        print(f"{OK} L1 本地快照:", l1_local_snapshot(memory, notes, snapshots, content_hash))
        print(f"{OK} L1 私人仓元数据:", l1_private_sync(vault, meta, dry=False))
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(
            {"hash": content_hash, "protocol": pver, "vault_tag": actual_vault_tag, "date": today()},
            indent=2, ensure_ascii=False), encoding="utf-8")
    elif a.dry_run_l1:
        print("L1 DRY-RUN：跳过快照与推送")
    else:
        print("L1 无变更，跳过")

    print("L2 元数据出仓:", l2_metadata(governance, meta, apply=a.apply_metadata))
    print("L3 协议差异:", check_protocol(governance, vault))
    print("=" * 68)
    if a.json:
        print(json.dumps({**meta, "changed": changed, "hash": content_hash[:12]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

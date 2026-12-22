#!/usr/bin/env python
"""记忆治理三层同步流水线（PROTOCOL v1.1）

L1 热更新（全自动，可信边界）：
  体检闸门 → hash 去重 → 本地无远端 git 快照 → 私人仓元数据状态 commit/tag/push

L2 元数据同步（默认 dry-run，跨信任边界）：
  仅白名单字段 → 严格校验 → 预览；--apply-metadata 才写入公开仓对齐日志

L3 协议升级：只做版本差异检测，落地须人工确认（本脚本不修改热层正文）。

安全不变量：
  - 体检 FAIL 即阻断（fail-closed），不提交、不推送
  - 本地快照 git 必须无远端，否则拒绝
  - 私人仓与公开仓之间永不搬运正文、路径、账号、配置
  - 无 shell=True，无令牌打印，无文件删除

用法：
  python sync_memory.py --preset workbuddy-user            # 体检 + L1 + L2 dry-run
  python sync_memory.py --preset workbuddy-user --daily-check
  python sync_memory.py --preset workbuddy-user --apply-metadata
  python sync_memory.py --preset workbuddy-user --check-protocol
  python sync_memory.py --preset workbuddy-user --dry-run-l1
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", choices=["workbuddy-user"], default="workbuddy-user")
    ap.add_argument("--budget", type=int, default=4000)
    ap.add_argument("--dry-run-l1", action="store_true", help="L1 只预览不提交不推送")
    ap.add_argument("--apply-metadata", action="store_true", help="允许 L2 写入公开仓（默认 dry-run）")
    ap.add_argument("--daily-check", action="store_true", help="每日兜底模式（同默认，显式标记）")
    ap.add_argument("--check-protocol", action="store_true", help="只检测协议版本差异")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()

    wb = Path.home() / ".workbuddy"
    memory = wb / "MEMORY.md"
    notes = wb / "notes"
    health_script = notes / "memory_health.py"
    snapshots = notes / "snapshots"
    vault = wb / "agent-memory-vault"
    governance = wb / "agent-memory-governance"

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

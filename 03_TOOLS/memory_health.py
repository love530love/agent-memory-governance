#!/usr/bin/env python
"""通用记忆体检 —— 防止自动注入文件超预算被静默截断。

检查
  1. 热层字符数 vs 预算（默认 4000；按字符数，不是字节数）
  2. 索引里引用的子记忆是否断链
  3. 子记忆目录是否有孤儿文件（未被热层引用）
  4. 只读缓存目录里是否被误放主题文件

用法
  python memory_health.py --memory <path> --notes <dir> --budget 4000
  python memory_health.py --preset workbuddy-user        # 常见默认路径
"""
from __future__ import annotations

import argparse
import os
import re
import sys

OK, WARN, BAD = "  ok  ", " warn ", " FAIL "


def sections(text: str) -> list[tuple[str, int]]:
    out, cur, buf = [], None, []
    for line in text.splitlines():
        if re.match(r"^#{1,3} ", line):
            if cur is not None:
                out.append((cur, len("\n".join(buf))))
            cur, buf = line.strip(), [line]
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, len("\n".join(buf))))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--memory", help="热层 MEMORY.md 路径")
    ap.add_argument("--notes", help="子记忆目录（顶层 *.md）")
    ap.add_argument("--cache", help="只读缓存目录（可选，检查误放）")
    ap.add_argument("--budget", type=int, default=4000)
    ap.add_argument("--preset", choices=["workbuddy-user"], help="常用默认路径")
    a = ap.parse_args()

    if a.preset == "workbuddy-user":
        wb = os.path.join(os.path.expanduser("~"), ".workbuddy")
        a.memory = a.memory or os.path.join(wb, "MEMORY.md")
        a.notes = a.notes or os.path.join(wb, "notes")
        a.cache = a.cache or os.path.join(wb, "memory")

    if not a.memory or not os.path.exists(a.memory):
        print(f"{BAD} 找不到热层文件：{a.memory}")
        return 1

    bad = False
    text = open(a.memory, encoding="utf-8").read()
    n, b = len(text), len(text.encode("utf-8"))
    print("=" * 68)
    print("记忆体检（字符数为准）")
    print("=" * 68)
    tag = OK if n <= a.budget else BAD
    if n > a.budget:
        bad = True
    print(f"{tag} 热层  {n} 字符 / {b} 字节 (预算 {a.budget}, 用了 {100.0*n/a.budget:.0f}%)")
    if n > a.budget:
        print("       ⚠️ 超预算会被静默截断！最大章节：")
        for head, cnt in sorted(sections(text), key=lambda x: -x[1])[:5]:
            print(f"         {cnt:>5} 字符  {head[:56]}")
        print("       ⇒ 外迁长复盘到子记忆，或把操作流程升格为 skill。")

    if a.notes and os.path.isdir(a.notes):
        refs = set(re.findall(r"(?:notes|topics)/([A-Za-z0-9_\-]+\.md)", text))
        have = {f for f in os.listdir(a.notes) if f.endswith(".md")}
        missing, orphan = sorted(refs - have), sorted(have - refs)
        print(f"{BAD} 索引断链: {missing}" if missing
              else f"{OK} 索引引用 {len(refs)} 个主题文件，全部存在")
        bad = bad or bool(missing)
        if orphan:
            print(f"{WARN} 孤儿主题文件（未被索引引用）: {orphan}")

    if a.cache and os.path.isdir(a.cache):
        stray = [f for f in os.listdir(a.cache)
                 if f.endswith(".md") and f.startswith(("notes", "topic"))]
        if stray:
            print(f"{WARN} 只读缓存目录里疑似放了主题文件 {stray}")

    print("=" * 68)
    print("发现问题，见上面 FAIL 项。" if bad else "全部健康。")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

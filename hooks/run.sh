#!/usr/bin/env bash
# Hook entry point. The manifest gets one shell command; this owns the interpreter choice and
# the promise that the client never sees a non-zero exit, which is the only way a gate like
# this survives contact with a real session.
set -u
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mode=${1:-session-start}

for py in python python3 py; do
  command -v "$py" >/dev/null 2>&1 || continue
  if out=$("$py" "$dir/gate.py" "$mode" 2>/dev/null); then
    [ -n "$out" ] && printf '%s\n' "$out"
  else
    printf '[memory-gate] 体检未运行：%s 执行 gate.py 失败（不是索引干净）\n' "$py"
  fi
  exit 0
done

printf '[memory-gate] 体检未运行：PATH 上没有 python（不是索引干净）\n'
exit 0

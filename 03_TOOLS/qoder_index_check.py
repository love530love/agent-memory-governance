#!/usr/bin/env python3
r"""Qoder memory-index authority -- the only ruler whose budget unit matches the platform.

Qoder injects MEMORY.md and nothing else, truncated to the FIRST 25,000 BYTES
(app.asar: cu="MEMORY.md", w0=25e3). Past that slice nothing is hidden-but-readable: new
entries are refused and never land, so the index silently stops accepting knowledge.
Line and title limits are measured in CHARACTERS (150 / 60), which is exactly why a
CJK-heavy index looks fine by chars while already losing entries by bytes.
The budget byte count is the file's raw on-disk size: text-mode reads turn CRLF into LF and
hide one byte per line, which understates usage -- the wrong direction for a budget gauge.
The character limits go the other way: they describe the line's content, so a CRLF layer has
its CR stripped before measuring. Counting it would turn an exactly-150 line into fake debt.

Canonical index line: "- [title](file.md) — gist", title <=60 chars, whole line <=150.

Reachability is 2 hops: MEMORY.md names a shard, the shard names its detail files. A file
no route names cannot be found by any future session -- and hop 2 only works if the shard
itself is named by the hot layer, because an unnamed shard is never read.

Two classes of finding, deliberately different:
  hard    OVER-BUDGET, DANGLING, REACH-BREAK, MISSING -- always block (exit 1).
  ratchet LONG-LINE, FAT-TITLE, MALFORMED, PARTIALLY-INJECTED, UNLISTED-SHARD,
          UNPAGEABLE, FAT-TARGET, UNREGISTERED -- reported as DEBT, and only block when
          WORSE than the frozen baseline. Legacy debt that blocks every round gets the
          gate ignored, which is worse than no gate.

Usage:
  python qoder_index_check.py                              # discover every Qoder hot layer
  python qoder_index_check.py --root <dir> --json          # one root, machine-readable
  python qoder_index_check.py --root <dir> --no-stats      # fast path for hooks
  python qoder_index_check.py --baseline f --rebase        # human gate: freeze the ratchet
  python qoder_index_check.py --check-reach <snapshot.md>  # prove an old index still lands

Exit 0 = healthy or frozen debt, 1 = needs action. Read-only unless --rebase.
"""
import argparse
import json
import os
import re
import sys
import time

BUDGET = 25_000
LINE_LIMIT = 150
TITLE_LIMIT = 60
TARGET_LINE_LIMIT = 10_000  # target_file_limit in the same constants block
SHARD_LINE_CAP = 900        # targets are Read by line range; a giant line is unpageable
SKIP_BYTE_CAP = 900         # a >900-char line needs at least 900 bytes; below that, skip
SKIP_LINE_BYTES = 2_000     # 10,000 lines need >=2 bytes each; below that, skip

# A bracket inside a title ("pmon SM=[3]") is data, not the delimiter: non-greedy + line anchor.
LINE = re.compile(r"^- \[(.*?)\]\(([^)]+)\)", re.M)
TOKEN = re.compile(r"[\w\-.]+\.md")  # \w covers CJK in Python's re, so names need no ascii set
HARD = ("OVER-BUDGET", "DANGLING", "REACH-BREAK", "MISSING")
# token -> the metrics dict key that produced it
RATCHET = (("LONG-LINE", "long_lines"), ("FAT-TITLE", "fat_titles"),
           ("MALFORMED", "malformed"), ("PARTIALLY-INJECTED", "hidden"),
           ("UNLISTED-SHARD", "unlisted_shards"), ("UNPAGEABLE", "unpageable"),
           ("FAT-TARGET", "fat_targets"), ("UNREGISTERED", "unregistered"))


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def line_stats(text):
    """(line count, longest line) from one decode."""
    lines = text.split("\n")
    return len(lines) - 1, max(map(len, lines), default=0)


def resolve(root, target):
    if "://" in target:
        return None
    return target if os.path.isabs(target) else os.path.join(root, target)


def discover():
    """Every hot layer Qoder can inject: the user root plus one per bound project."""
    base = os.path.join(os.path.expanduser("~"), ".qoder")
    roots = [("user", os.path.join(base, "memory"))]
    proj = os.path.join(base, "projects")
    if os.path.isdir(proj):
        for d in sorted(os.listdir(proj)):
            m = os.path.join(proj, d, "memory")
            if os.path.isfile(os.path.join(m, "MEMORY.md")):
                roots.append(("project:" + d, m))
    if os.path.isfile(os.path.join(base, "memories", "MEMORY.md")):
        roots.append(("app", os.path.join(base, "memories")))
    return roots


def check_root(root, reach=None, stats=True):
    """Return one root's metrics. `verdicts` holds every blocking token; debt is decided
    against the baseline in main(), because 'newer is worse' needs frozen expectations."""
    hot_path = os.path.join(root, "MEMORY.md")
    r = {"root": os.path.abspath(root), "hot": hot_path, "verdicts": [], "detail": []}
    r["entries"] = r["bytes"] = r["lines"] = 0
    r["long_lines"] = r["fat_titles"] = r["malformed"] = r["hidden"] = 0
    r["dangling"] = r["unlisted_shards"] = r["unregistered"] = r["shards"] = 0
    r["unpageable"] = r["fat_targets"] = 0
    r["dangling_names"] = r["unlisted_names"] = r["unregistered_names"] = []
    r["reach_checked"] = r["reach_broken"] = None
    if not os.path.isfile(hot_path):
        r["verdicts"].append("MISSING")
        r["detail"].append("no MEMORY.md in " + root)
        if stats:
            r["unpageable"] = r["fat_targets"] = None
        return r

    raw = read_bytes(hot_path)
    hot = raw.decode("utf-8", "replace")
    lines = hot.split("\n")
    idx = [l[:-1] if l.endswith("\r") else l for l in lines if l.startswith("- [")]
    parsed = [(l, LINE.match(l)) for l in idx]
    r["bytes"] = len(raw)
    r["lines"] = len(lines)
    r["entries"] = len(idx)
    r["long_lines"] = sum(1 for l in idx if len(l) > LINE_LIMIT)
    r["fat_titles"] = sum(1 for _, m in parsed if m and len(m.group(1)) > TITLE_LIMIT)
    r["malformed"] = sum(1 for _, m in parsed if m is None)

    used = injected = 0
    line_bytes = [len(b) for b in raw.splitlines(keepends=True)]
    for i, l in enumerate(lines):
        used += line_bytes[i] if i < len(line_bytes) else 0
        if used > BUDGET:
            break
        if l.startswith("- ["):
            injected += 1
    r["hidden"] = len(idx) - injected

    missing = sorted({m.group(2) for _, m in parsed if m
                      and (lambda p: p and not os.path.exists(p))(resolve(root, m.group(2)))})
    r["dangling"] = len(missing)
    r["dangling_names"] = missing[:6]

    mds = sorted(f for f in os.listdir(root) if f.endswith(".md"))
    shards = [f for f in mds if f.startswith("MEMORY-")]
    r["shards"] = len(shards)
    unlisted = [f for f in shards if f not in hot]
    r["unlisted_shards"] = len(unlisted)
    r["unlisted_names"] = unlisted
    reachable = set(TOKEN.findall(hot))
    for f in shards:
        if f not in unlisted:
            reachable |= set(TOKEN.findall(read_text(os.path.join(root, f))))
    others = [f for f in mds if f != "MEMORY.md" and f not in reachable]
    r["unregistered"] = len(others)
    r["unregistered_names"] = others[:6]

    if stats:
        unpageable, fat = [], []
        for f in mds:
            if f == "MEMORY.md":
                continue
            p = os.path.join(root, f)
            size = os.path.getsize(p)
            if size < SKIP_BYTE_CAP and size < SKIP_LINE_BYTES:
                continue
            n, longest = line_stats(read_text(p))
            if longest > SHARD_LINE_CAP:
                unpageable.append(f)
            if n > TARGET_LINE_LIMIT:
                fat.append(f)
        r["unpageable"] = len(unpageable)
        r["fat_targets"] = len(fat)
        r["unpageable_names"] = unpageable[:6]
        r["fat_target_names"] = fat[:6]
    else:
        r["unpageable"] = r["fat_targets"] = None

    if r["bytes"] > BUDGET:
        r["verdicts"].append("OVER-BUDGET")
        r["detail"].append("%d B > %d B injection slice" % (r["bytes"], BUDGET))
    if r["dangling"]:
        r["verdicts"].append("DANGLING")
    if reach is not None:
        broken = [t for t in reach
                  if not os.path.basename(t) in reachable
                  or not os.path.exists(resolve(root, t) or "")]
        r["reach_checked"] = len(reach)
        r["reach_broken"] = len(broken)
        if broken:
            r["verdicts"].append("REACH-BREAK")
            r["detail"].extend("route lost since snapshot: " + t for t in broken[:6])
    return r


def report(label, r):
    print("[%s] %s" % (label, r["hot"]))
    print("  index          %7d B / %d lines  (%.0f%% of the %d B injection slice)"
          % (r["bytes"], r["lines"], 100.0 * r["bytes"] / BUDGET, BUDGET))
    print("  entries        %7d   injected %d   hidden by the slice %d"
          % (r["entries"], r["entries"] - r["hidden"], r["hidden"]))
    print("  long lines     %7d   (> %d chars)   fat titles %d (> %d)   malformed %d"
          % (r["long_lines"], LINE_LIMIT, r["fat_titles"], TITLE_LIMIT, r["malformed"]))
    print("  dangling links %7d   %s" % (r["dangling"], " ".join(r["dangling_names"])))
    print("  shards         %7d   unlisted %d   %s"
          % (r["shards"], r["unlisted_shards"], " ".join(r["unlisted_names"])))
    print("  unregistered   %7d   %s" % (r["unregistered"], " ".join(r["unregistered_names"])))
    if r["reach_checked"] is not None:
        land = "routes land" if r["reach_checked"] else "snapshot routes -- NOT VERIFIED"
        print("  reach          %7d/%d %s%s" % (r["reach_checked"] - (r["reach_broken"] or 0),
                                                r["reach_checked"], land,
                                                "" if r["reach_checked"] else " (empty snapshot)"))
    if r["unpageable"] is None:
        print("  pageability    (skipped: --no-stats)")
    else:
        print("  unpageable     %7d   %s  (> %d chars/line)   >%d-line md %d"
              % (r["unpageable"], " ".join(r.get("unpageable_names", [])), SHARD_LINE_CAP,
                 TARGET_LINE_LIMIT, r["fat_targets"]))
    for d in r["detail"]:
        print("    ! " + d)


def load_baseline(path):
    """Frozen expectations, or None when there is no baseline yet."""
    if not path:
        return None
    if not os.path.exists(path):
        return None
    try:
        return json.loads(read_text(path)).get("roots", {})
    except Exception as e:
        # A corrupt baseline must not read as "everything is new debt": fail closed by
        # treating every ratcheted finding as blocking until a human re-freezes it.
        print("! baseline %s unreadable (%s) -- ratcheted findings block until --rebase"
              % (path, e))
        return {"__corrupt__": dict((k, 0) for _, k in RATCHET)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append", default=[],
                    help="memory root holding a MEMORY.md; repeatable (default: discover)")
    ap.add_argument("--baseline", help="ratchet state file")
    ap.add_argument("--rebase", action="store_true",
                    help="freeze current counts as the new expectation (human gate)")
    ap.add_argument("--check-reach", metavar="SNAPSHOT",
                    help="MEMORY.md snapshot to prove every old route still lands; "
                         "needs exactly one --root because a snapshot belongs to one layer")
    ap.add_argument("--no-stats", action="store_true",
                    help="skip reading target bodies; for the SessionStart/Stop hook budget")
    ap.add_argument("--json", action="store_true", help="machine-readable summary on the last line")
    a = ap.parse_args()

    # The report names CJK titles; dying on the print would turn the gate red for the wrong
    # reason precisely when there is something to report.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    roots = [(r.rstrip("\\/").rsplit(os.sep, 1)[-1] or r, r) for r in a.root] if a.root \
        else discover()
    if not roots:
        print("MISSING  no Qoder memory root found")
        return 1

    reach = None
    if a.check_reach:
        if len(roots) != 1:
            print("USAGE   --check-reach proves one hot layer; pass exactly one --root with it "
                  "(got %d roots). A snapshot judged against a different layer reports routes "
                  "that never existed there." % len(roots))
            return 2
        if not os.path.exists(a.check_reach):
            print("MISSING  reach snapshot %s" % a.check_reach)
            return 1
        reach = [m.group(2) for m in LINE.finditer(read_text(a.check_reach))]

    base = load_baseline(a.baseline)
    totals = dict((k, 0) for k in ("bytes", "entries", "long_lines", "dangling",
                                   "unregistered", "shards"))
    blocked, debt, fresh = [], [], {}
    per_root = []
    for label, root in roots:
        if not os.path.isdir(root):
            print("[%s] MISSING  %s" % (label, root))
            blocked.append("%s:MISSING" % label)
            per_root.append({"label": label, "root": os.path.abspath(root), "bytes": 0,
                             "entries": 0, "hidden": 0, "shards": 0, "hard": ["MISSING"],
                             "dangling_names": [], "unregistered_names": [],
                             "reach": None, "reach_broken": None})
            continue
        r = check_root(root, reach, stats=not a.no_stats)
        report(label, r)
        for k in totals:
            totals[k] += r[k]
        prev = None if base is None else base.get(r["root"])
        hard = [v for v in r["verdicts"] if v in HARD]
        worse, owing = [], []
        for token, key in RATCHET:
            cur = r[key]
            if cur is None or not cur:
                continue
            if prev is None:
                owing.append(token)
            elif prev.get(key) is None or cur > prev.get(key, 0):
                worse.append(token)
            else:
                debt.append("%s:%s=%d" % (label, token, cur))
        if hard:
            print("  hard           %s" % " ".join(hard))
        if prev is None:
            print("  verdict        %s" % (("DEBT %s  (first run: --rebase to freeze)"
                                            % " ".join(owing)) if owing else "OK (no baseline yet)"))
        else:
            print("  verdict        %s" % (("BLOCK %s" % " ".join(worse)) if worse
                                           else ("DEBT frozen" if not hard else "see hard")))
        blocked.extend("%s:%s" % (label, v) for v in hard)
        blocked.extend("%s:%s" % (label, v) for v in worse)
        fresh[r["root"]] = dict((k, r[k]) for _, k in RATCHET)
        fresh[r["root"]]["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        per_root.append({"label": label, "root": r["root"], "bytes": r["bytes"],
                         "entries": r["entries"], "hidden": r["hidden"], "shards": r["shards"],
                         "hard": hard + worse, "owing": owing,
                         "dangling_names": r["dangling_names"],
                         "unregistered": r["unregistered"], "unlisted": r["unlisted_shards"],
                         "reach": r["reach_checked"], "reach_broken": r["reach_broken"],
                         "unregistered_names": r["unregistered_names"],
                         "unlisted_names": r["unlisted_names"][:6]})

    print("=" * 68)
    rc = 1 if blocked else 0
    if a.rebase:
        merged = dict(base if base and "__corrupt__" not in base else {})
        merged.update(fresh)
        target = a.baseline or os.path.join(os.path.expanduser("~"),
                                            ".qoder", "memory", ".index-baseline.json")
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump({"budget": BUDGET, "line_limit": LINE_LIMIT, "title_limit": TITLE_LIMIT,
                       "stats": not a.no_stats, "roots": merged,
                       "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, f, indent=1)
        print("baseline frozen -> %s (%d roots)" % (target, len(merged)))
        # Freezing is the human gate: debt recorded now is expected, hard failures are not.
        blocked = [b for b in blocked if b.endswith(":OVER-BUDGET") or b.endswith(":DANGLING")
                   or b.endswith(":MISSING") or b.endswith(":REACH-BREAK")]
        rc = 1 if blocked else 0
    if debt:
        print("frozen debt (not blocking): %s" % " ".join(debt[:10]))
    print("verdict          %s" % ("OK" if not blocked else "NEEDS ACTION: " + " ".join(blocked)))
    if a.json:
        print(json.dumps(dict(totals, budget=BUDGET, stats=not a.no_stats, roots=per_root,
                              verdicts=sorted({b.split(":")[-1] for b in blocked}),
                              debt=debt, blocked=blocked)))
    return rc


if __name__ == "__main__":
    sys.exit(main())

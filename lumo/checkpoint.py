"""A checkpoint for every task: what the task changed is kept on disk, so the whole task can be rolled back, and what it threw away is noticed.

`ctx.undo` already holds one entry per change (write, move, trash, copy, mkdir, extract). A checkpoint is the part of that list made during one task,
saved to history/checkpoints/<id>/ with the ORIGINAL text of every file the task overwrote. /checkpoints lists them, /rollback puts a task's files back
(and is itself a checkpoint, so it can be undone).

At the end of a task the checkpoint is also read as a regression check: functions that existed when the task began and are gone now, and the last test
command that passed is run once more if files changed after it. Both cost no model request unless something is wrong.
"""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from lumo import keepguard
from lumo.config import HISTORY_DIRNAME
from lumo.ui import acc, clip, dim, err, faint, ok, out, tw, warn
from lumo.util import rel

KEEP = 12                       # checkpoints kept per workspace
MAX_ORIG = 2_000_000            # a file bigger than this is noted but its original is not kept
MAX_TOTAL = 30_000_000
TEST_CMD_RE = re.compile(r"(?:\bpython3?\s+-m\s+(?:unittest|pytest|doctest)\b|\bpytest\b|\bpy\.test\b|--selftest\b|\bnpm\s+(?:run\s+)?test\b|"
                         r"\bnode\s+\S*test\S*\.m?js\b|\bcargo\s+test\b|\bgo\s+test\b|\bmake\s+test\b|\bnpx\s+(?:jest|vitest)\b)")
UNSAFE_CMD_RE = re.compile(r"\b(?:rm|mv|dd|mkfs|sudo|su|shutdown|reboot|kill|pkill|chmod|chown)\b|\bgit\s+(?:reset|clean|checkout|push)\b")


def folder(ws):
    return Path(ws) / HISTORY_DIRNAME / "checkpoints"


def begin(ctx, label):
    """Start the checkpoint of one task. Nothing is written until the task has changed something."""
    ctx.cp = {"label": " ".join(str(label or "").split())[:90], "t": time.time(), "marker": ctx.undo[-1] if ctx.undo else None}


def _entries(ctx, cp):
    lst, marker = ctx.undo, cp.get("marker")
    if marker is None:
        return list(lst)
    for i in range(len(lst) - 1, -1, -1):
        if lst[i] is marker:
            return list(lst[i + 1:])
    return list(lst)


def _lost(ctx, entries):
    """{file: [names]} of functions and classes that existed when the task began and are gone from the file now."""
    lost, seen = {}, set()
    for e in entries:
        if e.get("t") != "write" or e.get("old") is None:
            continue
        p = Path(e["path"])
        if str(p) in seen:
            continue                                   # the first entry per file holds the text from before the task
        seen.add(str(p))
        try:
            now = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        names = keepguard.lost_defs(e["old"], now, p.suffix)
        if names:
            lost[rel(ctx, p)] = names
    return lost


def _gone_files(ctx, entries):
    """{file: [names]} of code files the task moved to the trash and that were not put back."""
    gone = {}
    for e in entries:
        if e.get("t") != "trash":
            continue
        orig, item = Path(e["orig"]), Path(e["trash"])
        if orig.exists() or not item.is_file() or orig.suffix.lower() not in keepguard.KINDS:
            continue
        try:
            names = keepguard.lost_defs(item.read_text(encoding="utf-8"), "", orig.suffix)
        except (OSError, UnicodeDecodeError):
            continue
        if names:
            gone[rel(ctx, orig)] = names
    return gone


def _summary(ctx, entries):
    mod, created, deleted, moved = [], [], [], []
    seen = set()
    for e in entries:
        t = e.get("t")
        if t == "write":
            if str(e["path"]) in seen:
                continue
            seen.add(str(e["path"]))
            (created if e["old"] is None else mod).append(rel(ctx, e["path"]))
        elif t == "trash":
            deleted.append(rel(ctx, e["orig"]))
        elif t == "move":
            moved.append("%s -> %s" % (rel(ctx, e["src"]), rel(ctx, e["dst"])))
        elif t in ("copy", "mkdir"):
            created.append(rel(ctx, e.get("dst") or e.get("path")))
        elif t == "extract":
            created.append(rel(ctx, e["dest"]))
    return {"modified": mod, "created": created, "deleted": deleted, "moved": moved, "lost": {**_lost(ctx, entries), **_gone_files(ctx, entries)}}


def finish(ctx):
    """Save the task's checkpoint. Returns its manifest, or None when the task changed nothing."""
    cp = getattr(ctx, "cp", None)
    ctx.cp = None
    if not cp:
        return None
    entries = _entries(ctx, cp)
    if not entries:
        return None
    try:
        return _save(ctx, cp, entries)
    except OSError:
        return None


def _save(ctx, cp, entries):
    base = folder(ctx.ws)
    base.mkdir(parents=True, exist_ok=True)
    cid = time.strftime("%Y%m%d-%H%M%S", time.localtime(cp["t"]))
    d, i = base / cid, 2
    while d.exists():
        d = base / ("%s-%d" % (cid, i))
        i += 1
    d.mkdir()
    recs, seen, n, total = [], set(), 0, 0
    for e in entries:
        t = e.get("t")
        if t == "write":
            p = str(e["path"])
            if p in seen:
                continue                               # later entries hold in-between texts: the first one is the text from before the task
            seen.add(p)
            rec = {"t": "write", "path": p, "created": e["old"] is None, "orig": None}
            if e["old"] is not None:
                data = e["old"].encode("utf-8")
                if len(data) <= MAX_ORIG and total + len(data) <= MAX_TOTAL:
                    (d / "orig").mkdir(exist_ok=True)
                    (d / "orig" / ("%d.txt" % n)).write_bytes(data)
                    rec["orig"] = "orig/%d.txt" % n
                    n, total = n + 1, total + len(data)
                else:
                    rec["too_big"] = True
            recs.append(rec)
        elif t == "move":
            recs.append({"t": "move", "src": str(e["src"]), "dst": str(e["dst"])})
        elif t == "trash":
            recs.append({"t": "trash", "orig": str(e["orig"]), "trash": str(e["trash"])})
        elif t == "copy":
            recs.append({"t": "copy", "dst": str(e["dst"])})
        elif t == "mkdir":
            recs.append({"t": "mkdir", "path": str(e["path"])})
        elif t == "extract":
            recs.append({"t": "extract", "dest": str(e["dest"]), "new_dir": bool(e.get("new_dir")), "created": [str(x) for x in (e.get("created") or [])][:500]})
    manifest = {"id": d.name, "label": cp["label"], "t": cp["t"], "ws": str(ctx.ws), "entries": recs, "summary": _summary(ctx, entries)}
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    manifest["dir"] = str(d)
    for old in sorted([x for x in base.iterdir() if x.is_dir()], key=lambda x: x.name, reverse=True)[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
    return manifest


def list_all(ctx):
    """Saved checkpoints of this workspace, newest first."""
    base, items = folder(ctx.ws), []
    if not base.is_dir():
        return items
    for d in sorted([x for x in base.iterdir() if x.is_dir()], key=lambda x: x.name, reverse=True):
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        m["dir"] = str(d)
        items.append(m)
    return items


def find(ctx, ident):
    items = list_all(ctx)
    s = str(ident or "").strip().lower()
    if not items:
        return None
    if s in ("", "last", "latest"):
        return items[0]
    if s.isdigit() and 1 <= int(s) <= len(items):
        return items[int(s) - 1]
    for m in items:
        if m["id"].lower().startswith(s) or s in m["id"].lower():
            return m
    return None


def _count(m):
    s = m.get("summary", {})
    return len(s.get("modified", [])) + len(s.get("created", [])) + len(s.get("deleted", [])) + len(s.get("moved", []))


def show_list(ctx):
    items = list_all(ctx)
    if not items:
        out("  " + dim("no checkpoints yet: one is saved after every task that changes files"))
        return
    out("  " + dim("checkpoints, newest first (a task that changed files):"))
    for i, m in enumerate(items[:10], 1):
        n = _count(m)
        lost = m.get("summary", {}).get("lost") or {}
        when = time.strftime("%d %b %H:%M", time.localtime(m.get("t", 0)))
        tail = ("  " + warn("lost: " + ", ".join(sum(lost.values(), [])[:3]))) if lost else ""
        out("  %s  %s  %s  %s%s" % (acc("%d" % i), dim(when), clip(m.get("label", ""), max(10, tw() - 40)), dim("%d file%s" % (n, "" if n == 1 else "s")), tail))
    out("  " + dim("/rollback <n> puts the files of that task back as they were before it (default: the newest)"))


def _undo_entry(ctx, m, e):
    """Reverse one saved change and record the reverse in ctx.undo. Returns 1 when something was restored."""
    from lumo.state import track
    from lumo.tools.files import restore_trash, trash_item
    t = e.get("t")
    try:
        if t == "write":
            p = Path(e["path"])
            if e.get("created"):
                if p.exists():
                    dest = trash_item(p)
                    ctx.undo.append({"t": "trash", "orig": p, "trash": dest})
                    track(ctx, "-", p)
                    return 1
                return 0
            if not e.get("orig"):
                out("  " + warn("cannot restore %s: its original was too large to keep" % rel(ctx, p)))
                return 0
            text = (Path(m["dir"]) / e["orig"]).read_text(encoding="utf-8")
            cur = p.read_text(encoding="utf-8") if p.exists() else None
            if cur == text:
                return 0
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            ctx.undo.append({"t": "write", "path": p, "old": cur})
            track(ctx, "~", p)
            return 1
        if t == "move":
            src, dst = Path(e["src"]), Path(e["dst"])
            if dst.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
                ctx.undo.append({"t": "move", "src": dst, "dst": src})
                track(ctx, "→", src)
                return 1
            return 0
        if t == "trash":
            item = Path(e["trash"])
            if item.exists():
                d = restore_trash(item, e["orig"])
                ctx.undo.append({"t": "copy", "dst": d})
                track(ctx, "+", d)
                return 1
            out("  " + warn("cannot restore %s: it is no longer in the Lumo trash" % rel(ctx, e["orig"])))
            return 0
        if t == "copy":
            dst = Path(e["dst"])
            if dst.exists():
                dest = trash_item(dst)
                ctx.undo.append({"t": "trash", "orig": dst, "trash": dest})
                return 1
            return 0
        if t == "mkdir":
            Path(e["path"]).rmdir()
            return 1
        if t == "extract":
            if e.get("new_dir") and Path(e["dest"]).exists():
                trash_item(Path(e["dest"]))
                return 1
            n = 0
            for f in e.get("created") or []:
                try:
                    Path(f).unlink()
                    n += 1
                except OSError:
                    pass
            return 1 if n else 0
    except (OSError, UnicodeDecodeError, KeyError, ValueError) as ex:
        out("  " + err("✗ could not roll back %s: %s" % (t, ex)))
    return 0


def rollback(ctx, ident="", yes=False):
    """Put the files of one task back as they were before it. Returns the number of changes reversed."""
    m = find(ctx, ident)
    if not m:
        out("  " + dim("no checkpoint to roll back: one is saved after every task that changes files (see /checkpoints)"))
        return 0
    s = m.get("summary", {})
    details = []
    for label, key in (("modified", "modified"), ("created (will be moved to the trash)", "created"), ("deleted (will be restored)", "deleted"), ("moved (will be moved back)", "moved")):
        if s.get(key):
            details.append("%s: %s%s" % (label, ", ".join(s[key][:4]), " …" if len(s[key]) > 4 else ""))
    if not yes:
        from lumo.state import ask
        okk, _why = ask(ctx, "Roll back", "%s · %s" % (m["id"], clip(m.get("label", ""), 40)), details or ["nothing recorded"], force=True)
        if not okk:
            out("  " + dim("cancelled"))
            return 0
    begin(ctx, "rollback of: " + m.get("label", ""))
    n = sum(_undo_entry(ctx, m, e) for e in reversed(m.get("entries", [])))
    finish(ctx)
    ctx.messages and ctx.messages.append({"role": "user", "content": "[system] The user rolled back the task \"%s\": its %d change(s) were reversed, the files are as they were before it." %
                                          (m.get("label", ""), n)})
    out("  " + ok("✓ rolled back %d change%s" % (n, "" if n == 1 else "s")) + dim("  (/rollback again undoes the rollback)"))
    return n


def rollback_command(ctx, arg):
    parts = str(arg or "").split()
    yes = any(p in ("--yes", "-y") for p in parts)
    parts = [p for p in parts if p not in ("--yes", "-y")]
    rollback(ctx, parts[0] if parts else "", yes)


# --- the regression check at the end of a task -----------------------------------------------------------------------

def note_run(ctx, name, args, res, failed):
    """Remember the last test-like command that passed, so it can be run once more if files change after it."""
    if name != "run_shell" or failed:
        return
    cmd = str((args or {}).get("command") or "")
    if not TEST_CMD_RE.search(cmd) or UNSAFE_CMD_RE.search(cmd):
        return
    m = re.search(r"\[exit code 0 · ([\d.]+)s\]", str(res))
    secs = float(m.group(1)) if m else 10.0
    if secs <= 60:
        ctx.turn["last_check"] = {"cmd": cmd, "changes": len(ctx.changes), "secs": secs}


def _rerun(ctx):
    """Run the last passing test command again if files changed after it. Returns "" (fine or nothing to run) or a description of the failure."""
    rec = ctx.turn.get("last_check")
    if not rec or len(ctx.changes) <= rec["changes"]:
        return ""
    out("  " + dim("↻ running the last test command again, files changed after it: " + clip(rec["cmd"], tw() - 12)))
    try:
        r = subprocess.run(rec["cmd"], shell=True, cwd=str(ctx.ws), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=min(90, max(20, int(rec["secs"] * 4 + 10))))
    except (subprocess.TimeoutExpired, OSError):
        return ""
    if r.returncode == 0:
        out("  " + ok("✓ ") + dim("it still passes"))
        return ""
    tail = "\n".join((r.stdout + "\n" + r.stderr).strip().splitlines()[-25:])
    out("  " + warn("! ") + dim("it fails now"))
    return "The test command `%s` passed earlier in this task and fails after your later edits (exit code %d). Its last lines:\n%s" % (rec["cmd"], r.returncode, tail[-1800:])


def regression_message(ctx):
    """A [system] message for the model when the task lost something that existed before it or broke a passing check; "" when all is well."""
    cp = getattr(ctx, "cp", None)
    if not cp:
        return ""
    entries = _entries(ctx, cp)
    if not entries:
        return ""
    problems = []
    for where, names in list({**_lost(ctx, entries), **_gone_files(ctx, entries)}.items())[:5]:
        problems.append("%s: %d function%s or class%s that existed when this task began %s gone: %s" %
                        (where, len(names), "" if len(names) == 1 else "s", "" if len(names) == 1 else "es", "is" if len(names) == 1 else "are", ", ".join(names[:8])))
    failing = _rerun(ctx)
    if failing:
        problems.append(failing)
    if not problems:
        return ""
    return ("[system] Regression check at the end of this task:\n" + "\n".join("- " + p for p in problems) +
            "\nPut back what was lost (unless the user asked you to remove it: then say so in your answer) and fix what fails, then run the check again. "
            "Do not delete features or tests to make it pass. If everything listed is intended, reply with your final summary.")

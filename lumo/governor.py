"""Governor: ends a run that goes round in circles.

The step limit (120 requests per message) is far too generous for a free model with 50 requests a day. The runaways seen in practice:

  * looking: list_dir, read_file, search_files ... again and again, nothing changed or run,
  * adding: file after file, edit after edit, nothing run, nothing finished,
  * checking: the same verify or review call repeated while nothing changed,
  * planning: a todo list that only grows.

This module counts them. The model decides what to look at, so nothing here is a keyword list: the first time a run looks like a loop the model
gets one plain nudge, then repeats are refused with a reason, and a run that still goes on is ended with a message that says why.
Progress (a file written, something run, a check after edits) starts the count again.
"""

import json
import re

READ_CALLS = {"list_dir", "read_file", "search_files", "find_files", "project_overview", "code_map", "read_notes", "recall"}
LOOK_CALLS = READ_CALLS | {"web_search", "web_fetch", "review_website", "deep_research", "package_info", "use_skill", "video_api", "find_sound",
                           "learn", "system_info", "video_info", "todo", "save_note"}
WRITE_CALLS = {"write_file", "append_file", "edit_file", "delete_path", "move_path", "copy_path", "make_dir", "extract_archive", "create_archive",
               "use_template", "download_file"}
NEW_FILE_CALLS = {"write_file", "copy_path", "download_file", "extract_archive", "use_template", "create_archive"}
CHECK_CALLS = {"verify_files", "review_ui"}
INSPECT_RX = re.compile(r"^\s*(?:cd\s+\S+\s*&&\s*)?(?:ls|cat|head|tail|grep|rg|find|wc|tree|stat|file|pwd|du|df|which|type|echo|sed\s+-n)\b")

TODO_NOTE = 14          # a plan longer than this gets a note
TODO_MAX = 24           # a plan longer than this is refused
STOP_WRITES_RUN = 30    # writes in a row without running anything: the turn ends
STOP_NEW_FILES = 40


def limits(ctx):
    """Steps (requests) of only looking before the nudge, before reads are refused, before the run ends."""
    if getattr(ctx, "intent", "task") == "chat":
        return {"soft": 5, "hard": 8, "stop": 10}
    return {"soft": 7, "hard": 12, "stop": 16}


def state(ctx):
    g = ctx.turn.get("gov")
    if g is None:
        g = ctx.turn["gov"] = {"look_steps": 0, "look_calls": 0, "writes_run": 0, "writes": 0, "new_files": 0, "edits_since_check": 0, "ver": 0,
                               "seen": {}, "blocked": 0, "progress": False, "looked": False, "nudged": []}
    return g


def kind(name, args):
    """read | write | check | run | look | other"""
    if name in READ_CALLS:
        return "read"
    if name in WRITE_CALLS:
        return "write"
    if name in CHECK_CALLS:
        return "check"
    if name == "run_shell" and INSPECT_RX.search(str((args or {}).get("command") or "")):
        return "read"                                  # cat, ls, grep ... are reading too
    if name in LOOK_CALLS:
        return "look"
    if name in ("run_shell", "run_python", "render_video", "preview_web", "manage_process", "http_request"):
        return "run"
    return "other"


def _key(name, args, ver):
    try:
        return (name, json.dumps(args, sort_keys=True, default=str)[:300], ver)
    except (TypeError, ValueError):
        return (name, str(args)[:300], ver)


def enabled(ctx):
    return bool(ctx.cfg.get("governor", True)) and not getattr(ctx, "ma_depth", 0)


def before_call(ctx, name, args):
    """A replacement tool result when this call only repeats or continues a loop; None to go ahead."""
    if not enabled(ctx):
        return None
    g, lim, k = state(ctx), limits(ctx), kind(name, args)
    if k == "read" and g["look_steps"] >= lim["hard"]:
        g["blocked"] += 1
        return ("SKIPPED: %d steps in a row only looked at things (reading, listing, searching) and nothing was changed or run. Do not open anything "
                "else. Change the file, run it, or give the user your answer now." % g["look_steps"])
    if k == "read":
        if g["seen"].get(_key(name, args, g["ver"]), 0) >= 2:
            g["blocked"] += 1
            return ("SKIPPED: you already opened exactly this twice in this task and nothing has changed since. Use the earlier result, look at something "
                    "different, or act.")
    elif k == "check" and g["seen"].get(_key(name, args, g["ver"]), 0) >= 1:
        g["blocked"] += 1
        return "SKIPPED: this check already ran and nothing has changed since, so the result is the same. Change something, run it, or finish."
    elif name == "todo":
        items = (args or {}).get("items") or (args or {}).get("todos") or (args or {}).get("tasks") or []
        if isinstance(items, list) and len(items) > TODO_MAX:
            return ("SKIPPED: a plan of %d steps is too long to follow. Merge steps, drop what the request did not ask for, and send at most %d." %
                    (len(items), TODO_MAX))
    return None


def note_call(ctx, name, args, res, failed):
    """Count the call. Returns a note to append to its result (may be empty)."""
    if not enabled(ctx):
        return ""
    g, k, note = state(ctx), kind(name, args), ""
    if str(res).startswith("SKIPPED"):
        g["looked"] = g["looked"] or k in ("read", "look", "check")
        return ""
    if k == "read":
        key = _key(name, args, g["ver"])
        g["seen"][key] = g["seen"].get(key, 0) + 1
        g["looked"], g["look_calls"] = True, g["look_calls"] + 1
        if g["seen"][key] == 2 and not failed:
            note = "NOTE: you opened exactly this earlier in this task and nothing has changed. Use the earlier result instead of reading it again."
    elif k == "write":
        if not failed:
            g["progress"] = True
            g["writes"] += 1
            g["writes_run"] += 1
            g["edits_since_check"] += 1
            g["ver"] += 1
            if name in NEW_FILE_CALLS and re.match(r"OK:? .{0,30}(created|wrote|saved|downloaded|extracted|copied)", str(res)[:80], re.I):
                g["new_files"] += 1
        else:
            g["looked"] = True
    elif k == "check":
        key = _key(name, args, g["ver"])
        g["seen"][key] = g["seen"].get(key, 0) + 1
        if g["edits_since_check"] > 0:
            g["progress"] = True                       # the first check after changes is part of the work
        else:
            g["looked"] = True
        g["edits_since_check"] = 0
    elif k == "run":
        g["progress"] = True
        g["writes_run"] = 0
        g["ver"] += 1
    elif name == "todo":
        g["looked"] = True
        if len(ctx.todos) > TODO_NOTE:
            note = ("NOTE: the plan now has %d steps. Merge steps and drop whatever the request did not ask for, then do the first unfinished one." %
                    len(ctx.todos))
    elif k in ("look",):
        g["looked"] = True
    return note


def after_round(ctx):
    """Called after every request's tool calls. Returns (nudge for the model or None, reason to end the run or None)."""
    if not enabled(ctx):
        return None, None
    g, lim = state(ctx), limits(ctx)
    if g["progress"]:
        g["look_steps"] = g["look_calls"] = 0
        g["nudged"] = [x for x in g["nudged"] if not x.startswith("look")]
    elif g["looked"]:
        g["look_steps"] += 1
    g["progress"] = g["looked"] = False
    steps = g["look_steps"]
    if steps >= lim["stop"] or g["blocked"] >= 4:
        return None, ("%d steps of only looking at things, with nothing changed or run" % max(steps, lim["hard"]),
                      "Say what to change, or type 'continue' to go on.")
    if g["writes_run"] >= STOP_WRITES_RUN or g["new_files"] >= STOP_NEW_FILES:
        return None, ("%d edits and %d new files without running anything" % (g["writes"], g["new_files"]),
                      "Tell me what is still missing, or type 'continue' to go on.")
    if steps >= lim["soft"] and "look" not in g["nudged"]:
        g["nudged"].append("look")
        return ("[system] The last %d steps only looked at things (reading, listing, searching) and nothing was changed or run. Stop and decide: "
                "(1) you have what you need: make the change or run it now; (2) a fact is missing that only the user knows: ask with ask_user; "
                "(3) the task was a question or is done: give your answer. Do not open more files without a specific reason." % steps), None
    for n in (10, 20):
        tag = "add%d" % n
        if g["writes_run"] >= n and tag not in g["nudged"]:
            g["nudged"].append(tag)
            return ("[system] %d edits and files since anything was run. Stop adding. Re-read the user's request: \"%s\". List what is still missing from "
                    "it. If nothing is, run or verify now and finish with a short summary. Do not add features that were not asked for." %
                    (g["writes_run"], " ".join(str(getattr(ctx, "task", "") or "").split())[:240])), None
    return None, None

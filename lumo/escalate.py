"""Escalate: the same failure twice sends the next steps to a stronger model, for a few requests, then back to the model you chose.

A weak model that fails at the same thing twice rarely gets it on the third try. A stronger model costs the same single request, so the second failure
is the moment to switch, and only for the steps that follow, not for the whole task.
"""

import re
import time

from lumo.diagnose import first_error_line
from lumo.ui import acc, dim, out, short_model, warn

WATCH = ("run_shell", "run_python", "verify_files", "render_video")
FRESH_S = 1800          # a failure older than this does not count towards "twice"
STEPS = 3               # requests that go to the stronger model
MARGIN = 1.0            # how much better (in the coding rank) the other model must be


def signature(res):
    """The failure, without the parts that change between tries: numbers, paths, hex addresses."""
    line = re.sub(r"\[exit code[^\]]*\]", "", first_error_line(res).lower())
    line = re.sub(r"0x[0-9a-f]+|\d[\d.]*", "n", line)
    line = re.sub(r"(?:[a-z]:)?[\\/][\w\\/.\-]+", "path", line)
    return re.sub(r"\s+", " ", line).strip()[:120]


def enabled(ctx):
    return bool(ctx.cfg.get("escalate", True)) and not getattr(ctx, "ma_depth", 0)


def pick_stronger(ctx):
    """The best-ranked coding model that is clearly better than the current one and not resting, or None."""
    from lumo import multiagent
    cur, now = ctx.cur_model(), time.time()
    try:
        rows = multiagent.coder_candidates(ctx, 10)
        cur_rank = multiagent.coding_rank(ctx, (getattr(ctx, "models_by_id", None) or {}).get(cur) or {"id": cur})
    except Exception:
        return None
    for m, rank in rows:
        mid = m["id"]
        if mid == cur or ctx.cooldown.get(mid, 0) > now or now - ctx.fail_ts.get(mid, 0) < 300:
            continue
        if rank >= cur_rank + MARGIN:
            return mid
    return None


def note(ctx, name, args, res, failed):
    """Called after every tool call: counts failures by signature, switches models on the second identical one."""
    if not enabled(ctx) or name not in WATCH:
        return
    sigs = ctx.__dict__.setdefault("fail_sigs", {})
    now = time.time()
    for k in [k for k, v in sigs.items() if now - v["t"] > FRESH_S]:
        del sigs[k]
    if not failed:
        for k in [k for k, v in sigs.items() if v["tool"] == name]:
            del sigs[k]
        esc = ctx.turn.get("esc")
        if esc and esc["tool"] == name:
            end(ctx, "fixed")
        return
    sig = signature(res)
    if len(sig) < 12:
        return
    e = sigs.setdefault(sig, {"n": 0, "tool": name, "t": now})
    e["n"] += 1
    e["t"], e["tool"] = now, name
    if e["n"] >= 2 and not ctx.turn.get("esc") and not ctx.turn.get("esc_done"):
        trigger(ctx, name)


def trigger(ctx, tool):
    ctx.turn["esc_done"] = True                       # once per message
    target = pick_stronger(ctx)
    if not target:
        out("  " + dim("the same error twice, and no clearly stronger model is available: keeping %s" % short_model(ctx.cur_model())))
        return
    prev, frm = ctx.override, ctx.cur_model()
    ctx.set_override(target)
    ctx.handoff = True
    ctx.turn["esc"] = {"to": target, "from": frm, "prev": prev, "set": ctx.override, "left": STEPS, "tool": tool}
    try:
        from lumo.memory import log_event
        log_event(ctx, "ESCALATE: %s -> %s (same error twice in %s)" % (frm, target, tool))
    except Exception:
        pass
    out("  " + warn("⇡ ") + dim("the same error twice: the next steps go to ") + acc(short_model(target)))


def before_request(ctx):
    esc = ctx.turn.get("esc")
    if not esc:
        return
    if esc["left"] <= 0:
        end(ctx, "limit")
    else:
        esc["left"] -= 1


def end(ctx, why):
    """Back to the model you chose (unless a rotation already moved it somewhere else)."""
    esc = ctx.turn.pop("esc", None)
    if not esc:
        return
    if ctx.override == esc["set"]:
        ctx.override = esc["prev"]
    if why in ("fixed", "limit"):
        out("  " + dim("%s · back to %s" % ("fixed" if why == "fixed" else "done with the hard step", short_model(ctx.cur_model()))))

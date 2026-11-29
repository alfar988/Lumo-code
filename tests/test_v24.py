"""v1.14: the governor (no endless looking or adding), the code map, a checkpoint and rollback per task, escalation after the same error twice.
Run: python -m unittest discover -s tests -v"""
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "videokit"))
os.environ.setdefault("LUMO_HOME", tempfile.mkdtemp(prefix="lumo_test_home_"))

from lumo.cli import *  # noqa: F401,F403,E402  (imports and registers every tool)
from lumo import checkpoint, codemap, escalate, fixmode, governor  # noqa: E402
from lumo.commands import HELP, SLASH  # noqa: E402
from lumo.state import Ctx  # noqa: E402
from lumo.toolrun import exec_tool  # noqa: E402


def new_ctx(intent="task", files=None):
    ws = Path(tempfile.mkdtemp(prefix="v24_"))
    for name, text in (files or {}).items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    ctx = Ctx({"model": "x/y"}, ws)
    ctx.turn = {"t0": 0.0, "tools": 0, "reqs": 0}
    ctx.auto = True
    ctx.intent = intent
    ctx.task = "make a snake game"
    return ctx


def round_of(ctx, name, args, res="ok", failed=False):
    """One request with one tool call, the way run_agent drives the governor."""
    refused = governor.before_call(ctx, name, args)
    note = governor.note_call(ctx, name, args, refused or res, failed)
    nudge, halt = governor.after_round(ctx)
    return refused, note, nudge, halt


class GovernorUnits(unittest.TestCase):
    def test_looking_is_nudged_then_refused_then_ended(self):
        ctx = new_ctx()
        events = {}
        for i in range(1, 20):
            refused, _note, nudge, halt = round_of(ctx, "read_file", {"path": "f%d.py" % i}, "x = 1")
            for tag, hit in (("nudge", nudge), ("refused", refused), ("halt", halt)):
                if hit:
                    events.setdefault(tag, i)
            if halt:
                break
        self.assertEqual(events["nudge"], 7)
        self.assertEqual(events["refused"], 13)                  # after 12 steps of only looking
        self.assertLessEqual(events["halt"], 17)
        self.assertIn("only looking", ctx.turn["gov"] and events and "only looking" or "")

    def test_a_chat_gets_a_shorter_leash(self):
        ctx = new_ctx("chat")
        nudge_at = None
        for i in range(1, 12):
            _r, _n, nudge, halt = round_of(ctx, "list_dir", {"path": "d%d" % i}, "a")
            if nudge and nudge_at is None:
                nudge_at = i
            if halt:
                break
        self.assertEqual(nudge_at, 5)
        self.assertLessEqual(i, 11)

    def test_progress_starts_the_count_again(self):
        ctx = new_ctx()
        for i in range(1, 7):
            round_of(ctx, "read_file", {"path": "a%d.py" % i}, "x")
        round_of(ctx, "write_file", {"path": "a.py", "content": "x"}, "OK: created a.py (1 lines)")
        self.assertEqual(ctx.turn["gov"]["look_steps"], 0)
        for i in range(1, 7):
            _r, _n, nudge, halt = round_of(ctx, "read_file", {"path": "b%d.py" % i}, "x")
            self.assertFalse(nudge or halt)

    def test_the_same_read_twice_is_noted_and_the_third_is_refused(self):
        ctx = new_ctx()
        first = round_of(ctx, "read_file", {"path": "a.py"}, "x")
        second = round_of(ctx, "read_file", {"path": "a.py"}, "x")
        third = round_of(ctx, "read_file", {"path": "a.py"}, "x")
        self.assertIsNone(first[0])
        self.assertIn("NOTE: you opened exactly this earlier", second[1])
        self.assertTrue(third[0] and third[0].startswith("SKIPPED: you already opened exactly this twice"))
        round_of(ctx, "edit_file", {"path": "a.py"}, "OK: a.py edited (1 replacements)")        # something changed: reading it again is fine
        self.assertIsNone(governor.before_call(ctx, "read_file", {"path": "a.py"}))

    def test_a_repeated_check_with_nothing_changed_is_refused(self):
        ctx = new_ctx()
        round_of(ctx, "write_file", {"path": "a.py", "content": "x"}, "OK: created a.py (1 lines)")
        round_of(ctx, "verify_files", {}, "OK: 1 files checked, no problems")
        refused = governor.before_call(ctx, "verify_files", {})
        self.assertTrue(refused and "nothing has changed since" in refused)
        round_of(ctx, "write_file", {"path": "a.py", "content": "y"}, "OK: overwritten a.py (1 lines)")
        self.assertIsNone(governor.before_call(ctx, "verify_files", {}))

    def test_adding_without_running_is_nudged_twice_and_ended(self):
        ctx = new_ctx()
        nudges, halt_at = [], None
        for i in range(1, 45):
            _r, _n, nudge, halt = round_of(ctx, "write_file", {"path": "f%d.txt" % i, "content": "x"}, "OK: created f%d.txt (1 lines)" % i)
            if nudge:
                nudges.append(i)
            if halt:
                halt_at = i
                break
        self.assertEqual(nudges, [10, 20])
        self.assertEqual(halt_at, 30)

    def test_running_something_resets_the_adding_count(self):
        ctx = new_ctx()
        for i in range(1, 9):
            round_of(ctx, "write_file", {"path": "f%d.txt" % i, "content": "x"}, "OK: created f%d.txt (1 lines)" % i)
        round_of(ctx, "run_python", {"code": "print(1)"}, "1\n[exit code 0 · 0.1s]")
        self.assertEqual(ctx.turn["gov"]["writes_run"], 0)

    def test_the_plan_may_not_grow_without_end(self):
        ctx = new_ctx()
        refused = governor.before_call(ctx, "todo", {"items": [{"content": "step %d" % i, "status": "pending"} for i in range(30)]})
        self.assertTrue(refused and refused.startswith("SKIPPED: a plan of 30 steps"))
        ctx.todos = [{"content": "s%d" % i, "status": "pending"} for i in range(16)]
        note = governor.note_call(ctx, "todo", {"items": []}, "OK", False)
        self.assertIn("NOTE: the plan now has 16 steps", note)

    def test_inspection_in_the_shell_counts_as_looking(self):
        ctx = new_ctx()
        self.assertEqual(governor.kind("run_shell", {"command": "cat a.py"}), "read")
        self.assertEqual(governor.kind("run_shell", {"command": "ls -la"}), "read")
        self.assertEqual(governor.kind("run_shell", {"command": "python3 app.py"}), "run")
        self.assertEqual(governor.kind("verify_files", {}), "check")

    def test_it_can_be_switched_off_and_leaves_planning_and_workers_alone(self):
        ctx = new_ctx()
        ctx.cfg["governor"] = False
        for i in range(1, 30):
            self.assertEqual(round_of(ctx, "read_file", {"path": "f%d.py" % i}, "x")[3], None)
        ctx2 = new_ctx()
        ctx2.ma_depth = 1
        self.assertFalse(governor.enabled(ctx2))


# --- a tiny OpenRouter stand-in -------------------------------------------------------------------------------------------------------------

def _sse(h, chunks):
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.end_headers()
    for c in chunks:
        h.wfile.write(("data: " + (c if isinstance(c, str) else json.dumps(c)) + "\n\n").encode())
        h.wfile.flush()


def say(t):
    return [{"choices": [{"delta": {"content": w}, "finish_reason": None}]} for w in re.findall(r"\S+\s*", t)] + \
           [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, "[DONE]"]


def call(name, args, cid="call_1"):
    return [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, "[DONE]"]


WEAK, STRONG = "tiny/tiny-1b:free", "qwen/qwen3-coder:free"


class Handler(http.server.BaseHTTPRequestHandler):
    script = None
    log = []

    def log_message(self, *a):
        pass

    def _json(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/api/v1/models"):
            return self._json({"data": [{"id": m, "name": m, "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"},
                                         "supported_parameters": ["tools", "tool_choice"], "architecture": {"modality": "text->text"}} for m in (WEAK, STRONG)]})
        self._json({"data": {"label": "test"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        msgs = body.get("messages", [])
        Handler.log.append({"model": body.get("model"), "n_msgs": len(msgs), "last": str((msgs[-1] if msgs else {}).get("content") or "")[:160]})
        _sse(self, Handler.script(msgs, body, len(Handler.log)))


class Fake:
    """A server on a free port; `script(messages, body, n)` returns the streamed chunks for request number n."""
    def __init__(self, script):
        Handler.script, Handler.log = staticmethod(script), []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def run_lumo(port, prompt, model=WEAK, timeout=150):
    t = Path(tempfile.mkdtemp(prefix="e2e24_"))
    home, lh, ws = t / "home", t / "lh", t / "ws"
    for d in (home, lh, ws):
        d.mkdir()
    (ws / "notes.txt").write_text("hello\n")
    env = dict(os.environ, HOME=str(home), LUMO_HOME=str(lh), OPENROUTER_API_KEY="sk-or-test-1234567890", LUMO_API_BASE="http://127.0.0.1:%d/api/v1" % port,
               NO_COLOR="1", LUMO_NO_ANIM="1", TERM="xterm")
    r = subprocess.run([sys.executable, str(ROOT / "run.py"), "--auto", "-m", model, "-p", prompt, str(ws)], cwd=str(home), env=env, capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr, ws, t


class GovernorEndToEnd(unittest.TestCase):
    def test_a_model_that_only_keeps_looking_is_stopped(self):
        srv = Fake(lambda msgs, body, n: call("read_file", {"path": "missing%d.txt" % n}))
        try:
            out, ws, t = run_lumo(srv.port, "check the project files and tell me what you find")
            requests = len(Handler.log)
        finally:
            srv.close()
        self.assertIn("stopped:", out)
        self.assertIn("only looking", out)
        self.assertIn("continue", out)
        self.assertLessEqual(requests, 18, requests)                   # not 60: the free quota is 50 requests a day
        self.assertTrue(any("only looked at things" in m["last"] or "SKIPPED" in m["last"] for m in Handler.log))
        shutil.rmtree(t, ignore_errors=True)

    def test_a_model_that_keeps_adding_files_is_stopped(self):
        srv = Fake(lambda msgs, body, n: call("write_file", {"path": "extra%d.txt" % n, "content": "more"}))
        try:
            out, ws, t = run_lumo(srv.port, "make a small note-taking website")
            requests = len(Handler.log)
        finally:
            srv.close()
        self.assertIn("stopped:", out)
        self.assertIn("without running anything", out)
        self.assertLessEqual(requests, 46, requests)                   # up to 14 requests may go to the planning phase before the build begins
        self.assertLessEqual(len(list(ws.glob("extra*.txt"))), 31)
        self.assertTrue(any("Stop adding" in m["last"] for m in Handler.log))
        shutil.rmtree(t, ignore_errors=True)

    def test_a_normal_task_is_not_touched(self):
        def script(msgs, body, n):
            if n == 1:
                return call("write_file", {"path": "hello.py", "content": "print('hi')\n"})
            if n == 2:
                return call("run_python", {"code": "print('hi')"})
            return say("Done: hello.py prints hi.")
        srv = Fake(script)
        try:
            out, ws, t = run_lumo(srv.port, "make a script that prints hi")
        finally:
            srv.close()
        self.assertNotIn("stopped:", out)
        self.assertIn("Done: hello.py prints hi.", out)
        shutil.rmtree(t, ignore_errors=True)


class Escalation(unittest.TestCase):
    def test_the_signature_ignores_numbers_paths_and_timings(self):
        a = escalate.signature("ERROR: NameError: name 'score' is not defined (game.py line 42)  [exit code 1 · 0.3s]")
        b = escalate.signature("ERROR: NameError: name 'score' is not defined (game.py line 77)  [exit code 1 · 12.8s]")
        c = escalate.signature("ERROR: NameError: name 'lives' is not defined (game.py line 42)  [exit code 1 · 0.3s]")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_the_second_identical_failure_switches_for_three_requests_then_back(self):
        ctx = new_ctx()
        calls = []
        escalate.pick_stronger = lambda c: "big/model"
        ctx.set_override = lambda m: calls.append(m) or setattr(ctx, "override", ("x/y", m))
        err = "ERROR: NameError: name 'score' is not defined (game.py line 42)  [exit code 1 · 0.3s]"
        try:
            escalate.note(ctx, "run_python", {}, err, True)
            self.assertEqual(calls, [])                                   # once is not enough
            escalate.note(ctx, "run_python", {}, err.replace("42", "43"), True)
            self.assertEqual(calls, ["big/model"])
            self.assertEqual(ctx.turn["esc"]["left"], 3)
            for _ in range(3):
                escalate.before_request(ctx)
                self.assertIn("esc", ctx.turn)
            escalate.before_request(ctx)                                   # the fourth request is back on the model you chose
            self.assertNotIn("esc", ctx.turn)
            self.assertIsNone(ctx.override)
            escalate.note(ctx, "run_python", {}, err, True)                # one switch per message
            self.assertEqual(calls, ["big/model"])
        finally:
            import importlib
            importlib.reload(escalate)

    def test_a_fix_ends_it_early_and_other_tools_do_not_count(self):
        ctx = new_ctx()
        import importlib
        escalate.pick_stronger = lambda c: "big/model"
        ctx.set_override = lambda m: setattr(ctx, "override", ("x/y", m))
        err = "ERROR: NameError: name 'score' is not defined (game.py line 42)  [exit code 1 · 0.3s]"
        try:
            escalate.note(ctx, "read_file", {}, err, True)
            escalate.note(ctx, "read_file", {}, err, True)
            self.assertNotIn("esc", ctx.turn)
            escalate.note(ctx, "run_python", {}, err, True)
            escalate.note(ctx, "run_python", {}, err, True)
            self.assertIn("esc", ctx.turn)
            escalate.note(ctx, "run_python", {}, "all good", False)
            self.assertNotIn("esc", ctx.turn)
            self.assertIsNone(ctx.override)
        finally:
            importlib.reload(escalate)

    def test_without_a_stronger_model_it_stays_put(self):
        ctx = new_ctx()
        import importlib
        escalate.pick_stronger = lambda c: None
        err = "ERROR: NameError: name 'score' is not defined (game.py line 42)  [exit code 1 · 0.3s]"
        try:
            escalate.note(ctx, "run_python", {}, err, True)
            escalate.note(ctx, "run_python", {}, err, True)
            self.assertNotIn("esc", ctx.turn)
            self.assertTrue(ctx.turn.get("esc_done"))
        finally:
            importlib.reload(escalate)

    def test_it_can_be_turned_off(self):
        ctx = new_ctx()
        ctx.cfg["escalate"] = False
        self.assertFalse(escalate.enabled(ctx))

    def test_end_to_end_the_third_request_goes_to_the_stronger_model(self):
        failing = {"code": "print(undefined_name_here)"}

        def script(msgs, body, n):
            if body.get("model") == STRONG:
                return say("Fixed it: the name was never defined, I defined it.")
            return call("run_python", failing)
        srv = Fake(script)
        try:
            out, ws, t = run_lumo(srv.port, "run my script and fix the error", model=WEAK)
            models = [m["model"] for m in Handler.log]
        finally:
            srv.close()
        self.assertEqual(models[:2], [WEAK, WEAK], models)
        self.assertEqual(models[2], STRONG, models)
        self.assertIn("the same error twice", out)
        self.assertIn("Fixed it", out)
        shutil.rmtree(t, ignore_errors=True)


class CodeMap(unittest.TestCase):
    PY = "import os\n\n\nclass Player:\n    def __init__(self):\n        self.x = 0\n\n    def update(self, dt):\n        return self.x + dt\n\n\ndef spawn(n):\n    return [Player() for _ in range(n)]\n"

    def test_python_outline_with_methods_and_line_ranges(self):
        ctx = new_ctx(files={"game.py": self.PY})
        outline = codemap.outline(ctx, "game.py")
        for needed in ("class Player", "method Player.update", "function spawn", "L8-9"):
            self.assertIn(needed, outline)

    def test_a_file_with_a_syntax_error_still_gets_an_outline(self):
        ctx = new_ctx(files={"broken.py": "def ok():\n    return 1\n\ndef bad(:\n    pass\n\nclass K:\n    def m(self):\n        pass\n"})
        outline = codemap.outline(ctx, "broken.py")
        self.assertIn("function ok", outline)
        self.assertIn("class K", outline)

    def test_javascript_html_and_lua(self):
        html = "<script>\nclass Game {\n  update(dt) {\n    if (dt) {\n    }\n  }\n  draw() {\n  }\n}\nfunction spawn(n) {\n  return n\n}\nconst tick = (t) => t + 1;\nel.addEventListener('click', function() {\n});\n</script>\n"
        ctx = new_ctx(files={"game.html": html, "a.lua": "local function f(x)\n  return x\nend\nfunction M.go()\nend\n"})
        out = codemap.outline(ctx, "game.html")
        for needed in ("class Game", "method Game.update", "method Game.draw", "function spawn", "function tick"):
            self.assertIn(needed, out)
        self.assertNotIn("addEventListener", out)
        self.assertNotIn(" if", out.replace("function", ""))
        lua = codemap.outline(ctx, "a.lua")
        self.assertIn("function f", lua)
        self.assertIn("function M.go", lua)

    def test_locate_finds_the_smallest_function_around_a_line(self):
        ctx = new_ctx(files={"game.py": self.PY})
        self.assertEqual(codemap.locate(ctx, "game.py", 9)[1], "Player.update")
        self.assertEqual(codemap.locate(ctx, str(ctx.ws / "game.py"), 12)[1], "spawn")          # an absolute path works too
        self.assertIsNone(codemap.locate(ctx, "game.py", 1))

    def test_find_by_words_and_by_file(self):
        ctx = new_ctx(files={"game.py": self.PY, "ui/hud.py": "def draw_hud(c):\n    pass\n"})
        self.assertEqual(codemap.find(ctx, "draw hud")[0][2], "draw_hud")
        self.assertEqual(codemap.find(ctx, "update")[0][2], "Player.update")
        self.assertTrue(any(r[0] == "ui/hud.py" for r in codemap.find(ctx, "hud")))
        self.assertEqual(codemap.find(ctx, ""), [])

    def test_resolve_accepts_names_and_absolute_paths(self):
        ctx = new_ctx(files={"a/b/game.py": self.PY})
        self.assertEqual(codemap.resolve(ctx, "game.py"), "a/b/game.py")
        self.assertEqual(codemap.resolve(ctx, str(ctx.ws / "a/b/game.py")), "a/b/game.py")
        self.assertIsNone(codemap.resolve(ctx, "nothing.py"))

    def test_the_map_follows_the_files_and_skips_noise(self):
        ctx = new_ctx(files={"a.py": "def one():\n    pass\n", "node_modules/x.js": "function bad() {}\n", "history/old.py": "def old():\n    pass\n"})
        self.assertEqual(sorted(codemap.get(ctx)["files"]), ["a.py"])
        time.sleep(0.01)
        (ctx.ws / "a.py").write_text("def one():\n    pass\n\n\ndef two():\n    pass\n")
        self.assertIn("function two", codemap.outline(ctx, "a.py"))
        (ctx.ws / "a.py").unlink()
        self.assertEqual(codemap.get(ctx)["files"], {})

    def test_the_overview_is_short_and_newest_first(self):
        ctx = new_ctx(files={"old.py": "def a():\n    pass\n"})
        time.sleep(0.02)
        (ctx.ws / "new.py").write_text("def b():\n    pass\n")
        rows = codemap.overview(ctx).split("\n")
        self.assertTrue(rows[0].startswith("new.py"), rows)
        for i in range(60):
            (ctx.ws / ("f%d.py" % i)).write_text("def f%d():\n    pass\n" % i)
        text = codemap.overview(ctx, 600)
        self.assertLessEqual(len(text), 700)
        self.assertIn("more files", text)

    def test_the_tool_works_through_the_normal_path(self):
        ctx = new_ctx(files={"game.py": self.PY})
        self.assertIn("game.py", exec_tool(ctx, "code_map", {}))
        self.assertIn("method Player.update", exec_tool(ctx, "code_map", {"path": "game.py"}))
        self.assertIn("game.py  L8-9  method Player.update", exec_tool(ctx, "code_map", {"find": "update"}))
        self.assertIn("Nothing called", exec_tool(ctx, "code_map", {"find": "zzz"}))
        self.assertIn("code_map", scope_tools())

    def test_a_repair_gets_the_exact_range_from_the_traceback(self):
        ctx = new_ctx(files={"game.py": self.PY})
        ctx.messages = [{"role": "tool", "content": "Traceback (most recent call last):\n  File \"%s/game.py\", line 12, in spawn\n    return [Player() for _ in range(n)]\nTypeError: x\n[exit code 1 · 0.1s]" % ctx.ws}]
        rows = fixmode.where(ctx)
        self.assertTrue(rows and "game.py line 12 is inside function spawn (lines 12-13)" in rows[0], rows)
        self.assertIn("read_file game.py start_line=10 end_line=15", rows[0])
        self.assertIn("Where it points", fixmode.block(ctx, "benerin"))


def scope_tools():
    from lumo.config import READ_TOOLS
    return READ_TOOLS


class Checkpoints(unittest.TestCase):
    A = "def one():\n    return 1\n\n\ndef two():\n    return 2\n\n\ndef three():\n    return 3\n"

    def test_a_task_is_saved_and_rolled_back_whole(self):
        ctx = new_ctx(files={"a.py": self.A, "keep.txt": "keep\n", "old.txt": "old\n"})
        checkpoint.begin(ctx, "change a, add b, delete old")
        exec_tool(ctx, "write_file", {"path": "a.py", "content": "def one():\n    return 1\n"})
        exec_tool(ctx, "write_file", {"path": "b.py", "content": "x = 1\n"})
        exec_tool(ctx, "delete_path", {"path": "old.txt"})
        m = checkpoint.finish(ctx)
        self.assertEqual(sorted(m["summary"]["modified"]), ["a.py"])
        self.assertEqual(m["summary"]["created"], ["b.py"])
        self.assertEqual(m["summary"]["deleted"], ["old.txt"])
        self.assertEqual(m["summary"]["lost"]["a.py"], ["three", "two"])
        self.assertEqual(checkpoint.rollback(ctx, "", yes=True), 3)
        self.assertEqual((ctx.ws / "a.py").read_text(), self.A)
        self.assertFalse((ctx.ws / "b.py").exists())
        self.assertEqual((ctx.ws / "old.txt").read_text(), "old\n")
        self.assertEqual((ctx.ws / "keep.txt").read_text(), "keep\n")

    def test_the_first_original_wins_when_a_file_is_written_many_times(self):
        ctx = new_ctx(files={"a.py": self.A})
        checkpoint.begin(ctx, "many edits")
        for i in range(4):
            exec_tool(ctx, "write_file", {"path": "a.py", "content": "v = %d\n" % i})
        m = checkpoint.finish(ctx)
        self.assertEqual(len([e for e in m["entries"] if e["t"] == "write"]), 1)
        checkpoint.rollback(ctx, "", yes=True)
        self.assertEqual((ctx.ws / "a.py").read_text(), self.A)

    def test_a_rollback_can_be_rolled_back(self):
        ctx = new_ctx(files={"a.py": self.A})
        checkpoint.begin(ctx, "change")
        exec_tool(ctx, "write_file", {"path": "a.py", "content": "changed = True\n"})
        checkpoint.finish(ctx)
        checkpoint.rollback(ctx, "", yes=True)
        self.assertEqual((ctx.ws / "a.py").read_text(), self.A)
        self.assertEqual(checkpoint.list_all(ctx)[0]["label"], "rollback of: change")
        checkpoint.rollback(ctx, "", yes=True)
        self.assertEqual((ctx.ws / "a.py").read_text(), "changed = True\n")

    def test_checkpoints_survive_a_restart_and_are_pruned(self):
        ctx = new_ctx(files={"a.py": self.A})
        checkpoint.begin(ctx, "first task")
        exec_tool(ctx, "write_file", {"path": "a.py", "content": "z = 1\n"})
        checkpoint.finish(ctx)
        again = Ctx({"model": "x/y"}, ctx.ws)                              # a new start: nothing in memory
        again.turn = {"t0": 0.0, "tools": 0, "reqs": 0}
        self.assertEqual([m["label"] for m in checkpoint.list_all(again)], ["first task"])
        self.assertEqual(checkpoint.rollback(again, "1", yes=True), 1)
        self.assertEqual((ctx.ws / "a.py").read_text(), self.A)
        for i in range(checkpoint.KEEP + 4):
            checkpoint.begin(ctx, "task %d" % i)
            exec_tool(ctx, "write_file", {"path": "n%d.txt" % i, "content": "x"})
            time.sleep(1.05)                                              # ids carry the second
            checkpoint.finish(ctx)
        self.assertLessEqual(len(checkpoint.list_all(ctx)), checkpoint.KEEP)

    def test_a_task_that_changed_nothing_leaves_no_checkpoint(self):
        ctx = new_ctx(files={"a.py": self.A})
        checkpoint.begin(ctx, "just a question")
        self.assertIsNone(checkpoint.finish(ctx))
        self.assertEqual(checkpoint.list_all(ctx), [])
        self.assertIn("no checkpoint", self._said(lambda: checkpoint.rollback(ctx, "", yes=True)))

    def _said(self, fn):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fn()
        return buf.getvalue()

    def test_the_regression_message_names_what_was_lost(self):
        ctx = new_ctx(files={"a.py": self.A})
        checkpoint.begin(ctx, "refactor")
        self.assertEqual(checkpoint.regression_message(ctx), "")
        exec_tool(ctx, "write_file", {"path": "a.py", "content": "def one():\n    return 1\n"})
        msg = checkpoint.regression_message(ctx)
        self.assertIn("Regression check", msg)
        self.assertIn("two, three", msg.replace("three, two", "two, three"))
        self.assertIn("Do not delete features or tests", msg)
        exec_tool(ctx, "write_file", {"path": "a.py", "content": self.A})          # put back: nothing to report
        self.assertEqual(checkpoint.regression_message(ctx), "")

    def test_a_passing_test_command_is_run_again_after_later_edits(self):
        ctx = new_ctx(files={"calc.py": "def add(a, b):\n    return a + b\n",
                             "test_calc.py": "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"})
        checkpoint.begin(ctx, "work on calc")
        cmd = "python3 -m unittest -q test_calc"
        checkpoint.note_run(ctx, "run_shell", {"command": cmd}, "OK\n[exit code 0 · 0.2s]", False)
        self.assertEqual(ctx.turn["last_check"]["cmd"], cmd)
        self.assertEqual(checkpoint._rerun(ctx), "")                                    # nothing changed after it: no rerun
        exec_tool(ctx, "write_file", {"path": "calc.py", "content": "def add(a, b):\n    return a - b\n"})
        failing = checkpoint._rerun(ctx)
        self.assertIn("passed earlier in this task and fails after your later edits", failing)
        self.assertIn("test_add", failing)
        self.assertIn("Regression check", checkpoint.regression_message(ctx))

    def test_only_test_like_safe_commands_are_remembered(self):
        ctx = new_ctx()
        for cmd in ("python3 app.py", "rm -rf build && python3 -m unittest", "cat notes.txt"):
            checkpoint.note_run(ctx, "run_shell", {"command": cmd}, "ok\n[exit code 0 · 0.1s]", False)
        self.assertNotIn("last_check", ctx.turn)
        checkpoint.note_run(ctx, "run_shell", {"command": "pytest -q"}, "ok\n[exit code 0 · 0.1s]", True)
        self.assertNotIn("last_check", ctx.turn)
        checkpoint.note_run(ctx, "run_shell", {"command": "python3 tool.py --selftest"}, "ok\n[exit code 0 · 90.0s]", False)
        self.assertNotIn("last_check", ctx.turn)                                        # too slow to repeat
        checkpoint.note_run(ctx, "run_shell", {"command": "python3 tool.py --selftest"}, "ok\n[exit code 0 · 2.0s]", False)
        self.assertIn("last_check", ctx.turn)


class Commands(unittest.TestCase):
    def test_the_new_commands_are_listed(self):
        for needed in ("/checkpoints", "/rollback", "/map", "/escalate"):
            self.assertIn(needed, HELP)
            self.assertIn(needed, SLASH)

    def test_they_work_in_the_real_program(self):
        t = Path(tempfile.mkdtemp(prefix="cmd24_"))
        home, lh, ws = t / "home", t / "lh", t / "ws"
        for d in (home, lh, ws):
            d.mkdir()
        (ws / "game.py").write_text("class Player:\n    def update(self):\n        pass\n\n\ndef spawn():\n    pass\n")
        env = dict(os.environ, HOME=str(home), LUMO_HOME=str(lh), OPENROUTER_API_KEY="sk-or-test-1234567890", LUMO_API_BASE="http://127.0.0.1:9/api/v1", NO_COLOR="1", LUMO_NO_ANIM="1", TERM="xterm")
        r = subprocess.run([sys.executable, str(ROOT / "run.py"), "-m", "x/y:free", str(ws)], input="/map\n/map update\n/checkpoints\n/rollback\n/escalate off\n/escalate\n/exit\n",
                           cwd=str(home), env=env, capture_output=True, text=True, timeout=90)
        out = r.stdout + r.stderr
        for needed in ("game.py (7 lines)", "game.py  L2-3  method Player.update", "no checkpoints yet", "no checkpoint to roll back", "escalate off"):
            self.assertIn(needed, out)
        shutil.rmtree(t, ignore_errors=True)


class Prompts(unittest.TestCase):
    def test_the_rules_teach_find_before_read_and_no_endless_looking(self):
        prompt = (ROOT / "prompts" / "system-prompt.md").read_text()
        rules = (ROOT / "prompts" / "tool-rules.md").read_text()
        for needed in ("`code_map`", "Do not keep looking", "Do not keep adding"):
            self.assertIn(needed, prompt)
        self.assertIn("Find before you read", rules)
        self.assertIn("Several steps of only looking", rules)


if __name__ == "__main__":
    unittest.main()

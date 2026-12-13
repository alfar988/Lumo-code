"""MCP client: connects Lumo to MCP servers (stdio or Streamable HTTP) and registers their tools.

Config: mcp.json in Lumo's home folder, the usual "mcpServers" format. The workspace is never read for it,
because a server entry runs a program on this machine.
"""
import atexit
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

from lumo.config import HOME_DIR, VERSION
from lumo.state import ToolError, ask
from lumo.tools.registry import TOOLS
from lumo.ui import C_VIO, dim, err, ok, out, warn

CONFIG = HOME_DIR / "mcp.json"
PROTOCOL = "2025-06-18"
SERVERS = {}


class Server:
    def __init__(self, name, spec):
        self.name, self.spec, self.url = name, spec, spec.get("url")
        self.timeout = spec.get("timeout", 120)
        self.proc = self.session = self.protocol = None
        self.ids, self.tools, self.q = 0, [], queue.Queue()
        self.lock = threading.Lock()

    def start(self):
        if not self.url:
            cmd = os.path.expanduser(os.path.expandvars(self.spec["command"]))
            args = [os.path.expandvars(str(a)) for a in self.spec.get("args", [])]
            env = dict(os.environ, **{k: str(v) for k, v in self.spec.get("env", {}).items()})
            self.proc = subprocess.Popen([shutil.which(cmd) or cmd] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env, start_new_session=os.name != "nt")
            threading.Thread(target=self._read, daemon=True).start()
        res = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                          "clientInfo": {"name": "lumo-code", "version": VERSION}}, 60)
        self.protocol = res.get("protocolVersion", PROTOCOL)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        cursor = None
        while True:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {}, 60)
            self.tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc.terminate()

    def _read(self):
        for line in self.proc.stdout:
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue                      # log noise on stdout
            if isinstance(msg, dict):
                self.q.put(msg)
        self.q.put(None)                      # the server exited

    def send(self, msg):
        if self.url:
            return self._post(msg)
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ToolError("MCP server '%s' exited" % self.name)

    def _post(self, msg):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "User-Agent": "lumo-code/" + VERSION}
        headers.update({k: os.path.expandvars(str(v)) for k, v in self.spec.get("headers", {}).items()})
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        req = urllib.request.Request(self.url, json.dumps(msg).encode("utf-8"), headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            self.session = r.headers.get("Mcp-Session-Id") or self.session
            if "id" not in msg:
                return None
            if "text/event-stream" not in r.headers.get("Content-Type", ""):
                return json.loads(r.read())
            for line in r:
                if line.startswith(b"data:"):
                    try:
                        m = json.loads(line[5:])
                    except ValueError:
                        continue
                    if m.get("id") == msg["id"] and "method" not in m:
                        return m
        raise ToolError("MCP stream ended without a reply")

    def request(self, method, params, timeout=None):
        with self.lock:
            self.ids += 1
            msg = {"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params}
            reply = self.send(msg)
            if not self.url:
                reply = self._wait(self.ids, timeout or self.timeout)
        if "error" in reply:
            raise ToolError(reply["error"].get("message", "MCP error"))
        return reply.get("result") or {}

    def _wait(self, rid, timeout):
        end = time.time() + timeout
        while True:
            try:
                m = self.q.get(timeout=max(0, end - time.time()))
            except queue.Empty:
                raise ToolError("no reply from MCP server '%s' after %ss" % (self.name, timeout))
            if m is None:
                self.q.put(None)
                raise ToolError("MCP server '%s' exited" % self.name)
            if "method" in m:
                if "id" in m:                 # a request from the server: answer ping, refuse the rest
                    body = {"result": {}} if m["method"] == "ping" else {"error": {"code": -32601, "message": "not supported"}}
                    self.send(dict(jsonrpc="2.0", id=m["id"], **body))
            elif m.get("id") == rid:
                return m

    def call(self, tool, args):
        res = self.request("tools/call", {"name": tool, "arguments": args})
        parts = []
        for c in res.get("content") or []:
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif c.get("type") == "resource":
                r = c.get("resource") or {}
                parts.append(r.get("text") or r.get("uri", ""))
            else:
                parts.append("[%s content omitted: Lumo reads text only]" % c.get("type"))
        text = "\n".join(parts) or json.dumps(res.get("structuredContent") or {}, ensure_ascii=False)
        if res.get("isError"):
            raise ToolError(text)
        return text


def _safe(text):
    return re.sub(r"[^a-zA-Z0-9_-]", "_", text)


def names():
    return [n for n in TOOLS if n.startswith("mcp__")]


def _register(srv, t):
    from lumo.toolrun import TOOL_META
    name = _safe("mcp__%s__%s" % (srv.name, t["name"]))[:64]
    params = dict(t.get("inputSchema") or {})
    params.pop("$schema", None)
    params["type"] = "object"
    params.setdefault("properties", {})

    def run(args, ctx, remote=t["name"], bare=not params["properties"]):
        if bare:                              # slim_schemas adds "reason" to empty schemas
            args = {k: v for k, v in args.items() if k != "reason"}
        allowed, why = ask(ctx, "MCP " + srv.name, remote, [json.dumps(args, ensure_ascii=False)[:200]])
        if not allowed:
            return "DENIED: the user refused this call. " + why
        return srv.call(remote, args)

    TOOLS[name] = {"fn": run, "schema": {"type": "function", "function": {
        "name": name, "description": t.get("description") or t["name"], "parameters": params}}}
    TOOL_META[name] = ("MCP", C_VIO)


def load():
    if not CONFIG.exists():
        return {}
    return json.loads(CONFIG.read_text(encoding="utf-8")).get("mcpServers", {})


def stop():
    for srv in SERVERS.values():
        srv.stop()
    SERVERS.clear()
    for n in names():
        TOOLS.pop(n)


def start():
    stop()
    try:
        servers = list(load().items())
    except (OSError, ValueError, AttributeError) as e:
        out("  " + warn("! mcp.json is broken: %s" % e))
        return
    for name, spec in servers:
        srv = None
        try:
            if spec.get("disabled"):
                continue
            srv = Server(name, spec)
            srv.start()
            for t in srv.tools:
                _register(srv, t)
        except Exception as e:
            if srv:
                srv.stop()
            out("  " + err("✗ ") + "MCP %s: %s" % (name, e))
            continue
        SERVERS[name] = srv
        out("  " + ok("✓ ") + "MCP %s " % name + dim("(%d tools)" % len(srv.tools)))


def prompt_note():
    if not SERVERS:
        return ""
    return ("## Connected apps (MCP)\n" + "\n".join("- %s: tools mcp__%s__*" % (n, _safe(n)) for n in SERVERS) +
            "\nWhen the request is about one of these apps, work inside it with these tools instead of writing local files.")


def add_roblox():
    if sys.platform == "darwin":
        spec = {"command": "/Applications/RobloxStudio.app/Contents/MacOS/StudioMCP"}
    elif os.name == "nt" or "microsoft" in platform.release().lower():      # Windows or WSL
        spec = {"command": "cmd.exe", "args": ["/c", "%LOCALAPPDATA%\\Roblox\\mcp.bat"]}
    else:
        out("  " + warn("! Roblox Studio only runs on Windows/macOS.") +
            dim(" Expose its MCP over HTTP from that PC, then add {\"url\": ...} to %s" % CONFIG))
        return
    data = {"mcpServers": load()}
    data["mcpServers"]["Roblox_Studio"] = spec
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(data, indent=2), encoding="utf-8")
    start()


def command(args):
    sub = args[0].lower() if args else ""
    try:
        if sub == "roblox":
            add_roblox()
        elif sub == "reload":
            start()
        else:
            for n, s in SERVERS.items():
                out("  %s %s" % (n, dim(", ".join(t["name"] for t in s.tools))))
            if not SERVERS:
                out("  " + dim("No MCP server connected."))
            out("  " + dim("config: %s  ·  /mcp roblox  ·  /mcp reload" % CONFIG))
    except (OSError, ValueError, AttributeError) as e:
        out("  " + warn("! mcp.json: %s" % e))


atexit.register(stop)

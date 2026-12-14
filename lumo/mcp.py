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
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlparse

from lumo import mcp_auth
from lumo.config import HOME_DIR, VERSION
from lumo.state import ToolError, ask
from lumo.ui import rl
from lumo.tools.registry import TOOLS
from lumo.ui import C_VIO, dim, err, ok, out, warn

CONFIG = HOME_DIR / "mcp.json"
PROTOCOL = "2025-06-18"
SERVERS = {}
READONLY = set()                              # tools the server marks as read-only: no permission question, usable while planning
APP = re.compile(r"\b(roblox|rustudio|studio|rblx|explorer|place|map|game|mcp|serverscriptservice|startergui|replicatedstorage)\b", re.I)


def mentions(text):
    """True when a message is about an app Lumo can be connected to."""
    return bool(APP.search(text or ""))


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Keeps the POST on 307/308 to the same host (servers often move /mcp to /mcp/)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code in (307, 308) and urlparse(newurl).netloc == urlparse(req.full_url).netloc:
            return urllib.request.Request(newurl, req.data, dict(req.header_items()), method=req.get_method())
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302


OPEN = urllib.request.build_opener(_Redirect).open


class Server:
    def __init__(self, name, spec):
        self.name, self.spec, self.url = name, spec, spec.get("url")
        self.timeout = spec.get("timeout", 120)
        self.proc = self.session = self.protocol = self.endpoint = None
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
        elif urlparse(self.url).path.rstrip("/").endswith("/sse"):
            self._open_sse()
        hello = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "lumo-code", "version": VERSION}}
        wait = 30 if self.url else 60
        try:
            res = self.request("initialize", hello, wait)
        except urllib.error.HTTPError as e:
            if self.endpoint or e.code not in (400, 404, 405):
                raise
            self._open_sse()                  # an older server that only speaks HTTP+SSE
            res = self.request("initialize", hello, wait)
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

    def send(self, msg, timeout=None):
        if self.url:
            return self._post(msg, timeout or self.timeout)
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ToolError("MCP server '%s' exited" % self.name)

    def _headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "User-Agent": "lumo-code/" + VERSION}
        headers.update({k: os.path.expandvars(str(v)) for k, v in self.spec.get("headers", {}).items()})
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        if not any(k.lower() == "authorization" for k in headers) and mcp_auth.token(self.url):
            headers["Authorization"] = "Bearer " + mcp_auth.token(self.url)
        return headers

    def _open_sse(self):
        stream = OPEN(urllib.request.Request(self.url, headers=dict(self._headers(), Accept="text/event-stream")), timeout=3600)
        ready = threading.Event()
        threading.Thread(target=self._read_sse, args=(stream, ready), daemon=True).start()
        if not ready.wait(30) or not self.endpoint:
            raise ToolError("the server sent no SSE endpoint")

    def _read_sse(self, stream, ready):
        event = "message"
        try:
            for raw in stream:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    event = "message"
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:") and event == "endpoint":
                    self.endpoint = urljoin(self.url, line[5:].strip())
                    ready.set()
                elif line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:])
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        self.q.put(msg)
        except (OSError, ValueError):
            pass
        ready.set()
        self.q.put(None)

    def _post(self, msg, timeout, retry=True):
        req = urllib.request.Request(self.endpoint or self.url, json.dumps(msg).encode("utf-8"), self._headers())
        try:
            response = OPEN(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry and mcp_auth.refresh(self.url):
                return self._post(msg, timeout, False)
            raise
        with response as r:
            if self.endpoint:
                return None                   # HTTP+SSE: the reply arrives on the stream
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
            reply = self.send(msg, timeout)
            if not self.url or self.endpoint:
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

    readonly = bool((t.get("annotations") or {}).get("readOnlyHint"))
    if readonly:
        READONLY.add(name)

    def run(args, ctx, remote=t["name"], bare=not params["properties"]):
        if bare:                              # slim_schemas adds "reason" to empty schemas
            args = {k: v for k, v in args.items() if k != "reason"}
        if not readonly:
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
    READONLY.clear()
    for n in names():
        TOOLS.pop(n)


def _connect(name, spec, login):
    srv = Server(name, spec)
    try:
        srv.start()
        return srv
    except urllib.error.HTTPError as e:
        srv.stop()
        if e.code != 401 or not srv.url:
            raise
        if not (login and sys.stdin.isatty()):
            raise ToolError("sign-in needed: run /mcp reload")
        mcp_auth.login(srv.url, e.headers.get("WWW-Authenticate"))
    srv = Server(name, spec)
    try:
        srv.start()
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        raise ToolError("still 401: check the token, that the URL is the current Copy URL, "
                        "and that Rustudio is open with MCP on")
    return srv


def start(login=False):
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
            srv = _connect(name, spec, login)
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
    lines = []
    for n, srv in SERVERS.items():
        look = [t["name"] for t in srv.tools if re.search(r"tree|place_info|read_output|list_", t["name"])][:4]
        lines.append("- %s: %d tools named mcp__%s__*%s" % (n, len(srv.tools), _safe(n), "".join(
            (", to look around start with " if i == 0 else ", ") + _safe("mcp__%s__%s" % (n, x)) for i, x in enumerate(look))))
    return ("## Connected apps (MCP): you are connected LIVE right now\n" + "\n".join(lines) +
            "\nThese tools read and change the user's real open project in that app. This is not a simulation, and the "
            "workspace-only file rule does not apply to them. When the user asks what is in their Studio, game or place, or "
            "asks to make or fix something there, CALL the tools first and answer from their results. Never say you cannot see "
            "or access it, and never claim a change that no tool call confirmed. Work inside the app, not in local files.")


def ensure(text):
    """A request about a connected app while its server is not connected: connect now, asking for sign-in if needed."""
    try:
        missing = [n for n, spec in load().items() if n not in SERVERS and not spec.get("disabled")]
    except (OSError, ValueError, AttributeError):
        return
    if missing and mentions(text):
        start(login=True)


def add_roblox(url=""):
    """Asks for the MCP server URL, so it works on a phone too. Enter alone uses a Studio on this computer."""
    local = sys.platform == "darwin" or os.name == "nt" or "microsoft" in platform.release().lower()
    if not url:
        out("  " + dim("Paste your Roblox MCP server URL." + ("  (Enter = Studio on this computer)" if local else "")))
        try:
            url = input(rl("  MCP URL \u203a "))
        except (EOFError, KeyboardInterrupt):
            return out("")
    url = url.strip().strip("\"'<>")
    if url.lower().startswith(("http://", "https://")):
        spec = {"url": url}
    elif url or not local:
        return out("  " + warn("! cancelled: the URL must start with http:// or https://"))
    elif sys.platform == "darwin":
        spec = {"command": "/Applications/RobloxStudio.app/Contents/MacOS/StudioMCP"}
    else:
        spec = {"command": "cmd.exe", "args": ["/c", "%LOCALAPPDATA%\\Roblox\\mcp.bat"]}
    data = {"mcpServers": load()}
    data["mcpServers"]["Roblox_Studio"] = spec
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(data, indent=2), encoding="utf-8")
    start(login=True)
    if "Roblox_Studio" not in SERVERS:
        out("  " + dim("URL saved. Check the server, then /mcp reload, or /mcp roblox with a new URL."))


def command(args):
    sub = args[0].lower() if args else ""
    try:
        if sub == "roblox":
            add_roblox(args[1] if len(args) > 1 else "")
        elif sub == "reload":
            start(login=True)
        else:
            for n, s in SERVERS.items():
                out("  %s %s" % (n, dim(", ".join(t["name"] for t in s.tools))))
            if not SERVERS:
                out("  " + dim("No MCP server connected."))
            out("  " + dim("config: %s  ·  /mcp roblox  ·  /mcp reload" % CONFIG))
    except (OSError, ValueError, AttributeError) as e:
        out("  " + warn("! mcp.json: %s" % e))


atexit.register(stop)

"""Sign-in for MCP servers that answer 401: a pasted token, or OAuth 2.1 in the browser
(discovery, dynamic registration, PKCE, refresh). Tokens live in mcp_auth.json in Lumo's home folder."""
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from lumo.config import HOME_DIR
from lumo.state import ToolError
from lumo.ui import dim, out

STORE = HOME_DIR / "mcp_auth.json"


def _all():
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def token(url):
    return _all().get(url, {}).get("access_token")


def _save(url, auth):
    store = _all()
    store[url] = auth
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(store), encoding="utf-8")
    os.chmod(STORE, 0o600)


def _json(url, data=None, form=False):
    headers = {"User-Agent": "lumo-code", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urlencode(data) if form else json.dumps(data)).encode("utf-8")
    with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=30) as r:
        return json.load(r)


def _first(urls):
    for url in urls:
        try:
            return _json(url)
        except (OSError, ValueError):
            pass


def _discover(url, challenge):
    u = urlparse(url)
    origin = "%s://%s" % (u.scheme, u.netloc)
    found = re.search(r'resource_metadata="([^"]+)"', challenge or "")
    prm = _first(([found.group(1)] if found else []) +
                 [origin + "/.well-known/oauth-protected-resource" + u.path.rstrip("/"),
                  origin + "/.well-known/oauth-protected-resource"]) or {}
    server = (prm.get("authorization_servers") or [origin])[0].rstrip("/")
    s = urlparse(server)
    base = "%s://%s" % (s.scheme, s.netloc)
    meta = _first([base + "/.well-known/oauth-authorization-server" + s.path,
                   server + "/.well-known/openid-configuration",
                   base + "/.well-known/oauth-authorization-server"])
    if not meta or "registration_endpoint" not in meta:
        raise ToolError("this server has no browser sign-in; run /mcp reload and paste its token")
    return prm, meta


def _grant(url, auth, params):
    params.update(client_id=auth["client_id"], resource=auth["resource"])
    if auth.get("client_secret"):
        params["client_secret"] = auth["client_secret"]
    reply = _json(auth["token_endpoint"], params, form=True)
    auth["access_token"] = reply["access_token"]
    auth["refresh_token"] = reply.get("refresh_token") or auth.get("refresh_token")
    _save(url, auth)


def refresh(url):
    auth = _all().get(url, {})
    if not auth.get("refresh_token"):
        return False
    try:
        _grant(url, auth, {"grant_type": "refresh_token", "refresh_token": auth["refresh_token"]})
    except (OSError, ValueError, KeyError):
        return False
    return True


def _open(link):
    opener = shutil.which("termux-open-url") or shutil.which("xdg-open") or shutil.which("open")
    if opener:
        subprocess.Popen([opener, link], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(link)


def _browser(url, challenge):
    prm, meta = _discover(url, challenge)
    got, done = {}, threading.Event()

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"OK. Go back to Lumo Code.")
            if "code" in query or "error" in query:
                got.update(query)
                done.set()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Callback)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        redirect = "http://127.0.0.1:%d/callback" % server.server_port
        client = _json(meta["registration_endpoint"], {
            "client_name": "Lumo Code", "redirect_uris": [redirect], "response_types": ["code"],
            "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": "none"})
        auth = {"client_id": client["client_id"], "client_secret": client.get("client_secret"),
                "token_endpoint": meta["token_endpoint"], "resource": prm.get("resource", url)}
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
        query = {"response_type": "code", "client_id": auth["client_id"], "redirect_uri": redirect, "state": state,
                 "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
                 "code_challenge_method": "S256", "resource": auth["resource"]}
        if prm.get("scopes_supported"):
            query["scope"] = " ".join(prm["scopes_supported"])
        endpoint = meta["authorization_endpoint"]
        link = endpoint + ("&" if "?" in endpoint else "?") + urlencode(query)
        out("  " + dim("Approve in the browser (Ctrl+C cancels). If it did not open, open this link:"))
        out("  " + link)
        _open(link)
        done.wait(300)
    finally:
        server.shutdown()
        server.server_close()
    if got.get("state") != state or "code" not in got:
        raise ToolError("sign-in failed: " + got.get("error", "no answer from the browser"))
    _grant(url, auth, {"grant_type": "authorization_code", "code": got["code"],
                       "redirect_uri": redirect, "code_verifier": verifier})


def login(url, challenge):
    """Stores a token for url; raises ToolError when the person cancels or sign-in fails."""
    out("  This server needs sign-in.")
    out("  " + dim("Paste its token (Rustudio: MCP > General > Copy Token),"))
    out("  " + dim("or just press Enter to sign in with the browser."))
    try:
        pasted = getpass.getpass("  Token (hidden) > ").strip()
        if pasted:
            _save(url, {"access_token": re.sub(r"(?i)^bearer\s+", "", pasted)})
        else:
            _browser(url, challenge)
    except (EOFError, KeyboardInterrupt):
        raise ToolError("sign-in cancelled")

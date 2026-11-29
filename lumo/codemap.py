"""A map of the workspace's code, built without the model: every code file with its functions, classes and the lines they span.

The model gets it through the code_map tool and, for a repair, as a pointer ("line 42 is inside Player.update, lines 22-40"). That sends it
straight to the right function with read_file(start_line, end_line) instead of guessing file names or reading whole files. The map is rebuilt
file by file when a file's size or time changes, so it costs nothing to ask again.
"""

import ast
import os
import re
import time
from pathlib import Path

from lumo.config import HISTORY_DIRNAME, IGNORE_DIRS

KINDS = {".py": "py", ".js": "js", ".mjs": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".html": "js", ".htm": "js", ".lua": "lua", ".luau": "lua"}
SKIP_DIRS = set(IGNORE_DIRS) | {HISTORY_DIRNAME, "videos", "sounds", "__MACOSX", ".pytest_cache", "site-packages"}
MAX_FILES = 600
MAX_BYTES = 600_000
BUDGET_S = 4.0

_JS_FUNC = re.compile(r"^[ \t]*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(", re.M)
_JS_ARROW = re.compile(r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)", re.M)
_JS_CLASS = re.compile(r"^[ \t]*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)
_JS_METHOD = re.compile(r"^[ \t]+(?:static\s+|async\s+|get\s+|set\s+)*([A-Za-z_$][\w$]*)\s*\(([\w\s,=.{}\[\]$]*)\)\s*\{\s*$", re.M)
_NOT_METHODS = {"if", "for", "while", "switch", "catch", "function", "return", "else", "with", "do", "try", "typeof", "await"}
_LUA_FUNC = re.compile(r"^[ \t]*(?:local\s+)?function\s+([A-Za-z_][\w.:]*)\s*\(", re.M)
_PY_FUNC = re.compile(r"^([ \t]*)(?:async\s+)?def\s+([A-Za-z_]\w*)", re.M)
_PY_CLASS = re.compile(r"^([ \t]*)class\s+([A-Za-z_]\w*)", re.M)


def _line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def _nlines(text):
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


def _py_symbols(text):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return _py_regex_symbols(text)             # a file with a syntax error still gets its outline: that is the file to repair
    syms = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                syms.append(("method" if prefix else "function", prefix + ch.name, start, ch.end_lineno or ch.lineno))
            elif isinstance(ch, ast.ClassDef):
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                syms.append(("class", prefix + ch.name, start, ch.end_lineno or ch.lineno))
                walk(ch, prefix + ch.name + ".")
            elif isinstance(ch, (ast.If, ast.Try, ast.With, ast.For, ast.While)) and not prefix:
                walk(ch, prefix)

    walk(tree, "")
    return sorted(syms, key=lambda s: s[2])


def _spans(found, total_lines):
    """found: [(line, indent, kind, name)] -> [(kind, name, start, end)] where a symbol ends before the next one at the same or a shallower indent."""
    found = sorted(set(found))
    res, classes = [], []
    for i, (line, indent, kind, name) in enumerate(found):
        end = total_lines
        for line2, indent2, _k, _n in found[i + 1:]:
            if indent2 <= indent:
                end = max(line, line2 - 1)
                break
        while classes and classes[-1][1] >= indent:
            classes.pop()
        full = (classes[-1][0] + "." + name) if (classes and kind in ("method", "function")) else name
        if kind == "function" and classes and indent > classes[-1][1]:
            kind = "method"
        if kind == "class":
            classes.append((name, indent))
        res.append((kind, full, line, end))
    return res


def _py_regex_symbols(text):
    found = []
    for rx, kind in ((_PY_FUNC, "function"), (_PY_CLASS, "class")):
        for m in rx.finditer(text):
            found.append((_line_of(text, m.start()), len(m.group(1)), kind, m.group(2)))
    return _spans(found, _nlines(text))


def _js_symbols(text):
    found = []
    for rx, kind in ((_JS_FUNC, "function"), (_JS_ARROW, "function"), (_JS_CLASS, "class")):
        for m in rx.finditer(text):
            first = m.group(0)
            found.append((_line_of(text, m.start()), len(first) - len(first.lstrip(" \t")), kind, m.group(1)))
    for m in _JS_METHOD.finditer(text):
        if m.group(1) in _NOT_METHODS or "'" in m.group(2) or '"' in m.group(2):
            continue
        first = m.group(0)
        found.append((_line_of(text, m.start()), len(first) - len(first.lstrip(" \t")), "method", m.group(1)))
    return _spans(found, _nlines(text))


def _lua_symbols(text):
    found = []
    for m in _LUA_FUNC.finditer(text):
        first = m.group(0)
        found.append((_line_of(text, m.start()), len(first) - len(first.lstrip(" \t")), "function", m.group(1)))
    return _spans(found, _nlines(text))


def symbols_of(text, suffix):
    kind = KINDS.get((suffix or "").lower())
    if kind == "py":
        return _py_symbols(text)
    if kind == "js":
        return _js_symbols(text)
    if kind == "lua":
        return _lua_symbols(text)
    return []


def _scan_file(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    info = {"size": st.st_size, "mtime": st.st_mtime_ns, "lines": 0, "symbols": [], "skipped": ""}
    if st.st_size > MAX_BYTES:
        info["skipped"] = "large"
        return info
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    info["lines"] = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    try:
        info["symbols"] = symbols_of(text, os.path.splitext(str(path))[1])
    except Exception:
        info["symbols"] = []
    return info


def get(ctx):
    """The map: {"files": {rel: {size, mtime, lines, symbols: [(kind, name, start, end)], skipped}}, "truncated": bool}. Cached on the context."""
    cache = getattr(ctx, "_codemap", None)
    if not cache or cache["ws"] != str(ctx.ws):
        cache = ctx._codemap = {"ws": str(ctx.ws), "files": {}, "truncated": False}
    start, seen, count, stop = time.time(), set(), 0, False
    for dirpath, dirnames, filenames in os.walk(str(ctx.ws)):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if os.path.splitext(fn)[1].lower() not in KINDS:
                continue
            count += 1
            if count > MAX_FILES or time.time() - start > BUDGET_S:
                cache["truncated"], stop = True, True
                break
            p = os.path.join(dirpath, fn)
            r = os.path.relpath(p, str(ctx.ws)).replace(os.sep, "/")
            seen.add(r)
            try:
                st = os.stat(p)
            except OSError:
                continue
            old = cache["files"].get(r)
            if old and old["size"] == st.st_size and old["mtime"] == st.st_mtime_ns:
                continue
            info = _scan_file(p)
            if info:
                cache["files"][r] = info
        if stop:
            break
    if not stop:
        cache["truncated"] = False
        for r in [r for r in cache["files"] if r not in seen]:
            del cache["files"][r]
    return cache


def resolve(ctx, path):
    """The map key for a path given as a relative path, an absolute path or just a file name; None when it is not a mapped file."""
    files = get(ctx)["files"]
    p = str(path or "").strip().replace("\\", "/")
    if not p:
        return None
    ws = str(ctx.ws).replace("\\", "/").rstrip("/") + "/"
    if p.startswith(ws):
        p = p[len(ws):]
    p = p.lstrip("./") if p.startswith("./") else p
    if p in files:
        return p
    tail = [r for r in files if r.endswith("/" + p) or os.path.basename(r) == os.path.basename(p)]
    if len(tail) == 1:
        return tail[0]
    exact = [r for r in tail if r.endswith("/" + p)]
    return exact[0] if len(exact) == 1 else None


def locate(ctx, path, line):
    """(kind, name, start, end) of the smallest function or class around this line, or None."""
    r = resolve(ctx, path)
    if not r:
        return None
    best = None
    for kind, name, start, end in get(ctx)["files"][r]["symbols"]:
        if start <= int(line) <= end and (best is None or (end - start) < (best[3] - best[2])):
            best = (kind, name, start, end)
    return best


def find(ctx, query, limit=30):
    """Symbols whose name holds every word of the query, then files whose path does: [(rel, kind, name, start, end)]."""
    words = [w for w in re.split(r"[^A-Za-z0-9_$]+", str(query or "").lower()) if w]
    if not words:
        return []
    rows = []
    for r, f in get(ctx)["files"].items():
        for kind, name, start, end in f["symbols"]:
            low = name.lower()
            if all(w in low for w in words):
                rows.append((0 if low.split(".")[-1] == "".join(words) else 1, r, kind, name, start, end))
    rows.sort()
    out = [(r, k, n, s, e) for _o, r, k, n, s, e in rows]
    for r in get(ctx)["files"]:
        if all(w in r.lower() for w in words) and not any(x[0] == r for x in out):
            out.append((r, "file", os.path.basename(r), 1, get(ctx)["files"][r]["lines"]))
    return out[:limit]


def outline(ctx, path):
    r = resolve(ctx, path)
    if not r:
        return ""
    f = get(ctx)["files"][r]
    rows = ["%s  (%d lines)" % (r, f["lines"])]
    if f["skipped"]:
        rows.append("  too large to map; read it in parts with read_file(start_line, end_line)")
    for kind, name, start, end in f["symbols"]:
        rows.append("  L%d-%d  %s %s" % (start, end, kind, name))
    if len(rows) == 1 and not f["skipped"]:
        rows.append("  no functions or classes found")
    return "\n".join(rows)


def overview(ctx, max_chars=1800, max_files=40):
    """One line per file, newest first: path, size, and the names of its functions and classes."""
    cache = get(ctx)
    files = sorted(cache["files"].items(), key=lambda kv: -kv[1]["mtime"])
    rows, used = [], 0
    for r, f in files[:max_files]:
        names = [s[1] for s in f["symbols"] if s[0] in ("class", "function")][:10]
        row = "%s (%d lines)%s" % (r, f["lines"], (": " + ", ".join(names)) if names else "")
        if used + len(row) > max_chars:
            break
        rows.append(row)
        used += len(row) + 1
    more = len(files) - len(rows)
    if more > 0:
        rows.append("... +%d more files (code_map with path or find narrows it down)" % more)
    if cache["truncated"]:
        rows.append("(the workspace is big: only part of it was mapped)")
    return "\n".join(rows)


def render(ctx, path="", query="", limit=40):
    """The text of the code_map tool and of /map."""
    cache = get(ctx)
    if not cache["files"]:
        return "No code files found in this workspace."
    if query:
        hits = find(ctx, query, limit)
        if not hits:
            return "Nothing called '%s' in the mapped files (%d files). Try a shorter word." % (query, len(cache["files"]))
        return "\n".join("%s  L%d-%d  %s %s" % (r, s, e, k, n) for r, k, n, s, e in hits)
    if path:
        r = resolve(ctx, path)
        if r:
            return outline(ctx, r)
        p = str(path).strip().strip("/").replace("\\", "/")
        inside = sorted(r for r in cache["files"] if r.startswith(p + "/"))
        if not inside:
            return "'%s' is not a mapped code file or folder. Mapped: %s" % (path, ", ".join(sorted(cache["files"])[:8]))
        return "\n".join(outline(ctx, r) for r in inside[:limit])
    return overview(ctx, 3500, limit)


def show(ctx, arg):
    from lumo.ui import dim, out
    text = render(ctx, "" if not arg or " " in arg.strip() else (arg.strip() if resolve(ctx, arg.strip()) else ""), "" if not arg or resolve(ctx, arg.strip()) else arg.strip())
    for line in text.split("\n"):
        out("  " + (line if line.startswith(" ") else dim(line) if line.startswith(("...", "(")) else line))

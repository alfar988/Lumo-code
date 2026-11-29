"""The code_map tool: files, functions and classes with their line ranges, without reading the files."""

from lumo import codemap
from lumo.tools.registry import I, S, tool
from lumo.util import to_int


@tool("code_map", "List the code in the workspace WITHOUT reading it: files with their functions, classes and line ranges. No arguments: an overview, newest files first. "
                  "path: the outline of one file (or of the files in a folder). find: where a function, class or word is defined. Use it to go straight to the "
                  "right place, then read_file with start_line and end_line.",
      {"path": S("a file or folder; default: the whole workspace"), "find": S("a function, class or word to look for"),
       "limit": I("most rows to show, default 40")})
def t_code_map(a, ctx):
    return codemap.render(ctx, str(a.get("path") or "").strip(), str(a.get("find") or "").strip(), max(5, min(to_int(a.get("limit"), 40), 120)))

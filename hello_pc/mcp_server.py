"""hello-pc MCP server — expose the Windows automation hand to MCP hosts.

Run over stdio:

    python -m hello_pc.mcp_server

or, after `pip install -e ".[mcp]"`:

    hello-pc-mcp

Client config (Claude Desktop / Cursor / any MCP host):

    {
      "mcpServers": {
        "hello-pc": {
          "command": "python",
          "args": ["-m", "hello_pc.mcp_server"]
        }
      }
    }

The server wraps `hello_pc.hands.call(action, **kw)` in ONE tool entry
(`hello_pc`), matching the library's single-dispatcher design: one schema
for the model, 23 actions behind it. Read-only actions (the eyes) and
mutating actions (the hands) are listed separately in the tool description
so a host permission gate can allow the eyes first.
"""

from __future__ import annotations

import json
from typing import Any, Literal

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as e:  # pragma: no cover
    raise SystemExit(
        "hello-pc MCP server needs the 'mcp' package: pip install 'hello-pc[mcp]'"
    ) from e

from .hands import call

Action = Literal[
    # read-only (eyes)
    "screenshot", "windows", "find", "tree", "wait", "cursor", "scrape", "get_value",
    # mutating (hands)
    "click", "rclick", "type", "keys", "set_value", "drag", "scroll", "move",
    "launch", "open", "window", "multi", "notify",
    # clipboard
    "clip_read", "clip_write",
]

mcp = FastMCP(
    "hello-pc",
    instructions=(
        "Windows desktop automation hand (UI Automation). Call the `hello_pc` tool with "
        "action=<name> and params={...}. Prefer element refs from find/tree over x/y "
        "coordinates. Mutating actions accept observe=true plus expect=\"text\" (or "
        "expect_gone=true) and timeout=<sec> to wait for the UI to settle and return "
        "only a net diff."
    ),
)


@mcp.tool()
def hello_pc(action: Action, params: dict[str, Any] | None = None) -> str:
    """Control the Windows desktop through the hello-pc hand (Windows 10/11).

    `action` picks the operation; `params` carries its arguments (all optional unless noted).

    Read-only (eyes):
      windows    {keyword?, limit?=40}                    list top-level windows
      find       {value, by?="name"|"auto_id"|"class"|"type", fuzzy?=true, max_depth?=25,
                  limit?=30, budget?=8.0, ref?}           -> hits with short refs (e1, e2 ...)
      tree       {ref?, max_depth?=25, limit?=150}        expand the UIA control tree
      wait       {value, by?="name", timeout?=10.0, interval?=0.6, gone?=false, ref?}
      scrape     {ref?, name?, keyword?, limit?=500, max_depth?=25, budget?=10.0,
                  max_chars?=30000, dedupe?=true}         text inside a window/region
      get_value  {ref}                                    read a control's value
      cursor     {}                                       mouse position
      screenshot {region?=[x1,y1,x2,y2], ref?, name?}     saves a PNG, returns its path (not the image)

    Mutating (hands):
      click      {ref? | x?, y?, double?=false}
      rclick     {ref? | x?, y?}
      type       {text, ref?}
      keys       {combo}                                  e.g. "ctrl+s", "enter", "alt+f4"
      set_value  {ref, text}
      drag       {x1?,y1?,x2?,y2? | from_ref?, to_ref?, steps?=12, button?="left"}
      scroll     {amount?=3, x?, y?}                      >0 down, <0 up
      move       {x, y}
      launch     {name}                                   start a Start-menu app (notepad, calc ...)
      open       {path}                                   open a file / folder / URL with its default app
      window     {op:"list"|"active"|"activate"|"minimize"|"maximize"|"restore"|"close"|
                  "move"|"resize", ref?|handle?|name?, exact?, x?, y?, w?, h?}
      multi      {ops:[{action:..., ...}, ...], stop_on_error?=true, interval?=0.08}
      notify     {title?="hello-pc", message?, timeout?=15}

    Clipboard:
      clip_read  {}   clip_write {text}

    Any mutating UI action also accepts:
      observe=true       wait for the UI to react, then return only a net diff
                         (changed lines + new refs) instead of the whole tree
      expect="text"      with observe: keep listening until this text appears in the net diff
      expect_gone=true   with observe: wait until the `expect` text disappears
      timeout=3.0        how long to wait (seconds)

    Always prefer `ref` from find/tree over raw x/y coordinates.
    Results are JSON: {"ok": true, ...} or {"ok": false, "err": "..."}.
    """
    if isinstance(params, str):  # some hosts send the object as a JSON string
        try:
            params = json.loads(params)
        except Exception:
            return json.dumps({"ok": False, "err": "params must be a JSON object"},
                              ensure_ascii=False)
    if params is not None and not isinstance(params, dict):
        return json.dumps({"ok": False, "err": "params must be an object"},
                          ensure_ascii=False)
    kw = dict(params or {})
    try:
        res = call(action, **kw)
    except Exception as e:
        res = {"ok": False, "err": "%s: %s" % (type(e).__name__, e)}
    try:
        return json.dumps(res, ensure_ascii=False, default=str)
    except Exception:
        return str(res)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

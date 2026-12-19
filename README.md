<div align="center">

# hello-pc

**Event-driven Windows UI Automation hand for AI agents.**  
Act once → listen to native UIA events → wait for semantic `expect` / `expect_gone` → return a single net UI diff.

[English](README.md) · [简体中文](README.zh-CN.md)

[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](#installation)

</div>

> **License Notice (Source-Available, Noncommercial)**  
> `hello-pc` is **source-available** under the [PolyForm Noncommercial License 1.0.0](LICENSE) — **not** an OSI open-source license.  
> You are free to read, learn from, modify, and use it for personal, educational, and non-commercial projects. Commercial use is prohibited without a separate license.  
> Full transparency: this Windows automation module is also used inside the authors' own commercial product (**CC (Continuum Core)**).

---

## Why `hello-pc`?

Most desktop agents still run a brittle blind loop:

```
screenshot → vision LLM → click(x, y) → sleep(2s) → screenshot → "still loading..." → sleep(2s) → screenshot
```

That wastes tokens, breaks whenever window layouts shift, and wakes up early on `"Loading..."` spinners or background ticker noise.

`hello-pc` replaces blind polling with a **native Windows UI Automation (UIA) event-driven closed loop**:

1. **Element Refs, Not Pixels** — `find` / `tree` assign short handles (`e1`, `e2`, ...) to real UIA controls so your agent clicks *the button*, not fragile coordinates.
2. **Native Event Subscription (`observe=True`)** — Subscribes directly to UIA `StructureChanged` and `PropertyChanged` events (8–37 ms from action to first event, measured on a local WinForms test window, 5 runs) with a 15 ms burst drain so rapid UI mutations collapse into one tree read.
3. **Semantic Waiting (`expect` / `expect_gone`)** — Instead of stopping at the first `"Searching..."` or `"Saving..."` spinner, `watch()` keeps reading on subsequent events until your expected text appears (`expect`) or disappears (`expect_gone`), returning a **single net diff** (`start` → `latest`) in one tool turn.
4. **Popup Safety Brake** — If an unexpected top-level dialog or error popup appears while waiting for `expect`, `watch()` stops immediately (`why="new_window:<title>"`) instead of burning the timeout.
5. **Baseline Validation & Hang Detection** — Verifies `IsWindow`, window PID, and baseline TTL before diffing (auto-resets if stale). Uses COM `TransactionTimeout` and `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG)` to distinguish a slow-but-alive app from a genuinely frozen UI thread (`why="*_hung"`).
6. **Single Unified Entry Point** — One `call(action, **kw)` dispatcher keeps your LLM tool schema compact (one tool entry instead of 20+), while cleanly separating read-only actions from mutating actions for permission gating.

---

## Architecture at a Glance

```text
call("click", ref="e3", observe=True, expect="Saved", timeout=3.0)
   │
   ├─► Ensure UIA COM thread safety (CoInitialize per worker thread)
   ├─► Validate cached window baseline (IsWindow / PID / TTL)
   ├─► Subscribe UIA StructureChanged + PropertyChanged on target hwnd
   ├─► Execute action (click / type / keys / set_value / multi ...)
   ├─► Wait on event queue (15ms drain):
   │     ├─ Unexpected new top-level window? ──► immediate stop (why="new_window:<title>")
   │     ├─ Compute net diff (start -> latest):
   │     │    ├─ expect / expect_gone matched? ──► immediate stop (why="expect")
   │     │    └─ intermediate spinner / noise? ──► keep listening until timeout
   │     └─ Timeout reached? ──► SendMessageTimeoutW liveness probe (why="expect_not_met" or "timeout"; "_hung" suffix if the probe fails)
   └─► Return { ok, changed: [...net diff...], nodes: [...new refs...], observe: { why, ms } }
```

---

## Installation

Windows 10 / 11 with Python 3.10+:

```bash
git clone <your-repo-url> hello-pc
cd hello-pc
pip install -e .
```

All runtime dependencies use permissive licenses (`uiautomation` MIT, `comtypes` MIT, `pywin32` PSF, `Pillow` HPND).

---

## Quick Start

```python
from hello_pc import call

# 1. Inspect open windows
print(call("windows"))

# 2. Find a button by accessible name (returns temporary ref like "e1")
hits = call("find", value="Save", by="name", limit=3)
ref = hits["hits"][0]["ref"]

# 3. Click + wait semantically for "Saved" to appear in the net UI diff
res = call("click", ref=ref, observe=True, expect="Saved", timeout=3.0)
print(res["observe"])   # e.g. {'why': 'expect', 'ms': 412.6}
print(res["changed"])   # compact net diff lines (+ / - / ~)
```

### Runnable Examples

- **Notepad quickstart**:
  ```bash
  python examples/notepad_quickstart.py
  ```
- **3-step async UI playground (`observe` vs `observe + expect` + popup brake)**:
  ```bash
  python examples/async_playground_demo.py
  ```
- **Unit tests**:
  ```bash
  python -m unittest discover -s tests -v
  ```

### Command Line (CLI)

Every action is reachable from a shell — handy for agents that can run commands but do not speak MCP:

```bash
python -m hello_pc windows
python -m hello_pc find value=Save limit=3
python -m hello_pc click ref=e3 observe=true expect=Saved timeout=3
python -m hello_pc actions          # list all actions and their signatures
```

Values are parsed by type: `true`/`false` → bool, `5` → int, `3.0` → float, `[1,2,3]` → list, everything else stays a string.

### MCP Server

`hello-pc` ships an MCP server (stdio) that exposes the whole hand as **one tool**, `hello_pc(action, params)`:

```bash
pip install -e ".[mcp]"
python -m hello_pc.mcp_server
```

Client config (Claude Desktop / Cursor / any MCP host):

```json
{
  "mcpServers": {
    "hello-pc": {
      "command": "python",
      "args": ["-m", "hello_pc.mcp_server"]
    }
  }
}
```

After installation you can also use the console script `hello-pc-mcp`. The tool description lists all 23 actions and their parameters; read-only (eyes) and mutating (hands) actions are named separately so a host permission gate can allow the eyes first.

---

## Action Reference

`call(action, **kw)` exposes 23 actions grouped by safety level:

| Category | Actions | Notes |
|---|---|---|
| **Read-only (Eyes)** | `windows`, `find`, `tree`, `wait`, `scrape`, `get_value`, `cursor`, `screenshot` | Safe to allow unconditionally; `screenshot` supports `region` crop to save vision tokens |
| **Mutating (Hands)** | `click`, `rclick`, `type`, `keys`, `set_value`, `drag`, `scroll`, `move`, `launch`, `open`, `window`, `multi`, `notify` | Supports `observe=True`, `expect`, `expect_gone`, `timeout` on UI-mutating actions |
| **Clipboard** | `clip_read`, `clip_write` | UTF-8 text clipboard access |

Optional cancellation integration for host runtimes:

```python
import threading
from hello_pc import set_cancel_provider

stop_event = threading.Event()
set_cancel_provider(lambda: stop_event)
```

---

## Scope & Origin

`hello-pc` is **only** the standalone Windows desktop automation layer (`hello_pc/watch.py` and `hello_pc/hands.py`).

It is extracted from **CC (Continuum Core)** — a local-first AI runtime featuring persistent memory networks, continuous state evolution, multi-channel presence, and a strict permission state machine.

- Memory architecture, crystallization, perception, permission governance, and server runtime are **not** part of this repository.
- CC's persistent memory architecture achieved **79.38%** on **LongMemEval-V2** (reproducible evaluation artifacts submitted to the benchmark maintainers for review; not claiming leaderboard listing prior to maintainer review).

---

## License

Copyright (c) 2026 CC (Continuum Core) / hello-pc Authors.  
Licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)** (`PolyForm-Noncommercial-1.0.0`).

- **Permitted**: Personal use, academic research, learning, auditing, and non-commercial projects.
- **Not Permitted**: Commercial use, SaaS resale, or embedding into commercial products without written permission from the authors.
- **Author's Note**: As copyright holders, the authors also include this Windows automation module in their own commercial product (CC (Continuum Core)).

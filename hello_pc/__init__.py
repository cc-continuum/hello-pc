"""hello-pc — Event-driven Windows desktop automation hand for AI agents.

Source-available under PolyForm Noncommercial License 1.0.0.
"""

from .hands import (
    call,
    click,
    clip_read,
    clip_write,
    cursor,
    drag,
    find,
    get_value,
    keys,
    launch,
    move,
    multi,
    notify,
    open_path,
    rclick,
    scrape,
    screenshot,
    scroll,
    set_cancel_provider,
    set_value,
    tree,
    type_text,
    wait,
    window,
    windows,
)
from . import watch
from .watch import watch as watch_window

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "call",
    "watch",
    "watch_window",
    "set_cancel_provider",
    "screenshot",
    "windows",
    "find",
    "tree",
    "wait",
    "cursor",
    "scrape",
    "get_value",
    "click",
    "rclick",
    "type_text",
    "keys",
    "launch",
    "move",
    "scroll",
    "drag",
    "set_value",
    "open_path",
    "notify",
    "multi",
    "window",
    "clip_read",
    "clip_write",
]

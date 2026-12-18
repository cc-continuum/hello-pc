"""Minimal Notepad quickstart for hello-pc.

Demonstrates:
  1. Launching Notepad and finding its editor control by UIA tree
  2. Typing with `observe=True` + `expect=...` so the call returns as soon as
     the expected text change appears in the net UI diff (no blind sleep!)
  3. Closing cleanly without saving
"""

import json
import time
from hello_pc import call


def main():
    print("1. Launching Notepad...")
    r = call("launch", target="notepad.exe")
    print("  launch:", r)
    time.sleep(0.8)

    print("2. Finding Notepad window...")
    wins = call("windows")
    notepad = next(
        (w for w in wins.get("windows", []) if "notepad" in w["name"].lower() or "记事本" in w["name"]),
        None,
    )
    if not notepad:
        print("Notepad window not found.")
        return

    call("window", ref=notepad["ref"], op="focus")
    time.sleep(0.2)

    print("3. Typing with observe=True + expect='hello-pc'...")
    res = call(
        "type",
        text="hello-pc event-driven UI loop works!",
        observe=True,
        expect="hello-pc",
        timeout=1.5,
    )
    print("  result:", json.dumps({
        "ok": res.get("ok"),
        "observe": res.get("observe"),
        "changed_count": len(res.get("changed", [])),
        "changed_sample": res.get("changed", [])[:5],
    }, ensure_ascii=False, indent=2))

    print("4. Closing Notepad (Alt+F4 -> Don't Save)...")
    call("keys", combo="alt+f4")
    time.sleep(0.3)
    # Dismiss save prompt if shown
    btn = call("find", value="不保存", by="name", limit=1)
    if not btn.get("count"):
        btn = call("find", value="Don't save", by="name", limit=1)
    if btn.get("count"):
        call("click", ref=btn["hits"][0]["ref"])
    print("Done.")


if __name__ == "__main__":
    main()

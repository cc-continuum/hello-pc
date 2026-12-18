"""Reproducible 3-step async UI demo for hello-pc (`observe` vs `observe + expect`).

Launches a local WinForms playground (`playground_app.ps1`) with:
  - 55+ real UIA controls
  - 500ms background ticker noise
  - 1200ms async transitions preceded by immediate intermediate states ("Searching...", "Loading...", "Saving...")

Compares:
  A. `observe=True` without `expect`: wakes up on the first intermediate state
  B. `observe=True` with `expect=...`: filters intermediate states and returns one clean net diff
  C. Unexpected modal popup brake (`why="new_window:<title>"`)
"""

import os
import subprocess
import time
from hello_pc import call


HERE = os.path.dirname(os.path.abspath(__file__))
PS1 = os.path.join(HERE, "playground_app.ps1")


def find_ref(name, ctrl_type=None):
    """Exact name match (fuzzy=False); optionally keep only one control type.

    Do NOT use fuzzy matching here: "Search" would hit the SearchKeyword text
    box first, and "Error" would hit the sidebar "Errors" button first.
    """
    r = call("find", value=name, by="name", fuzzy=False, limit=10)
    hits = r.get("hits", [])
    if ctrl_type:
        hits = [h for h in hits if ctrl_type.lower() in (h.get("type") or "").lower()]
    return hits[0]["ref"] if hits else None


def main():
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Wait for window
        win_ref = None
        for _ in range(30):
            wins = call("windows")
            w = next((x for x in wins.get("windows", []) if "hello-pc Async UI Playground" in x["name"]), None)
            if w:
                win_ref = w["ref"]
                break
            time.sleep(0.2)
        if not win_ref:
            print("Playground window did not appear.")
            return

        call("window", ref=win_ref, op="focus")
        time.sleep(0.3)

        btn_search = find_ref("Search", "Button")
        btn_save = find_ref("Save", "Button")
        btn_reset = find_ref("Reset", "Button")
        btn_err = find_ref("Error", "Button")

        print("=== A. observe=True WITHOUT expect (1200ms async Search) ===")
        r_old = call("click", ref=btn_search, observe=True, timeout=2.5)
        print("  observe:", r_old.get("observe"))
        print("  changed:", [ln for ln in r_old.get("changed", []) if "StatusLabel" in ln or "Search" in ln][:4])

        # Reset and wait for clean baseline
        call("click", ref=btn_reset)
        time.sleep(0.4)

        print("\n=== B. observe=True WITH expect (3-step chain: Search -> Select -> Save) ===")
        r1 = call("click", ref=btn_search, observe=True, expect="Search Done", timeout=3.0)
        print("  Step 1 (Search):", r1.get("observe"), "hit_lines:", [l for l in r1.get("changed", []) if "Search Done" in l])

        item_ref = find_ref("Order #1001 - Paid")
        r2 = call("click", ref=item_ref, observe=True, expect="Detail Loaded", timeout=3.0)
        print("  Step 2 (Detail):", r2.get("observe"), "hit_lines:", [l for l in r2.get("changed", []) if "Detail Loaded" in l])

        r3 = call("click", ref=btn_save, observe=True, expect="Saved", timeout=3.0)
        print("  Step 3 (Save):  ", r3.get("observe"), "hit_lines:", [l for l in r3.get("changed", []) if "Saved" in l])

        print("\n=== C. Redline check: unexpected modal popup brakes immediately ===")
        r_err = call("click", ref=btn_err, observe=True, expect="Saved", timeout=3.0)
        print("  Error popup:", r_err.get("observe"))
        ok_ref = find_ref("确定") or find_ref("OK")
        if ok_ref:
            call("click", ref=ok_ref)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()

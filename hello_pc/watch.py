# -*- coding: utf-8 -*-
"""hello_pc.watch — Windows UIA event-driven observation loop: act -> wait for UI change -> return net diff.

2026-12-15 实测 11 场景全过：
  · 事件：UIA StructureChanged / PropertyChanged，8–37ms 到（win.wait 是 0.6s 轮询）
  · 参照树按 hwnd 常驻在模块里（rows 纯字符串，不带 COM 对象）：下一步只回 diff
  · 事件会积压、一条条慢慢来 → 收到第一条后 drain 15ms 排空，只读一次树
  · 只读变化子树省一半时间但会漏（删一条/开关变亮没有事件可依）→ 不用，整树重读
  · 冒出新窗口（弹窗）立刻刹停，不等超时

2026-12-18 加 expect（3 步异步链判据过线）：
  · expect / expect_gone：不是等「有变化」，是等「预期的那个变化」出现在净 diff 里
  · 净 diff：起点 start 固定，中途多轮读树只判 expect，收尾统一 diff(start, latest)
  · 基线校验：IsWindow / PID / ts（超龄）任一不对 → 不做 diff，全量重读当新基线
  · 读树防挂死：IUIAutomation.TransactionTimeout=1500（COM 自己超时抛错）
  · 探活：到点 SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG, 500)——活着只是慢，
    没回响才判 hung（why 带 _hung 后缀）
  · 不传 expect 时行为跟原来一样
"""
from __future__ import annotations

import ctypes
import time

import pythoncom
import comtypes
import comtypes.client
import uiautomation as auto

try:
    import win32gui
except Exception:      # pragma: no cover
    win32gui = None

try:
    import win32process
except Exception:      # pragma: no cover
    win32process = None


_SESSIONS = {}          # hwnd -> {"rows": {...}, "ts": float, "pid": int}
_SESSION_CAP = 12
_BASELINE_TTL = 300.0   # 参照树放超过这么久就重读（秒）
_TX_TIMEOUT_MS = 1500   # IUIAutomation.TransactionTimeout
_PROBE_MS = 500         # 探活等多久
_MIN_REREAD = 0.06      # expect 多轮读树的最小间隔（秒）


def _top_windows():
    out = {}
    if win32gui is None:
        return out

    def cb(h, _):
        try:
            if win32gui.IsWindowVisible(h):
                t = win32gui.GetWindowText(h)
                if t:
                    out[h] = t
        except Exception:
            pass

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        pass
    return out


def _probe_alive(hwnd, ms=_PROBE_MS):
    """探活：SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG)。活着 0.1ms 回 1；假死到点回 0。"""
    try:
        user32 = ctypes.windll.user32
        res = ctypes.c_size_t()
        t = time.perf_counter()
        ok = user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x0002, int(ms), ctypes.byref(res))
        return bool(ok), round((time.perf_counter() - t) * 1000, 1)
    except Exception:
        return True, None


def _win_pid(hwnd):
    if win32process is None:
        return None
    try:
        return int(win32process.GetWindowThreadProcessId(hwnd)[1])
    except Exception:
        return None


def _baseline(hwnd):
    """取上一步留下的参照树。窗口没了 / 换了 PID / 放太久 → 不作数（reset=True，要全量重读）。"""
    sess = _SESSIONS.get(hwnd)
    if not sess:
        return None, False
    stale = False
    try:
        if win32gui is not None and not win32gui.IsWindow(hwnd):
            stale = True
        else:
            pid = _win_pid(hwnd)
            if pid is not None and sess.get("pid") is not None and pid != sess.get("pid"):
                stale = True
    except Exception:
        stale = True
    if not stale and (time.time() - float(sess.get("ts") or 0)) > _BASELINE_TTL:
        stale = True
    if stale:
        _SESSIONS.pop(hwnd, None)
        return None, True
    return sess, False


def _expect_hit(diff, expect, gone=False):
    """expect 在净 diff 里命中没有：新增看 + 行、改看 => 后面的新值；gone 看 - 行或改前旧值。"""
    for _k, ln in diff:
        if ln.startswith("+ "):
            if not gone and expect in ln[2:]:
                return True
        elif ln.startswith("~ "):
            old_part, _, new_part = ln[2:].partition(" => ")
            if gone:
                if expect in old_part and expect not in new_part:
                    return True
            elif expect in new_part:
                return True
        elif ln.startswith("- "):
            if gone and expect in ln[2:]:
                return True
    return False


class _Sub:
    """挂在某个窗口上的订阅者：参照树 + UIA 事件 + 排空 + 新窗口。"""

    PROP_IDS = [30005, 30045, 30010, 30086]   # Name / Value / IsEnabled / ToggleState

    def __init__(self, hwnd, mirror=None):
        self.hwnd = hwnd
        self.events = []
        self.els = {}
        self.parent = {}
        self._base_wins = _top_windows()
        self._init_uia()
        if mirror is None:
            self.mirror, _ms = self.read_tree()
        else:
            self.mirror = dict(mirror)

    # ---------------- UIA 订阅 ----------------
    def _init_uia(self):
        m = comtypes.client.GetModule("UIAutomationCore.dll")
        self._uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=m.IUIAutomation)
        try:
            # 底层 COM 自己超时抛错——读树不会因为窗口假死而永远挂住
            self._uia.TransactionTimeout = _TX_TIMEOUT_MS
        except Exception:
            pass
        self._root_el = self._uia.ElementFromHandle(self.hwnd)

        sink = self.events
        mm = m
        uia = self._uia

        class StructH(comtypes.COMObject):
            _com_interfaces_ = [mm.IUIAutomationStructureChangedEventHandler]

            def HandleStructureChangedEvent(self, sender, changeType, runtimeId):
                t = time.perf_counter()
                name = aid = None
                rid = ()
                try:
                    name = sender.CurrentName
                    aid = sender.CurrentAutomationId
                    rid = tuple(sender.GetRuntimeId() or ())
                except Exception:
                    pass
                sink.append({"t": t, "kind": "struct", "ct": int(changeType),
                             "name": name, "aid": aid, "rid": rid})

        class PropH(comtypes.COMObject):
            _com_interfaces_ = [mm.IUIAutomationPropertyChangedEventHandler]

            def HandlePropertyChangedEvent(self, sender, propertyId, newValue):
                t = time.perf_counter()
                name = aid = None
                rid = ()
                try:
                    name = sender.CurrentName
                    aid = sender.CurrentAutomationId
                    rid = tuple(sender.GetRuntimeId() or ())
                except Exception:
                    pass
                sink.append({"t": t, "kind": "prop", "pid": int(propertyId),
                             "name": name, "aid": aid, "rid": rid})

        self._sh = StructH()
        self._ph = PropH()
        self._uia.AddStructureChangedEventHandler(self._root_el, 7, None, self._sh)
        self._uia.AddPropertyChangedEventHandler(self._root_el, 7, None, self._ph, self.PROP_IDS)
        self.pump(0.01)
        self.events.clear()

    def close(self):
        try:
            self._uia.RemoveAllEventHandlers()
        except Exception:
            pass

    # ---------------- 消息泵 ----------------
    @staticmethod
    def pump(sec):
        end = time.perf_counter() + sec
        while True:
            pythoncom.PumpWaitingMessages()
            if time.perf_counter() >= end:
                break
            time.sleep(0.0005)

    def drain(self, quiet_ms=15.0, max_ms=80.0):
        """把积压的 UIA 事件排空（它们会一条一条慢慢来）。"""
        t0 = time.perf_counter()
        last = t0
        while True:
            pythoncom.PumpWaitingMessages()
            now = time.perf_counter()
            if self.events:
                self.events.clear()
                last = now
            if (now - last) * 1000 >= quiet_ms:
                break
            if (now - t0) * 1000 >= max_ms:
                break
            time.sleep(0.0003)

    # ---------------- 树读取 / diff ----------------
    def read_tree(self):
        t0 = time.perf_counter()
        rows = {}
        occ = {}
        els = {}
        parent = {}
        try:
            root = auto.ControlFromHandle(self.hwnd)
        except Exception:
            return rows, (time.perf_counter() - t0) * 1000

        def walk(c, parent_key):
            try:
                ct = c.ControlTypeName
                nm = c.Name or ""
                aid = c.AutomationId or ""
                en = bool(c.IsEnabled)
                rid = tuple(c.GetRuntimeId() or ())
            except Exception:
                return
            if rid:
                key = ("r",) + rid
            else:
                # 没有 RuntimeId 的（WinForms ListBox 的项就是 ()）：父+类型+名字 当身份
                k = ("p", parent_key, ct, nm)
                i = occ.get(k, 0)
                occ[k] = i + 1
                key = k + (i,)
            row = "%s|%s|%s%s" % (ct, nm, aid, "" if en else "|en=0")
            if ct in ("EditControl", "DocumentControl"):
                try:
                    v = c.GetValuePattern().Value
                    if v:
                        row += "|v=" + v.replace("\r", "\\r").replace("\n", "\\n")
                except Exception:
                    pass
            rows[key] = row
            els[key] = c
            parent[key] = parent_key
            try:
                kids = c.GetChildren()
            except Exception:
                kids = []
            for ch in kids:
                walk(ch, key)

        walk(root, None)
        self.els = els
        self.parent = parent
        return rows, (time.perf_counter() - t0) * 1000

    @staticmethod
    def diff_rows(old, new):
        """[(key, line), ...]：+ 新、~ 改、- 没。"""
        out = []
        for k, v in new.items():
            if k not in old:
                out.append((k, "+ " + v))
            elif old[k] != v:
                out.append((k, "~ " + old[k] + " => " + v))
        for k, v in old.items():
            if k not in new:
                out.append((k, "- " + v))
        return out

    def refresh(self):
        tree, ms = self.read_tree()
        d = self.diff_rows(self.mirror, tree)
        self.mirror = tree
        return d, ms

    # ---------------- 新窗口检测 ----------------
    def new_windows(self):
        """新冒出来的真窗口：有标题栏、不是工具窗、尺寸够大（输入法/状态条会一闪）。"""
        now = _top_windows()
        out = {}
        for h, t in now.items():
            if h in self._base_wins:
                continue
            try:
                ex = win32gui.GetWindowLong(h, -20)   # GWL_EXSTYLE
                st = win32gui.GetWindowLong(h, -16)   # GWL_STYLE
                l, tp, r, b = win32gui.GetWindowRect(h)
            except Exception:
                continue
            if ex & 0x00000080:          # WS_EX_TOOLWINDOW
                continue
            if not (st & 0x00C00000):    # WS_CAPTION
                continue
            if (r - l) < 80 or (b - tp) < 60:
                continue
            out[h] = t
        return out


def watch(hwnd, action, timeout=0.8, info_fn=None, expect=None, expect_gone=False):
    """执行 action → 等界面变化（UIA 事件）→ 回 diff。

    action: 无参 callable（它自己会返回 win_hands 的结果 dict）
    expect: 预期字样；给了就等它出现在净 diff 里才收手（why="expect"）；
            到点没出现 → why="expect_not_met"（diff 照回，不是失败，是交回来给我看）
    expect_gone: True 时 expect 看的是「消失」的那行
    返回: {"changed": [diff 行...], "nodes": [变化节点 _info...], "why": ..., "ms": ...}
    """
    t0 = time.perf_counter()
    sess, reset = _baseline(hwnd)
    mirror = sess.get("rows") if sess else None
    sub = _Sub(hwnd, mirror=mirror)
    try:
        sub.events.clear()
        sub.drain(8.0, 30.0)
        sub.events.clear()

        start = dict(sub.mirror)
        action()
        t_act = time.perf_counter()
        deadline = t_act + max(0.05, float(timeout or 0.8))

        why = "timeout"
        latest = start
        last_read = 0.0
        while True:
            pythoncom.PumpWaitingMessages()
            now = time.perf_counter()
            if now >= deadline:
                alive, _pms = _probe_alive(hwnd)
                if alive:
                    tree, _ms = sub.read_tree()
                    latest = tree
                    d = _Sub.diff_rows(start, tree)
                    if expect and _expect_hit(d, expect, expect_gone):
                        why = "expect"
                    else:
                        why = "expect_not_met" if expect else "timeout"
                else:
                    why = ("expect_not_met" if expect else "timeout") + "_hung"
                break
            if sub.events and (now - last_read) >= _MIN_REREAD:
                alive, _pms = _probe_alive(hwnd)   # 读树前先探活：0.1ms；假死就别去碰 COM
                if not alive:
                    why = ("expect_not_met" if expect else "timeout") + "_hung"
                    break
                sub.drain(15.0, 80.0)
                tree, _ms = sub.read_tree()
                last_read = time.perf_counter()
                latest = tree
                if not expect:
                    why = "event"
                    break
                d = _Sub.diff_rows(start, tree)
                if _expect_hit(d, expect, expect_gone):
                    why = "expect"
                    break
                # 没命中：继续等下一批事件（diff 到收尾统一按 start 算净变化）
            nw = sub.new_windows()
            if nw:
                tree, _ms = sub.read_tree()
                latest = tree
                why = "new_window:" + "; ".join(list(nw.values())[:3])
                break
            if win32gui is not None and not win32gui.IsWindow(hwnd):
                why = "window_gone"
                break
            time.sleep(0.0005)

        diff = _Sub.diff_rows(start, latest)
        _SESSIONS[hwnd] = {"rows": dict(latest), "ts": time.time(), "pid": _win_pid(hwnd)}
        if len(_SESSIONS) > _SESSION_CAP:
            oldest = min(_SESSIONS, key=lambda h: _SESSIONS[h].get("ts", 0))
            if oldest != hwnd:
                _SESSIONS.pop(oldest, None)

        nodes = []
        if info_fn is not None:
            for k, _line in diff[:20]:
                ctrl = sub.els.get(k)
                if ctrl is None:
                    continue
                try:
                    nodes.append(info_fn(ctrl))
                except Exception:
                    continue

        out = {
            "changed": [ln for _, ln in diff],
            "nodes": nodes,
            "why": why,
            "ms": round((time.perf_counter() - t0) * 1000, 1),
        }
        if reset:
            out["baseline_reset"] = True
        return out
    finally:
        try:
            sub.close()
        except Exception:
            pass

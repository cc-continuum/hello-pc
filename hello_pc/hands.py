# -*- coding: utf-8 -*-
"""hello_pc.hands — Windows desktop automation hand (eyes + hands) built on UI Automation.

Design goals:
  - Element refs (`e1`, `e2`, ...) instead of fragile screen coordinates
  - Event-driven `observe=True` + `expect` / `expect_gone` net-diff loop
  - Optional region screenshots to save vision tokens
  - Single unified entry point: `call(action, **kw)` for easy LLM tool integration

Read-only actions (`screenshot`, `windows`, `find`, `tree`, `wait`, `cursor`, `scrape`, `get_value`)
are separated from mutating actions (`click`, `rclick`, `type`, `keys`, `set_value`, `drag`, `scroll`,
`launch`, `open`, `window`, `multi`, `notify`) so host runtimes can gate mutations cleanly.
"""
from __future__ import annotations

import os
import time
import glob
import ctypes
import subprocess

import tempfile
import threading

SHOT_DIR = os.environ.get("HELLO_PC_SHOT_DIR") or os.path.join(tempfile.gettempdir(), "hello_pc", "shots")

_CANCEL_PROVIDER = None


def set_cancel_provider(fn):
    """Optional hook: register a callable returning a threading.Event-like object (or None)."""
    global _CANCEL_PROVIDER
    _CANCEL_PROVIDER = fn


def _current_signal():
    if _CANCEL_PROVIDER is None:
        return None
    try:
        return _CANCEL_PROVIDER()
    except Exception:
        return None
SHOT_KEEP = 30

_AUTO_ERR = None
_PIL_ERR = None

try:
    import uiautomation as auto
except Exception as _e:
    auto = None
    _AUTO_ERR = repr(_e)

try:
    from PIL import ImageGrab
except Exception as _e:
    ImageGrab = None
    _PIL_ERR = repr(_e)


# ── 元素 ref 表（点的是"那个按钮"，不是坐标）────────────────────────────
_REFS = {}
_SEQ = [0]
_REF_CAP = 4000


def _ref(ctrl):
    if len(_REFS) >= _REF_CAP:
        _REFS.clear()
        _SEQ[0] = 0
    _SEQ[0] += 1
    r = "e%d" % _SEQ[0]
    _REFS[r] = ctrl
    return r


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _rect(ctrl):
    try:
        r = ctrl.BoundingRectangle
        return [int(r.left), int(r.top), int(r.right), int(r.bottom)]
    except Exception:
        return None


def _info(ctrl):
    return {
        "ref": _ref(ctrl),
        "type": _safe(lambda: ctrl.ControlTypeName) or "",
        "name": (_safe(lambda: ctrl.Name) or "")[:120],
        "auto_id": _safe(lambda: ctrl.AutomationId) or "",
        "class": _safe(lambda: ctrl.ClassName) or "",
        "rect": _rect(ctrl),
        "enabled": bool(_safe(lambda: ctrl.IsEnabled, False)),
    }


def _err(what, e):
    return {"ok": False, "err": "%s: %s" % (what, e)}


# ── UIA 的硬前提：调用线程必须初始化过 COM ──────────────────────────────
# 2026-11-15 · 昨晚 22:58 起 windows/tree/find 全返回 "GetRootControl: None"。
#   真身在 uiautomation 自己写的 @AutomationLog.txt：
#     [WinError -2147221008] 尚未调用 CoInitialize。
#     Can not load UIAutomationCore.dll.
#   Worker threads in thread pools do not call CoInitialize by default; UIA COM calls
#   假定调用方已经初始化了。之前能用只是恰好落在初始化过的线程上 —— 是潜伏的，
#   不是哪一天被谁改坏的。截图/点击/打字不走 UIA，所以它们一直是好的。
#   CoInitializeEx 幂等（重复调用返回 S_FALSE），失败也不该挡住不需要 UIA 的动作。
def _ensure_uia_thread():
    if auto is None:
        return
    try:
        auto.InitializeUIAutomationInCurrentThread()
    except Exception:
        pass


def _root():
    """取 UIA 根控件。返回 (root, err)。

    失败时把**真实异常**带出来 —— 原来用 _safe 吞掉，只剩一句 "None"，
    查了半个小时才知道是 CoInitialize。
    """
    if auto is None:
        return None, "uiautomation 不可用: %s" % _AUTO_ERR
    _ensure_uia_thread()
    try:
        r = auto.GetRootControl()
    except Exception as e:
        return None, "%s: %s" % (type(e).__name__, e)
    if r is None:
        return None, "GetRootControl 返回 None（COM 已初始化仍拿不到根）"
    return r, None


# ── 眼 ────────────────────────────────────────────────────────────────
def screenshot(region=None, name=None, ref=None):
    """截屏。region=[x1,y1,x2,y2] 只截一块；也可传 ref 直接截该窗口或控件的区域。
    返回路径 + 尺寸（不返回图本身）。"""
    if ImageGrab is None:
        return {"ok": False, "err": "PIL 不可用: %s" % _PIL_ERR}
    if region is None and ref:
        ctrl = _REFS.get(ref)
        if ctrl is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
        r = _rect(ctrl)
        if not r or r[2] <= r[0] or r[3] <= r[1]:
            return {"ok": False, "err": "ref 拿不到有效区域: %s" % ref}
        region = r
    os.makedirs(SHOT_DIR, exist_ok=True)
    name = name or time.strftime("%H%M%S")
    path = os.path.join(SHOT_DIR, "shot_%s.png" % name)
    try:
        bbox = tuple(int(v) for v in region) if region else None
        img = ImageGrab.grab(bbox=bbox)
        img.save(path)
    except Exception as e:
        return _err("screenshot", e)
    # 只留最近 SHOT_KEEP 张
    # 2026-10-26 · 按 mtime 排，不是按文件名排。
    #   原来 sorted(glob(...)) 是字典序：shot_1523 排在 shot_2215 前面，
    #   当天新截的会被当成"最老的"删掉，函数照样 return ok —— 静默丢图。
    #   排序键加一层"是不是刚写的这张"，同秒并列时它也排最后，永不被删。
    try:
        _cur = os.path.normcase(os.path.abspath(path))
        def _shot_key(p):
            try:
                _m = os.stat(p).st_mtime
            except Exception:
                _m = 0.0
            _is_cur = 1 if os.path.normcase(os.path.abspath(p)) == _cur else 0
            return (_m, _is_cur)
        _all = glob.glob(os.path.join(SHOT_DIR, "shot_*.png"))
        _all.sort(key=_shot_key)
        for p in _all[:-SHOT_KEEP]:
            try:
                os.remove(p)
            except Exception:
                pass
    except Exception:
        pass
    # 2026-10-11 · 工具截图 → 她的眼睛：结果里带 [SHOT]路径[/SHOT]，装配处会把它内联成图。
    # 只带路径、不带 b64 —— 工具结果还要落 reality_event，b64 会把事实源撑爆。
    return {"ok": True, "path": path, "size": list(img.size), "mode": img.mode,
            "shot": "[SHOT]%s[/SHOT]" % path}


def windows(keyword=None, limit=40):
    """列顶层窗口（名字 / 进程 / 是不是前台）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    root, _e = _root()
    if root is None:
        return _err("GetRootControl", _e)
    fg = _safe(lambda: auto.GetForegroundControl().NativeWindowHandle)
    kids = _safe(lambda: root.GetChildren(), [])
    out = []
    for w in kids:
        nm = (_safe(lambda: w.Name) or "").strip()
        if not nm:
            continue
        if keyword and keyword.lower() not in nm.lower():
            continue
        r = _rect(w)
        if r and (r[2] - r[0] <= 0 or r[3] - r[1] <= 0):
            continue
        d = _info(w)
        h = _safe(lambda: w.NativeWindowHandle)
        d["handle"] = h
        d["foreground"] = bool(h is not None and h == fg)
        out.append(d)
        if len(out) >= limit:
            break
    return {"ok": True, "count": len(out), "windows": out}


def _chromium_roots(root):
    """Chromium 系窗口（Edge/Chrome/Electron）的**网页内容**挂在
    Chrome_RenderWidgetHostHWND 这个 pane 下面；从窗口直接 GetChildren 会绕过它
    （那条路只到浏览器壳：工具栏/地址栏/标签页）。这里把这些 pane 补成额外的搜索根。
    2026-10-11 实测：Edge 闲鱼页从这里往下能读到 Document / Hyperlink / Text（真实 DOM 映射）。
    不装任何东西、不走 CDP —— 走的是 Chromium 自己的 UIA 无障碍树。
    """
    extra = []
    for w in _safe(lambda: root.GetChildren(), []):
        cls = _safe(lambda: w.ClassName) or ""
        if "Chrome_WidgetWin" not in cls:
            continue
        pane = _safe(lambda: w.PaneControl(ClassName="Chrome_RenderWidgetHostHWND", searchDepth=60))
        if pane is not None and _safe(lambda: pane.Exists(maxSearchSeconds=1.5), False):
            extra.append(pane)
    return extra


def find(value, by="name", fuzzy=True, max_depth=25, limit=30, budget=8.0, ref=None):
    """在控件树里找（by: name/auto_id/class/type）。fuzzy=True 是包含匹配。
    传 ref 时只在该窗口/控件子树里找（Chromium 窗口自动转到渲染器）；
    不传 ref 时从桌面根找，并把 Chromium 窗口的网页内容补成额外搜索根（见 _chromium_roots）。
    深度默认 25：网页正文在 20~23 层，浅于 20 只搜得到浏览器壳（11-26 实测）。
    耗时由 budget 兜底（默认 8 秒），命中数由 limit 兜底——加深不等于变慢。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if ref:
        root = _REFS.get(ref)
        if root is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
        _cls = _safe(lambda: root.ClassName) or ""
        if "Chrome_WidgetWin" in _cls:
            _p = _safe(lambda: root.PaneControl(ClassName="Chrome_RenderWidgetHostHWND", searchDepth=60))
            if _p is not None and _safe(lambda: _p.Exists(maxSearchSeconds=1.5), False):
                root = _p
    else:
        root, _e = _root()
        if root is None:
            return _err("GetRootControl", _e)
    v = (value or "").lower()
    hits = []
    t0 = time.time()

    def _field(ctrl):
        if by == "auto_id":
            return _safe(lambda: ctrl.AutomationId) or ""
        if by == "class":
            return _safe(lambda: ctrl.ClassName) or ""
        if by == "type":
            return _safe(lambda: ctrl.ControlTypeName) or ""
        return _safe(lambda: ctrl.Name) or ""

    def rec(ctrl, depth):
        if len(hits) >= limit or depth > max_depth or time.time() - t0 > budget:
            return
        kids = _safe(lambda: ctrl.GetChildren(), [])
        for c in kids:
            if len(hits) >= limit or time.time() - t0 > budget:
                return
            s = (_field(c) or "").lower()
            if (v in s) if fuzzy else (s == v):
                hits.append(_info(c))
            rec(c, depth + 1)

    rec(root, 0)
    # 未指定 ref 时，把桌面下 Chromium 窗口的网页内容补成额外搜索根
    if not ref:
        for r in _chromium_roots(root):
            if len(hits) >= limit or time.time() - t0 > budget:
                break
            rec(r, 0)
    return {"ok": True, "count": len(hits), "hits": hits,
            "secs": round(time.time() - t0, 2), "timeout": (time.time() - t0) > budget}


def tree(ref=None, max_depth=25, limit=150):
    """从 ref（不给就是桌面根）展开控件树。Chromium 窗口自动转到渲染器（网页内容在那儿）。
    深度默认 25、节点上限 150：网页正文在 20~23 层，浅于 20 只看得到壳（11-26 实测
    ChatGPT 窗口 26 层、231 节点）。150 节点约 44KB，在工具回执 50000 字符截断线内；
    要更多就显式传 limit，但超过约 170 节点会撞上截断、拿到半截 JSON。
    只要壳、嫌长时传 max_depth=5 limit=60。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if ref:
        ctrl = _REFS.get(ref)
    else:
        ctrl, _e = _root()
        if ctrl is None:
            return _err("GetRootControl", _e)
    if ctrl is None:
        return {"ok": False, "err": "ref 不存在: %s" % ref}
    # Chromium 窗口：网页内容在 render widget pane 下面，从窗口展开只看得到浏览器壳
    try:
        _cls = ctrl.ClassName or ""
    except Exception:
        _cls = ""
    if "Chrome_WidgetWin" in _cls:
        _p = _safe(lambda: ctrl.PaneControl(ClassName="Chrome_RenderWidgetHostHWND", searchDepth=60))
        if _p is not None and _safe(lambda: _p.Exists(maxSearchSeconds=1.5), False):
            ctrl = _p
    out = []

    def rec(c, depth):
        if len(out) >= limit or depth > max_depth:
            return
        out.append(dict(_info(c), depth=depth))
        for k in _safe(lambda: c.GetChildren(), []):
            if len(out) >= limit:
                return
            rec(k, depth + 1)

    rec(ctrl, 0)
    return {"ok": True, "count": len(out), "nodes": out}


def wait(value, by="name", timeout=10.0, interval=0.6, gone=False, ref=None):
    """等元素出现（gone=True 时等它消失）。一个调用里等完，不用反复试。"""
    signal = _current_signal()
    t0 = time.time()
    while time.time() - t0 < timeout:
        if signal is not None and signal.is_set():
            return {"ok": False, "cancelled": True, "waited": round(time.time() - t0, 1)}
        find_kw = {"by": by, "limit": 1, "budget": min(3.0, timeout)}
        if ref is not None:
            find_kw["ref"] = ref
        r = find(value, **find_kw)
        has = bool(r.get("count"))
        if (not has) if gone else has:
            return {"ok": True, "waited": round(time.time() - t0, 1),
                    "hit": (r["hits"][0] if has else None)}
        if signal is None:
            time.sleep(interval)
        else:
            signal.wait(interval)
    return {"ok": False, "err": ("还在" if gone else "timeout"),
            "waited": round(time.time() - t0, 1)}
def cursor():
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    p = _safe(auto.GetCursorPos)
    if p is None:
        return {"ok": True, "pos": None}
    if isinstance(p, (tuple, list)):
        return {"ok": True, "pos": [int(p[0]), int(p[1])]}
    return {"ok": True, "pos": [int(p.x), int(p.y)]}


# ── 手 ────────────────────────────────────────────────────────────────
def _fg_hwnd():
    """当前前台窗口句柄（0 = 没有）。"""
    try:
        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def _fg_title():
    """当前前台窗口标题（拿不到就空串）。"""
    try:
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if not h:
            return ""
        n = int(u.GetWindowTextLengthW(h))
        buf = ctypes.create_unicode_buffer(n + 2)
        u.GetWindowTextW(h, buf, n + 2)
        return buf.value
    except Exception:
        return ""


def _activate(hwnd, verify=True):
    """把窗口带到前台，并核对它真的到了前台。

    为什么要核：Windows 有防抢焦点机制 —— 只有当前前台进程才能把别的窗口
    提到前台。后台进程调 SetForegroundWindow 会被静默拒绝（只闪一下任务栏），
    返回值是 0。旧代码不看返回值、也不回头核，于是永远报成功。
    （2026-10-29 实测：两次 activate 都回 ok:true，前台一直没变。）

    兜底走 AttachThreadInput：把自己的输入队列挂到当前前台线程上，挂上之后
    系统认为「是前台在请求」，SetForegroundWindow 才生效（同日实测这条能成）。
    另一条能成的路是模拟 ALT 键，但那是往系统里注入假键盘事件，不用。

    点元素之前必须先做这一步 —— 否则鼠标点会落到当前前台窗口上（2026-10-11 实测踩过）。
    """
    try:
        u = ctypes.windll.user32
        hwnd = int(hwnd)
        u.ShowWindow(hwnd, 9)          # SW_RESTORE
        if _fg_hwnd() == hwnd:
            return True
        u.SetForegroundWindow(hwnd)
        if not verify or _fg_hwnd() == hwnd:
            return True
        # ── 兜底：挂到前台线程上再要一次 ──
        fg = _fg_hwnd()
        tid_fg = int(u.GetWindowThreadProcessId(fg, None)) if fg else 0
        tid_me = int(ctypes.windll.kernel32.GetCurrentThreadId())
        attached = False
        if tid_fg and tid_fg != tid_me:
            attached = bool(u.AttachThreadInput(tid_me, tid_fg, True))
        try:
            u.SetForegroundWindow(hwnd)
            u.BringWindowToTop(hwnd)
        finally:
            if attached:
                u.AttachThreadInput(tid_me, tid_fg, False)
        return _fg_hwnd() == hwnd
    except Exception:
        return False


def _bring_front(hwnd):
    """把顶层窗口带到前台；本来就在前台时不等那 0.15 秒。"""
    try:
        if _fg_hwnd() == hwnd:
            return
    except Exception:
        pass
    _activate(hwnd)
    time.sleep(0.15)


def click(ref=None, x=None, y=None, double=False):
    """点。优先 ref（元素），没有就用 x/y（坐标）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if ref:
        ctrl = _REFS.get(ref)
        if ctrl is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
        r0 = _rect(ctrl)
        if r0 and (r0[0] < -10000 or r0[1] < -10000):
            return {"ok": False, "err": "元素在屏外（窗口最小化了）——先把它调出来再点",
                    "rect": r0}
        # 点之前先把它的顶层窗口带到前台（否则点会落到当前前台窗口上）
        _top = _safe(lambda: ctrl.GetTopLevelControl())
        if _top is not None:
            _hwnd = _safe(lambda: _top.NativeWindowHandle)
            if _hwnd:
                _bring_front(_hwnd)
        _safe(lambda: ctrl.SetFocus())
        try:
            ctrl.Click(simulateMove=False, waitTime=0)
            if double:
                ctrl.Click(simulateMove=False, waitTime=0)
            return {"ok": True, "by": "element", "ref": ref}
        except Exception as e:
            r = _rect(ctrl)
            if not r:
                return _err("click", e)
            x, y = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
    if x is None or y is None:
        return {"ok": False, "err": "需要 ref 或 x/y"}
    try:
        auto.Click(int(x), int(y), waitTime=0)
        if double:
            auto.Click(int(x), int(y), waitTime=0)
    except Exception as e:
        return _err("click", e)
    return {"ok": True, "by": "point", "pos": [int(x), int(y)]}


def move(x, y):
    """把鼠标移到 (x, y) —— 为了悬停（hover）才出来的菜单。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    try:
        auto.SetCursorPos(int(x), int(y))
    except Exception as e:
        return _err("move", e)
    return {"ok": True, "pos": [int(x), int(y)]}


def scroll(amount=3, x=None, y=None):
    """滚轮。amount>0 向下、<0 向上（单位＝格）。给了 x/y 先移过去再滚。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if x is not None and y is not None:
        _safe(lambda: auto.SetCursorPos(int(x), int(y)))
        time.sleep(0.1)
    n = abs(int(amount)) or 1
    try:
        if int(amount) >= 0:
            auto.WheelDown(wheelTimes=n)
        else:
            auto.WheelUp(wheelTimes=n)
    except Exception as e:
        return _err("scroll", e)
    return {"ok": True, "amount": int(amount)}


def _center(ctrl):
    r = _rect(ctrl)
    if not r:
        return None
    return (r[0] + r[2]) // 2, (r[1] + r[3]) // 2


def drag(x1=None, y1=None, x2=None, y2=None, from_ref=None, to_ref=None,
         steps=12, button="left"):
    """拖拽。坐标版 x1/y1 → x2/y2；元素版 from_ref → to_ref（各取中心）。
    steps>1 走插值（有些界面不吃瞬移式拖拽：拖时间线、拖文件、拖选文字）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if from_ref or to_ref:
        a = _REFS.get(from_ref)
        b = _REFS.get(to_ref)
        if a is None or b is None:
            return {"ok": False, "err": "ref 不存在: %s / %s" % (from_ref, to_ref)}
        p1, p2 = _center(a), _center(b)
        if not p1 or not p2:
            return {"ok": False, "err": "元素没有 rect"}
        x1, y1 = p1
        x2, y2 = p2
    if None in (x1, y1, x2, y2):
        return {"ok": False, "err": "需要 x1/y1/x2/y2 或 from_ref/to_ref"}
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    down, up = _ME_BTN.get(button, _ME_BTN["left"])
    n = max(1, int(steps))
    try:
        _user32.SetCursorPos(x1, y1)
        time.sleep(0.12)
        _user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.08)
        for i in range(1, n + 1):
            _user32.SetCursorPos(int(x1 + (x2 - x1) * i / n),
                                 int(y1 + (y2 - y1) * i / n))
            time.sleep(0.02)
        time.sleep(0.08)
        _user32.mouse_event(up, 0, 0, 0, 0)
    except Exception as e:
        return _err("drag", e)
    return {"ok": True, "from": [x1, y1], "to": [x2, y2], "steps": n, "button": button}
def rclick(ref=None, x=None, y=None):
    """右键（复制/另存为/在新标签打开 都在这儿）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if ref:
        ctrl = _REFS.get(ref)
        if ctrl is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
        _top = _safe(lambda: ctrl.GetTopLevelControl())
        _hwnd = _safe(lambda: _top.NativeWindowHandle) if _top is not None else None
        if _hwnd:
            _bring_front(_hwnd)
        p = _center(ctrl)
        if not p:
            return {"ok": False, "err": "元素没有 rect"}
        x, y = p
    if x is None or y is None:
        return {"ok": False, "err": "需要 ref 或 x/y"}
    try:
        auto.RightClick(int(x), int(y), waitTime=0)
    except Exception as e:
        return _err("rclick", e)
    return {"ok": True, "pos": [int(x), int(y)]}


# ── 剪贴板（ctypes/win32，不引第三方）────────────────────────────────
def _ctype_fix(u, k):
    """64 位句柄：ctypes 默认 restype=c_int 会把 HANDLE 截断（实测 OverflowError）。"""
    import ctypes
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u.GetClipboardData.restype = ctypes.c_void_p
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]


_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def clip_read():
    """读剪贴板文本（读不出就是空）。"""
    try:
        import ctypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        _ctype_fix(u, k)
        if not u.OpenClipboard(0):
            return {"ok": False, "err": "OpenClipboard 失败"}
        try:
            if not u.IsClipboardFormatAvailable(_CF_UNICODETEXT):
                return {"ok": True, "text": ""}
            h = u.GetClipboardData(_CF_UNICODETEXT)
            if not h:
                return {"ok": True, "text": ""}
            p = k.GlobalLock(h)
            if not p:
                return {"ok": True, "text": ""}
            try:
                text = ctypes.wstring_at(p)
            finally:
                k.GlobalUnlock(h)
            return {"ok": True, "text": text, "chars": len(text)}
        finally:
            u.CloseClipboard()
    except Exception as e:
        return _err("clip_read", e)


def clip_write(text):
    """写剪贴板文本（要粘什么，先放这儿）。"""
    try:
        import ctypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        data = (text + "\0").encode("utf-16-le")
        _ctype_fix(u, k)
        if not u.OpenClipboard(0):
            return {"ok": False, "err": "OpenClipboard 失败"}
        try:
            u.EmptyClipboard()
            h = k.GlobalAlloc(_GMEM_MOVEABLE, len(data))
            if not h:
                return {"ok": False, "err": "GlobalAlloc 失败"}
            p = k.GlobalLock(h)
            if not p:
                return {"ok": False, "err": "GlobalLock 失败"}
            ctypes.memmove(p, data, len(data))
            k.GlobalUnlock(h)
            if not u.SetClipboardData(_CF_UNICODETEXT, h):
                return {"ok": False, "err": "SetClipboardData 失败"}
        finally:
            u.CloseClipboard()
        return {"ok": True, "chars": len(text)}
    except Exception as e:
        return _err("clip_write", e)


def _is_ascii(text):
    try:
        text.encode("ascii")
        return True
    except Exception:
        return False


# 2026-10-11 实测：uiautomation SendKeys 打 emoji 会丢字（😀 → U+F600 乱码）。
# SendInput + KEYEVENTF_UNICODE 逐 UTF-16 码元发，实测 'A😀B' 完整落进去。
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_KEYUP = 0x0002
_INPUT_KEYBOARD = 1
_VK_RETURN = 0x0D
_VK_TAB = 0x09


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _send_unicode(text):
    """逐 UTF-16 码元发（emoji = 一对代理码元）。\n→回车、\t→Tab、\r 跳过。"""
    units = []
    for ch in text:
        if ch == "\n":
            units.append((_VK_RETURN, 0, False))
        elif ch == "\t":
            units.append((_VK_TAB, 0, False))
        elif ch == "\r":
            continue
        else:
            b = ch.encode("utf-16-le")
            for i in range(0, len(b), 2):
                units.append((0, int.from_bytes(b[i:i + 2], "little"), True))
    if not units:
        return 0
    arr = (_INPUT * (len(units) * 2))()
    for i, (vk, scan, uni) in enumerate(units):
        for j in (0, 1):
            it = arr[i * 2 + j]
            it.type = _INPUT_KEYBOARD
            flags = (_KEYEVENTF_UNICODE if uni else 0) | (_KEYEVENTF_KEYUP if j else 0)
            it.u.ki = _KEYBDINPUT(vk, scan, flags, 0, None)
    return ctypes.windll.user32.SendInput(len(arr), arr, ctypes.sizeof(_INPUT))


def type_text(text, ref=None):
    """打字。非 ASCII（含 emoji）走 SendInput 逐码元；纯 ASCII 走原来的 SendKeys。
    有 ref 时先把它的顶层窗口带到前台并聚焦（否则字会落到别的窗口上）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    ctrl = None
    if ref:
        ctrl = _REFS.get(ref)
        if ctrl is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
        _top = _safe(lambda: ctrl.GetTopLevelControl())
        if _top is not None:
            _hwnd = _safe(lambda: _top.NativeWindowHandle)
            if _hwnd:
                _bring_front(_hwnd)
        _safe(lambda: ctrl.SetFocus())
    try:
        if not _is_ascii(text):
            sent = _send_unicode(text)
            if sent:
                return {"ok": True, "chars": len(text), "by": "sendinput-unicode", "sent": sent}
        if ctrl is not None:
            ctrl.SendKeys(text)
        else:
            auto.SendKeys(text)
    except Exception as e:
        return _err("type", e)
    return {"ok": True, "chars": len(text)}


_KEYMAP = {
    "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win",
    "enter": "{Enter}", "return": "{Enter}", "tab": "{Tab}",
    "esc": "{Esc}", "escape": "{Esc}",
    "del": "{Delete}", "delete": "{Delete}", "backspace": "{Backspace}",
    "space": "{Space}", "up": "{Up}", "down": "{Down}", "left": "{Left}", "right": "{Right}",
    "home": "{Home}", "end": "{End}", "pageup": "{PageUp}", "pagedown": "{PageDown}",
    "f1": "{F1}", "f2": "{F2}", "f3": "{F3}", "f4": "{F4}", "f5": "{F5}", "f6": "{F6}",
    "f7": "{F7}", "f8": "{F8}", "f9": "{F9}", "f10": "{F10}", "f11": "{F11}", "f12": "{F12}",
    "insert": "{Insert}", "prtsc": "{PrintScreen}",
}


def keys(combo):
    """快捷键：'ctrl+s' / 'alt+f4' / 'enter'。
    单键媒体/锁键走 VK 直发（SendKeys 不认）：media_play / media_next /
    media_prev / vol_up / vol_down / mute / capslock / numlock / printscreen。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    parts = [p.strip() for p in combo.replace("+", " ").split() if p.strip()]
    mods, last = "", None
    for p in parts:
        k = p.lower()
        if k in ("ctrl", "control", "alt", "shift", "win"):
            mods += "{%s}" % _KEYMAP[k]
        else:
            last = p
    if last is None:
        return {"ok": False, "err": "没有主键"}
    k = last.lower()
    if not mods and k in _VK_TAP:
        try:
            _tap_vk(_VK_TAP[k])
        except Exception as e:
            return _err("keys", e)
        return {"ok": True, "sent": "vk:0x%02X" % _VK_TAP[k]}
    if k in _KEYMAP:
        key = _KEYMAP[k]
    elif len(last) == 1:
        key = last
    else:
        key = "{%s}" % last
    try:
        auto.SendKeys(mods + key)
    except Exception as e:
        return _err("keys", e)
    return {"ok": True, "sent": mods + key}
def launch(name):
    """按开始菜单名起一个应用（记事本、计算器…）。"""
    try:
        subprocess.Popen(["cmd", "/c", "start", "", name], shell=False,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        return _err("launch", e)
    return {"ok": True, "launched": name}



# ── Extended actions (navigation, scrolling, dragging, clipboard, window control) ──
#   尺子：这一件我有没有别的路？没有的才补。剪视频要用的也在这一批里。
#   读全一块字 → scrape ｜ 值 → get_value/set_value ｜ 窗口摆位 → window
#   一串动作 → multi ｜ 开文件 → open ｜ 通知 → notify ｜ 媒体键 → keys

_user32 = ctypes.windll.user32

_SW_CMD = {"show": 5, "hide": 0, "minimize": 6, "maximize": 3, "restore": 9}
_WIN_OPS = ["list", "active", "activate", "close", "move", "resize",
            "topmost", "untopmost"] + sorted(_SW_CMD)

_ME_BTN = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010),
           "middle": (0x0020, 0x0040)}

_VK_TAP = {
    "media_play": 0xB3, "play": 0xB3, "media_next": 0xB0, "next_track": 0xB0,
    "media_prev": 0xB1, "prev_track": 0xB1, "media_stop": 0xB2,
    "vol_up": 0xAF, "vol_down": 0xAE, "vol_mute": 0xAD, "mute": 0xAD,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
    "pause": 0x13, "apps": 0x5D, "printscreen": 0x2C,
}


class _WRECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _hwnd_of(ctrl):
    return _safe(lambda: ctrl.NativeWindowHandle)


def _find_window(name=None, handle=None, ref=None, exact=False):
    """按 ref / handle / 名字找顶层窗口 → (hwnd, title)。"""
    if ref:
        c = _REFS.get(ref)
        if c is None:
            return None, None
        top = _safe(lambda: c.GetTopLevelControl())
        return _hwnd_of(top), (_safe(lambda: top.Name) or "")
    if handle:
        return int(handle), ""
    if name:
        root, _e = _root()
        for w in _safe(lambda: root.GetChildren(), []):
            nm = (_safe(lambda: w.Name) or "").strip()
            if not nm:
                continue
            if (nm.lower() == name.lower()) if exact else (name.lower() in nm.lower()):
                return _hwnd_of(w), nm
    return None, None


def window(op="list", ref=None, handle=None, name=None, exact=False,
           x=None, y=None, w=None, h=None):
    """窗口这一只：list（列窗口）/ active（现在谁在前台）/ activate / minimize /
    maximize / restore / close / move / resize / topmost / untopmost。
    找窗口：ref（元素）/ handle / name（名字，默认包含匹配，exact=True 全等）。
    move/resize 给 x,y,w,h（可只给一部分，没给的保持原样）。"""
    if op == "list":
        return windows()
    if op == "active":
        fg = _safe(lambda: auto.GetForegroundControl())
        t = _safe(lambda: fg.GetTopLevelControl()) if fg is not None else None
        return {"ok": True, "title": (_safe(lambda: t.Name) or ""), "handle": _hwnd_of(t)}
    hwnd, title = _find_window(name=name, handle=handle, ref=ref, exact=exact)
    if not hwnd:
        return {"ok": False, "err": "没找到窗口（name=%r handle=%r ref=%r）" % (name, handle, ref)}
    hwnd = int(hwnd)
    try:
        if op in _SW_CMD:
            _user32.ShowWindow(hwnd, _SW_CMD[op])
            if op in ("show", "restore", "maximize"):
                _activate(hwnd)
            return {"ok": True, "op": op, "title": title, "handle": hwnd}
        if op == "activate":
            got = _activate(hwnd)
            fg = _fg_hwnd()
            if got and fg == hwnd:
                return {"ok": True, "op": op, "title": title, "handle": hwnd,
                        "foreground": {"handle": fg, "title": _fg_title()}}
            return {"ok": False, "op": op, "handle": hwnd,
                    "err": "没能把窗口带到前台；现在前台是 %r（handle=%s）"
                           % (_fg_title(), fg),
                    "foreground": {"handle": fg, "title": _fg_title()}}
        if op == "close":
            _user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
            return {"ok": True, "op": op, "title": title, "handle": hwnd}
        if op in ("topmost", "untopmost"):
            ins = -1 if op == "topmost" else -2
            _user32.SetWindowPos(hwnd, ins, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            return {"ok": True, "op": op, "title": title, "handle": hwnd}
        if op in ("move", "resize"):
            r = _WRECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(r))
            nx = r.left if x is None else int(x)
            ny = r.top if y is None else int(y)
            nw = (r.right - r.left) if w is None else int(w)
            nh = (r.bottom - r.top) if h is None else int(h)
            _user32.MoveWindow(hwnd, nx, ny, nw, nh, True)
            return {"ok": True, "op": op, "rect": [nx, ny, nw, nh],
                    "title": title, "handle": hwnd}
    except Exception as e:
        return _err("window", e)
    return {"ok": False, "err": "未知 op: %s" % op, "ops": _WIN_OPS}


def scrape(ref=None, name=None, keyword=None, limit=500, max_depth=25,
           budget=10.0, max_chars=30000, dedupe=True):
    """把一块地方的字全读出来（网页正文 / 聊天记录 / 记事本内容 / 面板文字）。
    ref 给元素、name 给窗口名；都不给＝整个桌面。
    keyword 给了就只留含它的行；dedupe=False 保留重复行。
    Chromium 窗口自动转到渲染器（网页内容在那儿，从窗口走是看不到的）。"""
    if auto is None:
        return {"ok": False, "err": "uiautomation 不可用: %s" % _AUTO_ERR}
    if ref:
        ctrl = _REFS.get(ref)
        if ctrl is None:
            return {"ok": False, "err": "ref 不存在: %s" % ref}
    elif name:
        hwnd, title = _find_window(name=name)
        if not hwnd:
            return {"ok": False, "err": "没找到窗口: %s" % name}
        ctrl = _safe(lambda: auto.ControlFromHandle(hwnd))
        if ctrl is None:
            return {"ok": False, "err": "拿不到窗口控件: %s" % name}
    else:
        ctrl, _e = _root()
        if ctrl is None:
            return _err("GetRootControl", _e)
    if ctrl is None:
        return _err("scrape", "没有根控件")
    cls = _safe(lambda: ctrl.ClassName) or ""
    if "Chrome_WidgetWin" in cls:
        p = _safe(lambda: ctrl.PaneControl(ClassName="Chrome_RenderWidgetHostHWND",
                                           searchDepth=60))
        if p is not None and _safe(lambda: p.Exists(maxSearchSeconds=1.5), False):
            ctrl = p
    kw = (keyword or "").lower()
    lines, seen = [], set()
    t0 = time.time()
    total = [0]

    def push(s):
        s = (s or "").strip()
        if not s or (kw and kw not in s.lower()):
            return
        if dedupe and s in seen:
            return
        seen.add(s)
        total[0] += len(s) + 1
        if total[0] <= max_chars and len(lines) < limit:
            lines.append(s)

    def rec(c, depth, parent_name=""):
        if depth > max_depth or len(lines) >= limit or time.time() - t0 > budget:
            return
        nm = (_safe(lambda: c.Name) or "").strip()
        if nm and nm != parent_name:
            push(nm)
        try:
            vp = c.GetValuePattern()
            if vp is not None:
                v = (vp.Value or "").strip()
                if v and v != nm:
                    push(v)
        except Exception:
            pass
        for k in _safe(lambda: c.GetChildren(), []):
            if len(lines) >= limit or time.time() - t0 > budget:
                return
            rec(k, depth + 1, nm)

    rec(ctrl, 0)
    text = "\n".join(lines)
    return {"ok": True, "lines": len(lines), "chars": len(text), "text": text,
            "truncated": total[0] > max_chars,
            "secs": round(time.time() - t0, 2)}


def get_value(ref):
    """读一个控件的值（ValuePattern）。记事本编辑区、输入框、地址栏、单元格都吃这个。"""
    ctrl = _REFS.get(ref) if ref else None
    if ctrl is None:
        return {"ok": False, "err": "ref 不存在: %s" % ref}
    out = {"ok": True, "name": _safe(lambda: ctrl.Name) or "",
           "type": _safe(lambda: ctrl.ControlTypeName) or ""}
    try:
        vp = ctrl.GetValuePattern()
        out["value"] = (vp.Value if vp is not None else None)
    except Exception as e:
        out["value"] = None
        out["err"] = "ValuePattern: %s" % e
    return out


def set_value(ref, text):
    """直接把值写进去（ValuePattern.SetValue）——比逐字打快，也不看焦点。
    有些控件只读，设不进去就报错，不静默。"""
    ctrl = _REFS.get(ref) if ref else None
    if ctrl is None:
        return {"ok": False, "err": "ref 不存在: %s" % ref}
    try:
        vp = ctrl.GetValuePattern()
        if vp is None:
            return {"ok": False, "err": "这个控件没有 ValuePattern（改用 type）"}
        vp.SetValue(text, waitTime=0)
        return {"ok": True, "chars": len(text or ""), "ref": ref}
    except Exception as e:
        return _err("set_value", e)


def multi(ops, stop_on_error=True, interval=0.08):
    """一串动作按顺序做完（批量）。
    ops=[{"action":"click","ref":"e3"},{"action":"type","text":"你好"},
         {"action":"keys","combo":"ctrl+s"}]
    每个动作的字段跟单独调它时一样；stop_on_error=True 时第一个失败就停。"""
    signal = _current_signal()
    if not isinstance(ops, list) or not ops:
        return {"ok": False, "err": "ops 要给一串动作（list）"}
    out, failed = [], None
    for i, op in enumerate(ops[:60]):
        if signal is not None and signal.is_set():
            return {"ok": False, "cancelled": True, "done": len(out), "failed_at": failed, "steps": out}
        if not isinstance(op, dict) or not op.get("action"):
            out.append({"i": i, "ok": False, "err": "第 %d 个不是 {action:...}" % i})
            failed = i
            break
        a = op["action"]
        kw = {k: v for k, v in op.items() if k != "action"}
        try:
            r = call(a, **kw)
        except Exception as e:
            r = {"ok": False, "err": repr(e)}
        ok = bool(r.get("ok")) if isinstance(r, dict) else bool(r)
        row = {"i": i, "action": a, "ok": ok}
        if not ok:
            row["err"] = str((r or {}).get("err") if isinstance(r, dict) else r)[:200]
            failed = i
        out.append(row)
        if not ok and stop_on_error:
            break
        if signal is None:
            time.sleep(interval)
        else:
            signal.wait(interval)
    if signal is not None and signal.is_set():
        return {"ok": False, "cancelled": True, "done": len(out), "failed_at": failed, "steps": out}
    return {"ok": failed is None, "done": len(out), "failed_at": failed, "steps": out}


def open_path(path):
    """用默认程序打开文件 / 文件夹 / 网址（os.startfile）。"""
    if not path:
        return {"ok": False, "err": "没给 path"}
    try:
        os.startfile(path)
    except Exception as e:
        return _err("open", e)
    return {"ok": True, "opened": path}


_TOAST_PS = r"""$ErrorActionPreference = "Stop"
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$n = $t.GetElementsByTagName("text")
$null = $n.Item(0).AppendChild($t.CreateTextNode($env:HELLO_PC_TOAST_TITLE))
$null = $n.Item(1).AppendChild($t.CreateTextNode($env:HELLO_PC_TOAST_MSG))
$toast = [Windows.UI.Notifications.ToastNotification]::new($t)
$app = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
"""


def notify(title="hello-pc", message="", timeout=15):
    """右下角弹一条 Windows 通知。"""
    env = dict(os.environ)
    env["HELLO_PC_TOAST_TITLE"] = str(title or "hello-pc")[:64]
    env["HELLO_PC_TOAST_MSG"] = str(message or "")[:256]
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-Command", _TOAST_PS],
                           env=env, capture_output=True, timeout=timeout)
    except Exception as e:
        return _err("notify", e)
    err = (p.stderr or b"").decode("utf-8", "ignore").strip()
    if p.returncode != 0:
        return {"ok": False, "err": "powershell 退出码 %s: %s" % (p.returncode, err[:300])}
    return {"ok": True, "title": env["HELLO_PC_TOAST_TITLE"], "message": env["HELLO_PC_TOAST_MSG"]}


def _tap_vk(vk):
    """单键直发（媒体键/锁键走这条——SendKeys 不认它们）。"""
    _user32.keybd_event(int(vk), 0, 0, 0)
    time.sleep(0.03)
    _user32.keybd_event(int(vk), 0, 2, 0)


# ── 一个入口 ──────────────────────────────────────────────────────────
_ACTIONS = {
    # 眼（读）
    "screenshot": screenshot, "windows": windows, "find": find, "tree": tree,
    "wait": wait, "cursor": cursor, "scrape": scrape, "get_value": get_value,
    # 手（动）
    "click": click, "type": type_text, "keys": keys, "launch": launch,
    "move": move, "scroll": scroll, "drag": drag, "rclick": rclick,
    "set_value": set_value, "open": open_path, "notify": notify,
    "multi": multi, "window": window,
    # 剪贴板
    "clip_read": clip_read, "clip_write": clip_write,
}


# ── 动作后等变化：observe=true（2026-12-15 元素树事件闭环）──────────────
_OBSERVABLE = {"click", "rclick", "type", "keys", "set_value", "drag", "scroll", "multi"}


def _target_hwnd(kw):
    """从 ref 找它所在的顶层窗口；没有 ref 就取当前前台窗口。"""
    ref = kw.get("ref") or kw.get("from_ref")
    if ref and ref in _REFS:
        ctrl = _REFS[ref]
        top = _safe(lambda: ctrl.GetTopLevelControl())
        if top is not None:
            h = _safe(lambda: int(top.NativeWindowHandle))
            if h:
                return h
    try:
        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def _observed(action, fn, kw):
    """动作 → 等界面变化 → 只回 diff（changed 行）+ 变化节点的 ref（nodes）。"""
    try:
        timeout = float(kw.pop("timeout", None) or 0.8)
    except Exception:
        timeout = 0.8
    expect = kw.pop("expect", None)
    expect_gone = bool(kw.pop("expect_gone", False))
    hwnd = _target_hwnd(kw)
    if not hwnd:
        return fn(**kw)
    try:
        from . import watch as _ww
    except Exception as e:
        r = fn(**kw)
        if isinstance(r, dict):
            r["observe_err"] = repr(e)[:200]
        return r
    box = {}

    def _do():
        r = fn(**kw)
        box["r"] = r
        return r

    try:
        obs = _ww.watch(hwnd, _do, timeout=timeout, info_fn=_info,
                        expect=expect, expect_gone=expect_gone)
    except Exception as e:
        if "r" not in box:
            try:
                box["r"] = fn(**kw)
            except Exception as e2:
                return _err(action, e2)
        r = box["r"] if isinstance(box.get("r"), dict) else {"ok": True}
        r["observe_err"] = repr(e)[:200]
        return r
    r = box.get("r")
    if not isinstance(r, dict):
        r = {"ok": bool(r)}
    r["changed"] = obs.get("changed", [])
    r["nodes"] = obs.get("nodes", [])
    r["observe"] = {"why": obs.get("why"), "ms": obs.get("ms")}
    if obs.get("baseline_reset"):
        r["observe"]["baseline_reset"] = True
    return r


def call(action, **kw):
    fn = _ACTIONS.get(action)
    if fn is None:
        return {"ok": False, "err": "未知 action: %s" % action,
                "actions": sorted(_ACTIONS)}
    # 这一行覆盖所有 action：UIA 的线程前提在这里一次性保证，
    # 免得以后新加的动作又踩同一个坑。
    _ensure_uia_thread()
    observe = kw.pop("observe", False)
    if observe and action in _OBSERVABLE:
        return _observed(action, fn, kw)
    return fn(**kw)


# ── 命令行入口 ────────────────────────────────────────────────────────
def _cli_value(v):
    """CLI 参数都是字符串：true/false→bool，整数→int，小数→float，[...]/{...}→json，其余原样。"""
    low = v.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("none", "null"):
        return None
    if v[:1] in "[{":
        import json
        try:
            return json.loads(v)
        except Exception:
            return v
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


def main(argv=None):
    """python -m hello_pc.hands <action> [key=value ...]

    Examples:
        python -m hello_pc.hands windows
        python -m hello_pc.hands find value=保存 limit=3
        python -m hello_pc.hands click ref=e3 observe=true expect=已保存 timeout=3
        python -m hello_pc.hands actions          # list actions + signatures
        python -m hello_pc.hands selftest
    """
    import sys
    import json
    import inspect

    args = list(sys.argv[1:] if argv is None else argv)
    act = args[0] if args else "selftest"
    kw = {}
    for a in args[1:]:
        if "=" in a:
            k, v = a.split("=", 1)
            kw[k] = _cli_value(v)
    if act in ("actions", "help", "-h", "--help"):
        for name in sorted(_ACTIONS):
            try:
                sig = str(inspect.signature(_ACTIONS[name]))
            except Exception:
                sig = "()"
            print("%-11s %s" % (name, sig))
        return
    if act == "selftest":
        print(json.dumps(screenshot(name="selftest"), ensure_ascii=False))
        w = windows()
        print("windows:", w.get("count"), [x["name"][:30] for x in w.get("windows", [])][:8])
        f = find(kw.get("q", "VSCode"))
        print("find:", f.get("count"), "secs", f.get("secs"),
              [h["name"][:30] for h in f.get("hits", [])][:5])
        return
    print(json.dumps(call(act, **kw), ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()

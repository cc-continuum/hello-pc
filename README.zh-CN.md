<div align="center">

# hello-pc

**面向 AI Agent 的事件驱动 Windows 桌面操作手。**  
发一次动作 → 订阅原生 UIA 事件 → 按语义 `expect` / `expect_gone` 等待 → 只回一份净 diff。

[English](README.md) · [简体中文](README.zh-CN.md)

[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](#安装)

</div>

> **许可声明（源码可见 · 禁止商用）**  
> 本项目采用 **[PolyForm Noncommercial License 1.0.0](LICENSE)**，属于 **Source-Available（源码可见、非商用许可）**，**不是** OSI 定义的开源软件许可。  
> 你可以自由阅读、学习、修改、用于个人和学术研究；未经作者书面授权，**禁止任何形式的商用**。  
> 坦诚说明：作为版权人，作者自己的商业产品（**CC（Continuum Core）**）中也使用这份 Windows 桌面操作模块。

---

## 为什么做 `hello-pc`？

大多数桌面 Agent 至今还在跑一套又慢又脆的盲操作循环：

```text
截整屏 → 视觉模型猜坐标 → click(x, y) → 死等 2 秒 → 再截屏 → "还在加载中…" → 再等 2 秒 → 再截屏
```

这套做法耗 Token、换个分辨率就点歪，而且遇到「搜索中…」「保存中…」过渡态或页面跳动的在线人数噪音就会提前醒来，白白多跑好几轮。

`hello-pc` 把它换成了一套**基于 Windows 原生 UI Automation（UIA）的事件驱动闭环**：

1. **按控件 `ref` 操作，不靠猜坐标**：`find` / `tree` 给真实控件发临时句柄（`e1`、`e2`…），点的是「那个按钮」，不是易漂移的屏幕像素。
2. **原生事件订阅（`observe=True`）**：直接挂 UIA `StructureChanged` / `PropertyChanged` 事件（本地 WinForms 靶窗实测 8–37 ms 到首条事件，5 次），收到首条事件后 15 ms 排空连发队列，把一串抖动合并成一次读树。
3. **语义等待与净 diff（`expect` / `expect_gone`）**：告诉它你真正等什么（如 `expect="已保存"` 或 `expect_gone="加载中"`）。过渡态和背景噪音直接过滤，起点 `start` 固定，收尾统一算 `diff(start, latest)`，**一次工具调用直接拿到最终结果**。
4. **意外弹窗立刻刹停**：等待期间如果突然冒出新的顶层报错窗或确认框，立刻刹停返回 `why="new_window:<窗口名>"`，绝不傻等超时。
5. **基线校验 + 防挂死探活**：每次 diff 前校验 `IsWindow` / 进程 `PID` / 基线时效（失效自动重置基线）；读树开启 COM `TransactionTimeout`，到点用 `SendMessageTimeoutW(WM_NULL, SMTO_ABORTIFHUNG)` 探活，明确区分「活着只是慢」和「窗口真卡死（`*_hung`）」。
6. **单入口设计**：对外只有一个 `call(action, **kw)`，接入 LLM 工具表只占 1 条 schema；同时将「只读（眼）」和「动手（手）」清晰分栏，方便宿主 Runtime 接入权限门控。

---

## 工作闭环

```text
call("click", ref="e3", observe=True, expect="Saved", timeout=3.0)
   │
   ├─► 自动保证工作线程 UIA COM 初始化（支持线程池调用）
   ├─► 校验窗口基线（IsWindow / PID / TTL）
   ├─► 订阅目标窗口 UIA StructureChanged + PropertyChanged
   ├─► 执行动作（click / type / keys / set_value / multi ...）
   ├─► 事件驱动等待（15ms 排空）：
   │     ├─ 冒出新顶层窗口？ ──► 立刻刹停（why="new_window:<窗口名>"）
   │     ├─ 计算净 diff（start -> latest）：
   │     │    ├─ 命中 expect / expect_gone？ ──► 立刻收手（why="expect"）
   │     │    └─ 只是过渡态 / 噪音？ ──► 继续等，不打扰模型
   │     └─ 到达超时？ ──► SendMessageTimeoutW 探活（why="expect_not_met" 或 "timeout"；探活失败带 "_hung" 后缀）
   └─► 返回 { ok, changed: [...净 diff...], nodes: [...新节点 ref...], observe: { why, ms } }
```

---

## 安装

环境要求：Windows 10 / 11，Python 3.10+。

```bash
git clone <your-repo-url> hello-pc
cd hello-pc
pip install -e .
```

全部依赖均为宽松许可：`uiautomation`（MIT）、`comtypes`（MIT）、`pywin32`（PSF）、`Pillow`（HPND）。

---

## 快速上手

```python
from hello_pc import call

# 1. 查看当前窗口列表
print(call("windows"))

# 2. 按名称查找按钮（拿到临时句柄 ref，例如 "e1"）
hits = call("find", value="保存", by="name", limit=3)
ref = hits["hits"][0]["ref"]

# 3. 点击并语义等待「已保存」出现在净 diff 里
res = call("click", ref=ref, observe=True, expect="已保存", timeout=3.0)
print(res["observe"])   # 例如 {'why': 'expect', 'ms': 412.6}
print(res["changed"])   # 精简的净 diff 行（+ / - / ~）
```

### 可直接复现的示例

- **记事本最小示例**：
  ```bash
  python examples/notepad_quickstart.py
  ```
- **三步异步操场对比（`observe` vs `observe + expect` + 意外弹窗刹停）**：
  ```bash
  python examples/async_playground_demo.py
  ```
- **单元测试**：
  ```bash
  python -m unittest discover -s tests -v
  ```

### 命令行（CLI）

每个动作都能在 shell 里直接调——给那些能跑命令、但不走 MCP 的 agent 用：

```bash
python -m hello_pc windows
python -m hello_pc find value=保存 limit=3
python -m hello_pc click ref=e3 observe=true expect=已保存 timeout=3
python -m hello_pc actions          # 列出全部动作与参数签名
```

参数值按类型推断：`true`/`false` → bool，`5` → int，`3.0` → float，`[1,2,3]` → list，其余保持字符串。

### MCP 接入

仓库自带一个 MCP server（stdio），把整只手包成**一个工具** `hello_pc(action, params)`：

```bash
pip install -e ".[mcp]"
python -m hello_pc.mcp_server
```

客户端配置（Claude Desktop / Cursor / 任何 MCP 宿主）：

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

装好后也可以直接用命令 `hello-pc-mcp`。工具说明里列了全部 23 个动作与参数；只读（眼）和动手（手）分开列，方便宿主权限门控先放眼。

---

## 动作列表

`call(action, **kw)` 共提供 23 个动作，读写分离：

| 分类 | 动作 | 说明 |
|---|---|---|
| **只读（眼）** | `windows`, `find`, `tree`, `wait`, `scrape`, `get_value`, `cursor`, `screenshot` | 无副作用；`screenshot` 支持 `region` 局部截屏省 Token |
| **动手（手）** | `click`, `rclick`, `type`, `keys`, `set_value`, `drag`, `scroll`, `move`, `launch`, `open`, `window`, `multi`, `notify` | 界面变更类动作均支持 `observe=True`、`expect`、`expect_gone`、`timeout` |
| **剪贴板** | `clip_read`, `clip_write` | 读写文本剪贴板 |

如果宿主框架需要支持中途取消长等待，可注册取消信号回调：

```python
import threading
from hello_pc import set_cancel_provider

stop_event = threading.Event()
set_cancel_provider(lambda: stop_event)
```

---

## 边界说明与出处

本仓库**仅包含**独立解耦后的 Windows 桌面操作层（`hello_pc/watch.py` 与 `hello_pc/hands.py`）。

它抽离自 **CC（Continuum Core）** —— 一套本地优先的持续心智与自主执行框架：

- 记忆网、结晶演化、主动感知、权限状态机与服务端架构均**不在**本仓库范围内。
- CC 记忆架构在 **LongMemEval-V2** 上取得了 **79.38%** 的可复算实测成绩（完整可复算日志与评测脚本已提交维护者审核，目前等待审核回音，未宣称「已上榜」）。

---

## 许可协议

Copyright (c) 2026 CC（Continuum Core） / hello-pc Authors.  
本仓库使用 **[PolyForm Noncommercial License 1.0.0](LICENSE)**（`PolyForm-Noncommercial-1.0.0`）。

- **允许**：个人使用、学习研究、代码审阅、非商业项目集成。
- **禁止**：未经书面授权的商业使用、SaaS 转售、嵌入商业软件。
- **作者说明**：作者作为版权持有人，也在自有商业产品（CC（Continuum Core））中使用本模块。

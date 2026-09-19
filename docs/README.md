# dis-appear 文档中心

> 网页重复性劳动自动化系统 — 基于 Playwright + AI 自愈定位器的"脚本驱动，AI 辅助"闭环。

**文档索引**：
- [架构设计](architecture.md) — 系统架构、模块划分、数据流
- [项目进展](项目进展.md) — 开发进度、已完成/待完成功能
- [主入口源码](../main.py) — 应用入口、启动流程

---

## 概述

dis-appear 是一个专注于任意网页重复性劳动自动化的 Python 框架。核心设计理念是 **"脚本驱动，AI 辅助"**：

- **脚本执行层** — [BaseScript](../scripts/base_script.py) 提供 20+ 原子操作，负责高效、可靠地执行预设操作
- **自愈定位器** — [BrowserService._setup_healer()](../services/browser_service.py#L106-L143) 在元素定位失败时自动修复（六级管道：启发式 → DOM 模糊 → AI）
- **AI 决策层** — [AIPlanner](../scripts/orchestration/ai_planner.py) 将高级任务（如"完成日报填写"）分解为可执行的编排图步骤，逐步固化

**设计哲学**：BaseScript 提供**原子操作**（click, fill, select, hover 等不可拆分的基础能力），**复杂的业务流程由 AI Planner 组合原子操作自动生成编排图**，并通过置信度驱动的缓存机制逐步固化。

---

## 快速开始

### 环境要求

- Python >= 3.11
- Microsoft Edge (或 Chromium)
- uv (包管理器)

### 安装

```bash
uv sync
uv run pytest                       # 验证安装
uv run playwright install chromium  # 安装浏览器（如需）
```

### 运行

```bash
uv run python main.py                             # 执行默认脚本
uv run python main.py script=example_game         # 指定脚本
uv run python main.py script=my_script headless=true  # 无头模式
```

### 配置

三级配置合并（优先级递增），详见 [ConfigCenter 源码](../core/config_center.py)：

```
代码默认值 < config/config.yaml < 环境变量 DA_*
```

```bash
# 环境变量覆盖示例
DA_BROWSER__HEADLESS=true uv run python main.py
```

### 启用 AI 修复

```yaml
# config.yaml
healer:
  enable_ai_repair: true          # 启用 AI 修复 (Level 5)
llm:
  provider: groq                  # groq | openai | deepseek（内置默认地址）
                                  # 其他 provider 需同时配置 base_url
  api_key: ${LLM_API_KEY}
  model: deepseek-r1-distill-llama-70b
```

详见 [BrowserService._setup_healer()](../services/browser_service.py#L106-L143) 三路径降级策略。

---

## BaseScript 原子操作参考

[BaseScript](../scripts/base_script.py) 是所有脚本的基类，提供以下原子操作快捷方法：

### 导航

| 方法 | 说明 |
|------|------|
| [`goto(url)`](../scripts/base_script.py#L206) | 导航到 URL |
| [`wait_for_load()`](../scripts/base_script.py#L227) | 等待页面加载完成 |
| [`get_url()`](../scripts/base_script.py#L316) | 获取当前页面 URL |
| [`get_title()`](../scripts/base_script.py#L320) | 获取当前页面标题 |

### 点击 / 悬停

| 方法 | 说明 |
|------|------|
| [`click(selector, desc)`](../scripts/base_script.py#L211) | 点击元素（自愈定位） |
| [`hover(selector, desc)`](../scripts/base_script.py#L279) | 悬停在元素上（自愈定位） |
| [`focus(selector, desc)`](../scripts/base_script.py#L269) | 聚焦到元素 |

### 表单操作

| 方法 | 说明 |
|------|------|
| [`fill(selector, value, desc)`](../scripts/base_script.py#L217) | 填写输入框 |
| [`select_option(selector, value, desc)`](../scripts/base_script.py#L245) | 选择下拉框选项 |
| [`check(selector, desc)`](../scripts/base_script.py#L251) | 勾选复选框 |
| [`uncheck(selector, desc)`](../scripts/base_script.py#L257) | 取消勾选 |
| [`upload_file(selector, path, desc)`](../scripts/base_script.py#L263) | 上传文件 |

### 键盘 / 滚动

| 方法 | 说明 |
|------|------|
| [`press_key(selector, key, desc)`](../scripts/base_script.py#L285) | 按键（Enter, Tab, Escape 等） |
| [`scroll_into_view(selector, desc)`](../scripts/base_script.py#L291) | 滚动到元素可见 |

### 等待

| 方法 | 说明 |
|------|------|
| [`wait(selector, timeout)`](../scripts/base_script.py#L223) | 等待元素出现 |
| [`sleep(seconds)`](../scripts/base_script.py#L231) | 等待指定秒数 |

### 数据提取

| 方法 | 说明 |
|------|------|
| [`get_text(selector)`](../scripts/base_script.py#L302) | 获取元素文本 |
| [`get_attribute(selector, attr)`](../scripts/base_script.py#L307) | 获取元素属性 |
| [`evaluate(js, *args)`](../scripts/base_script.py#L312) | 执行 JS 并返回结果 |

### 截图 / 框架

| 方法 | 说明 |
|------|------|
| [`screenshot(name)`](../scripts/base_script.py#L235) | 截图 |
| [`switch_frame(selector)`](../scripts/base_script.py#L328) | ⚠️ 预留：仅记录目标 iframe，后续操作尚未路由到该 frame（见下方说明） |
| [`switch_to_default_frame()`](../scripts/base_script.py#L334) | ⚠️ 预留：仅清空 iframe 记录 |

---

## 编排节点参考

[编排系统](../scripts/orchestration/nodes.py) 定义了 23 种节点类型，供 AI Planner 生成执行图：

| 分类 | 节点 | 说明 |
|------|------|------|
| **导航** | `NavigateNode` | 导航到 URL |
| | `WaitForLoadNode` | 等待页面加载 |
| **点击** | `ClickNode` | 点击元素 |
| | `HoverNode` | 悬停元素 |
| | `FocusNode` | 聚焦元素 |
| **表单** | `FillNode` | 填写输入框 |
| | `SelectNode` | 选择下拉框 |
| | `CheckNode` / `UncheckNode` | 勾选/取消 |
| | `UploadFileNode` | 上传文件 |
| **键盘** | `PressKeyNode` | 按键操作 |
| | `ScrollIntoViewNode` | 滚动可见 |
| **等待** | `WaitNode` | 等待元素 |
| | `SleepNode` | 等待秒数 |
| **数据** | `GetTextNode` | 获取文本 |
| | `GetAttributeNode` | 获取属性 |
| | `EvaluateNode` | 执行 JS |
| **框架** | `SwitchFrameNode` | ⚠️ 预留：仅记录 iframe，执行操作未路由（见下方说明） |
| | `SwitchToDefaultFrameNode` | ⚠️ 预留：仅清空 iframe 记录 |
| **截图** | `ScreenshotNode` | 截图 |
| **控制** | `LoopNode` | 循环（break 支持） |
| | `ConditionNode` | 条件分支 |
| | `ScriptRefNode` | 引用 BaseScript |

> ⚠️ **已知限制**：`switch_frame` / `SwitchFrameNode` 目前是**预留接口**——`BaseScript.switch_frame()` 与执行器 `_exec_switch_frame()` 仅记录目标 frame（存到 `_current_frame`），后续 `click`/`fill` 等操作仍作用于主页面，尚未真正路由到 iframe 内。如需在 iframe 内操作，请暂时直接使用原生 `page.frame_locator()`。

---

## 项目结构

```
dis-appear/
├── main.py                 # 应用入口
├── core/                   # 核心框架层
│   ├── config_center.py    #   统一配置中心
│   ├── log_center.py       #   统一日志中心
│   └── service_locator.py  #   服务定位器（IoC 容器）
├── services/               # 服务层
│   └── browser_service.py  #   浏览器服务（Playwright + 自愈包装）
├── scripts/                # 脚本执行层
│   ├── base_script.py      #   脚本基类（20+ 原子操作）
│   ├── script_engine.py    #   脚本引擎（自动发现、注册、按名执行）
│   ├── example_game.py     #   示例脚本
│   ├── heal_knowledge_base.py  # 修复知识库
│   ├── mode_controller.py  #   模式控制器（SCRIPT/AI/MANUAL）
│   └── orchestration/      #   编排系统（23 种节点类型）
│       ├── nodes.py        #   原子节点定义
│       ├── graph.py        #   DAG 图结构
│       ├── executor.py     #   图执行器
│       └── ai_planner.py   #   AI 规划器（LLM + 缓存）
├── config/                 # 配置层
│   ├── settings.py         #   桥接层
│   └── config.yaml         #   默认配置
├── utils/                  # 工具模块
│   └── helpers.py          #   纯函数工具集
├── test/                   # 测试套件（250 个用例）
│   ├── conftest.py         #   共享 fixtures
│   ├── test_config_center.py
│   ├── test_service_locator.py
│   ├── test_log_center.py
│   ├── test_browser_service.py
│   ├── test_script_engine.py
│   ├── test_helpers.py
│   ├── test_orchestration_*.py
│   └── test_*.py
├── knowledge_base/         # 修复记录（自动生成）
├── screenshots/            # 截图（自动生成）
├── logs/                   # 日志（自动生成）
└── docs/                   # 文档
    ├── README.md           #   本文档
    ├── architecture.md     #   架构设计
    └── 项目进展.md           #   开发进展
```

---

## 核心依赖

| 依赖 | 用途 | 配置参考 |
|------|------|----------|
| [Playwright](https://playwright.dev/python/) | 浏览器自动化 | [browser_service.py](../services/browser_service.py) |
| [playwright-healer](https://pypi.org/project/playwright-healer/) | 自愈定位器引擎 | [BrowserService._setup_healer()](../services/browser_service.py#L106-L143) |
| PyYAML | 配置文件解析 | [config.yaml](../config/config.yaml) |
| pytest / pytest-asyncio / pytest-mock | 测试框架 | [conftest.py](../test/conftest.py) |

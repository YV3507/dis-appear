# dis-appear

> 网页重复性劳动自动化系统 — 基于 Playwright + AI 自愈定位器的"脚本驱动，AI 辅助"闭环。

**设计文档索引**：
- [架构设计](architecture.md) — 系统架构、模块划分、数据流
- [项目进展](项目进展.md) — 开发进度、已完成/待完成功能
- [主入口源码](../main.py) — 应用入口、启动流程

---

## 概述

dis-appear 是一个专注于任意网页重复性劳动自动化的 Python 框架。核心设计理念是 **"脚本驱动，AI 辅助"**：

- **脚本执行层** — [BaseScript](../scripts/base_script.py) 负责高效、可靠地执行预设操作（登录、数据填报、批量操作等）
- **自愈定位器** — [BrowserService._setup_healer()](../services/browser_service.py#L90-L138) 在元素定位失败时自动修复（启发式 → DOM 模糊 → AI 修复六级管道，AI 修复通过 `llm.*` 配置段统一控制）
- **AI 决策层** — [AIPlanner](../scripts/orchestration/ai_planner.py) 将高级任务（如"完成日报填写"）分解为可执行的编排图步骤

---

## 快速开始

### 环境要求

- Python >= 3.11
- Microsoft Edge (或 Chromium)
- uv (包管理器)

### 安装

```bash
# 克隆项目后
uv sync

# 运行测试
uv run pytest

# 如有需要，安装 Playwright 浏览器
uv run playwright install chromium
```

### 运行

```bash
# 执行默认脚本（example_game）
uv run python main.py

# 指定脚本
uv run python main.py script=example_game
```

### 配置

项目使用三级配置合并（优先级递增），详见 [ConfigCenter 源码](../core/config_center.py)：

1. **默认值** — 代码内嵌（详见 [settings.py load_defaults()](../config/settings.py#L28-L76)）
2. **YAML 文件** — [config/config.yaml](../config/config.yaml)
3. **环境变量** — `DA_` 前缀，双下划线 `__` 表示嵌套路径

```bash
# 环境变量覆盖示例
DA_BROWSER__HEADLESS=true uv run python main.py

# 等效于 config.yaml 中 browser.headless = true
```

### 启用 AI 修复

项目 `llm.*` 配置段与 playwright-healer 自愈引擎打通，统一配置源：

```yaml
# config.yaml — 详见 [config.yaml](../config/config.yaml#L57-L66)
healer:
  enable_ai_repair: true          # 启用 AI 级别修复 (Level 5)
llm:
  provider: groq                  # groq | openai | deepseek | gemini
  api_key: ${LLM_API_KEY}         # 设置环境变量或直接填写
  model: llama-3.3-70b-versatile
```

AI 修复的完整配置流程详见 [BrowserService._setup_healer()](../services/browser_service.py#L90-L138) 三路径降级策略。

---

## 项目结构

```
dis-appear/
├── main.py                 # 应用入口 — [main()](../main.py#L55-L130)
├── core/                   # 核心框架层
│   ├── config_center.py    #   统一配置中心（三级合并，类型安全访问）
│   ├── log_center.py       #   统一日志中心（控制台+文件，JSON模式，上下文注入）
│   └── service_locator.py  #   服务定位器（IoC 容器，生命周期管理）
├── services/               # 服务层
│   └── browser_service.py  #   浏览器服务（Playwright + healing 自愈包装）
├── scripts/                # 脚本层
│   ├── base_script.py      #   脚本基类（setup → execute → teardown 生命周期）
│   ├── script_engine.py    #   脚本引擎（自动发现、注册、按名执行）
│   ├── example_game.py     #   示例脚本（以游戏场景展示典型流程）
│   ├── heal_knowledge_base.py  # 修复知识库（持久化修复记录）
│   ├── mode_controller.py  #   模式控制器（SCRIPT/AI/MANUAL 状态机）
│   └── orchestration/      #   编排系统（AI 生成的执行图）
│       ├── nodes.py        #   操作原子单元（Click, Fill, Wait 等节点）
│       ├── graph.py        #   DAG 图结构（拓扑排序、序列化）
│       ├── executor.py     #   图执行器（按序执行、重试、知识库集成）
│       └── ai_planner.py   #   AI 规划器（LLM 生成计划、缓存、渐进固化）
├── config/                 # 配置层
│   ├── settings.py         #   向后兼容桥接（→ ConfigCenter）
│   └── config.yaml         #   默认配置文件
├── utils/                  # 工具模块
│   └── helpers.py          #   纯函数（截图文件名、知识库存取等）
├── test/                   # 测试套件
│   ├── conftest.py         #   共享 fixtures（单例重置、mock 浏览器）
│   ├── test_config_center.py
│   ├── test_service_locator.py
│   ├── test_log_center.py
│   ├── test_browser_service.py
│   ├── test_script_engine.py
│   ├── test_helpers.py
│   ├── test_orchestration_*.py    # 编排系统测试
│   └── test_*.py                  # 其他模块测试
├── knowledge_base/         # 修复记录知识库（自动生成）
├── screenshots/            # 截图存放目录（自动生成）
├── logs/                   # 日志输出目录（自动生成）
└── docs/                   # 文档
    ├── README.md           #   项目概览（本文档）
    ├── architecture.md     #   架构设计
    └── 项目进展.md           #   开发进展
```

---

## 核心依赖

| 依赖 | 用途 | 配置参考 |
|------|------|----------|
| [Playwright](https://playwright.dev/python/) | 浏览器自动化 | [browser_service.py](../services/browser_service.py) |
| [playwright-healer](https://pypi.org/project/playwright-healer/) | 自愈定位器引擎 | [BrowserService._setup_healer()](../services/browser_service.py#L90-L138) |
| PyYAML | 配置文件解析 | [config.yaml](../config/config.yaml) |
| pytest / pytest-asyncio / pytest-mock | 测试框架 | [conftest.py](../test/conftest.py) |

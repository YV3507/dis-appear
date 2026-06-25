# 系统架构

## 总览

整个系统是一个 **"脚本驱动，AI 辅助"** 的闭环，核心是 `playwright-healer` 生产级自愈定位器引擎。

```mermaid
flowchart TD
    A[开始任务] --> B[AI决策层<br>（可选）]
    B --> C[脚本执行层<br>Playwright + Healer]
    C --> D{自愈定位器<br>检测与修复}
    D -- 成功 --> E[任务完成]
    D -- 失败 --> F[LLM诊断与修复<br>（备选方案）]
    F --> G[更新知识库<br>（缓存修复方案）]
    G --> C
```

---

## 应用架构（四层）

### 1. 核心框架层 — `core/`

应用的基础设施，提供 IoC 风格的组件管理。

| 组件 | 文件 | 职责 |
|------|------|------|
| **ConfigCenter** | [core/config_center.py](../core/config_center.py) | 统一配置中心：YAML + 环境变量 + 默认值三级合并，类型安全访问，环境变量插值 |
| **LogCenter** | [core/log_center.py](../core/log_center.py) | 统一日志中心：控制台 + 文件双输出，自动轮转，上下文注入，JSON 模式 |
| **ServiceLocator** | [core/service_locator.py](../core/service_locator.py) | 服务定位器：延迟初始化、单例管理、统一生命周期（init/shutdown） |

#### 配置优先级（后加载覆盖先加载）

详见 [ConfigCenter.load_defaults()](../core/config_center.py#L94-L102) → [load_file()](../core/config_center.py#L104-L124) → [load_env()](../core/config_center.py#L126-L151)

```
默认值 (defaults) < YAML/JSON 文件 < 环境变量 (DA_*)
```

环境变量命名规则：`DA_BROWSER__HEADLESS=true` → `browser.headless = True`（双下划线 `__` 表示嵌套路径分隔）。

#### 服务生命周期

详见 [ServiceLocator 生命周期方法](../core/service_locator.py#L229-L271)

```
注册 → ServiceLocator.register()
  ↓
初始化 → init_all()  (延迟创建 + 调用 Initializable.init())
  ↓
使用 → get() / get_async()
  ↓
关闭 → shutdown_all() (逆序调用 Shutdownable.shutdown())
```

---

### 2. 服务层 — `services/`

封装各领域服务的具体实现，注册到 `ServiceLocator` 统一管理。

| 服务 | 文件 | 职责 |
|------|------|------|
| **BrowserService** | [services/browser_service.py](../services/browser_service.py) | Playwright 浏览器实例生命周期管理、HealingPage 包装、Cookie 持久化、AI 修复配置集成 |

`_setup_healer()` ([源码](../services/browser_service.py#L90-L138)) 按优先级尝试三种配置路径：

1. `enable_ai_repair=true` → 从 `llm.*` 配置段构建 `AIProviderConfig`，通过 `HealerConfig` 启用 AI 修复
2. `use_auto_config=true` → 调用 playwright-healer 的 `auto_config()`（环境变量 `GROQ_API_KEY` 等）
3. 兜底 → 无 AI 的 `HealerConfig(providers=[])`（仅启发式 + DOM 模糊匹配）

---

### 3. 脚本执行层 — `scripts/`

系统的"手脚"，负责高效执行具体操作。

| 模块 | 文件 | 角色 |
|------|------|------|
| **BaseScript** | [scripts/base_script.py](../scripts/base_script.py) | 脚本基类：统一生命周期 `setup → execute → teardown`，内置日志/截图/20+ 原子操作快捷方法 |
| **ScriptEngine** | [scripts/script_engine.py](../scripts/script_engine.py) | 脚本引擎：自动发现、注册、按名执行，批量执行与错误收集 |
| **example_game** | [scripts/example_game.py](../scripts/example_game.py) | 示例脚本：以游戏场景演示登录 → 任务 → 操作 → 领奖的典型流程 |
| **orchestration/** | — | **编排系统**：树/图驱动的 AI 生成执行步骤 |
| **├── nodes.py** | [scripts/orchestration/nodes.py](../scripts/orchestration/nodes.py) | 22 种原子节点：Click, Fill, Select, Hover, PressKey, GetText, Loop, Condition 等 |
| **├── graph.py** | [scripts/orchestration/graph.py](../scripts/orchestration/graph.py) | DAG 图结构：节点管理、拓扑排序、序列化 |
| **├── executor.py** | [scripts/orchestration/executor.py](../scripts/orchestration/executor.py) | 图执行器：按 DAG 顺序执行节点，支持重试和断点恢复 |
| **└── ai_planner.py** | [scripts/orchestration/ai_planner.py](../scripts/orchestration/ai_planner.py) | AI 规划器：LLM 生成计划 → PlanCache 缓存 → 逐步固化 |
| **HealKnowledgeBase** | [scripts/heal_knowledge_base.py](../scripts/heal_knowledge_base.py) | 修复知识库：持久化修复记录，供预热 healer 缓存使用 |
| **ModeController** | [scripts/mode_controller.py](../scripts/mode_controller.py) | 模式控制器：SCRIPT/AI/MANUAL 三级状态机，连续失败自动升维 |

`playwright-healer` 包裹了 Playwright 的原生 `page` 对象，当调用 `hp.click("#button")` 时自动处理元素定位失败（详见 [BrowserService._setup_healer](../services/browser_service.py#L90-L138)）。

### 编排系统流程

```
任务描述（如"登录系统并完成日报填写"）
    │
    ├── PlanCache 命中 → 直接使用缓存的编排图
    │                      （详见 [AIPlanner.plan()](../scripts/orchestration/ai_planner.py#L319-L344)）
    │
    └── 未命中 → AIPlanner
         │
         ├── LLM 生成步骤 JSON（节点 + 边）
         │    （详见 [AIPlanner._generate_plan()](../scripts/orchestration/ai_planner.py#L406-L426)）
         ├── 解析为 OrchGraph（DAG）
         │    （详见 [AIPlanner._parse_llm_response()](../scripts/orchestration/ai_planner.py#L428-L492)）
         ├── GraphExecutor 执行
         │    （详见 [GraphExecutor.execute()](../scripts/orchestration/executor.py#L128-L209)）
         ├── 成功 → PlanCache 缓存 + 置信度 +1
         └── 失败 → 重规划（记录失败原因）
                  （详见 [AIPlanner.replan()](../scripts/orchestration/ai_planner.py#L349-L402)）
         
置信度 ≥ 0.7 → 跳过 LLM，自动使用缓存
置信度 = 1.0 → 标记为"已固化"
```

### 模式控制器状态转换

详见 [ModeController 源码](../scripts/mode_controller.py)

```
SCRIPT ──(连续失败 N 次)──→ AI ──(连续失败 N 次)──→ MANUAL
AI ──(连续成功 M 次)──→ SCRIPT
MANUAL ──(人工确认)──→ SCRIPT
```

### 修复知识库集成

详见 [HealKnowledgeBase 源码](../scripts/heal_knowledge_base.py)

- 每条修复记录独立 JSON 文件，存储在 `knowledge_base/heals/` 目录
- 按 (URL, 原始选择器) 作为唯一键
- [GraphExecutor](../scripts/orchestration/executor.py#L140-L165) 执行成功/失败时自动记录到知识库
- [AIPlanner.replan()](../scripts/orchestration/ai_planner.py#L376-L378) 重规划时查询知识库已知修复作为上下文

---

### 4. 测试层 — `test/`

所有测试使用 mock，不依赖真实浏览器或网络。详见 [conftest.py](../test/conftest.py)。

| 理念 | 做法 | 参考 |
|------|------|------|
| **纯函数提取** | 核心计算逻辑提取为纯函数，直接测试无 mock | [utils/helpers.py](../utils/helpers.py) — `build_screenshot_filename`, `parse_screenshot_filename` 等 |
| **依赖注入** | BaseScript 构造函数接受 `_browser_svc` 参数，测试注入 mock | [BaseScript 构造](../scripts/base_script.py#L65-L72) |
| **单例重置** | autouse fixture 自动重置 ConfigCenter/LogCenter/ServiceLocator | [conftest.reset_singletons](../test/conftest.py#L21-L50) |
| **Mock 浏览器** | 提供 mock_browser_service fixture | [conftest.mock_browser_service](../test/conftest.py#L54-L82) |

---

## 自愈定位器 — 核心机制

`playwright-healer` 的多级修复管道是系统的关键特性。配置策略详见 [BrowserService._setup_healer](../services/browser_service.py#L90-L138) 三路径降级。

| 级别 | 方式 | 成本 | 成功率 | 启用方式 |
|------|------|------|--------|----------|
| 1. 原始定位器 | 直接执行 | 免费 | ~60% | 始终启用 |
| 2. 缓存 | 使用已验证的历史定位器 | 免费 | +10% | 始终启用 |
| 3. 启发式修复 | ID 后缀变化、CSS 类名相似度 | 免费 | ~70% 累计 | 始终启用 |
| 4. DOM 模糊匹配 | DOM 结构算法分析 | 免费 | ~85% 累计 | 始终启用 |
| 5. AI DOM 分析 | 将 DOM 结构发给 LLM 生成新定位器 | API 调用 | ~95% 累计 | [`healer.enable_ai_repair=true`](../config/config.yaml#L51-L56) + 配置 `llm.*` |
| 6. AI 视觉分析 | 截图发给多模态 LLM 视觉定位 | 高成本 | 最高 | 设置 `PH_STRATEGY=FULL` 或相应的环境变量 |

AI 修复的统一配置入口详见 [config.yaml](../config/config.yaml#L61-L66)。

---

## 数据流

```mermaid
flowchart LR
    subgraph 入口层[入口层]
        CLI[CLI 参数] --> main[main.py]
        YAML[config.yaml] --> ConfigCenter
        Env[环境变量 DA_*] --> ConfigCenter
    end

    subgraph 核心层[核心层]
        ConfigCenter[ConfigCenter<br/>三级配置合并] --> LogCenter[LogCenter<br/>日志输出]
        ConfigCenter --> svc[ServiceLocator<br/>IoC 容器]
        svc --> BrowserSvc[BrowserService<br/>Playwright 生命周期]
    end

    subgraph 执行层[执行层]
        main --> Engine[ScriptEngine<br/>脚本发现/注册]
        Engine --> Script[BaseScript<br/>setup→execute→teardown]
        Script --> HP[HealingPage<br/>自愈包装]
        BrowserSvc --> HP
    end

    subgraph 自愈引擎[自愈引擎]
        HP --> HealKB[HealKnowledgeBase<br/>修复记录持久化]
        HP --> AIPlan[AIPlanner<br/>LLM 生成编排图]
        AIPlan --> Graph[OrchGraph DAG<br/>节点+边]
        Graph --> Executor[GraphExecutor<br/>按拓扑序执行]
        Executor --> HP
    end

    subgraph 监控层[监控层]
        Script --> ModeCtrl[ModeController<br/>SCRIPT/AI/MANUAL]
        ModeCtrl -.->|连续失败升维| AIPlan
    end

    style 入口层 fill:#e3f2fd,stroke:#1565c0
    style 核心层 fill:#f3e5f5,stroke:#7b1fa2
    style 执行层 fill:#e8f5e9,stroke:#2e7d32
    style 自愈引擎 fill:#fff3e0,stroke:#e65100
    style 监控层 fill:#fce4ec,stroke:#c62828
```

---

## 项目依赖图

```
main.py                                         ← 应用入口
  ├── core/
  │   ├── config_center.py    ← PyYAML          ← 配置中心
  │   ├── log_center.py       ← (stdlib logging) ← 日志中心
  │   └── service_locator.py  ← (stdlib)         ← IoC 容器
  ├── config/settings.py      → ConfigCenter     ← 桥接层
  ├── services/
  │   └── browser_service.py  → ConfigCenter, LogCenter, playwright, playwright_healer
  ├── scripts/
  │   ├── base_script.py      → LogCenter, ServiceLocator → BrowserService
  │   ├── script_engine.py    → LogCenter, BaseScript
  │   ├── example_game.py     → BaseScript
  │   ├── heal_knowledge_base.py → JSON 文件持久化
  │   ├── mode_controller.py  → LogCenter
  │   └── orchestration/
  │       ├── nodes.py        → 节点数据模型
  │       ├── graph.py        → DAG 图结构
  │       ├── executor.py     → HealingPage
  │       └── ai_planner.py   → LLMClient, PlanCache
  └── utils/
      └── helpers.py          → 纯函数工具集

test/                         ← pytest + pytest-asyncio + pytest-mock
  ├── conftest.py             → 单例重置 + mock 浏览器
  └── test_*.py               → 各模块纯函数 + mock 集成测试
```

---

## 技术栈

| 层 | 技术 | 说明 |
|----|------|------|
| 运行时 | Python 3.11+ | 主语言，全异步 |
| 浏览器自动化 | Playwright for Python | 支持 Chromium/Edge/Firefox |
| 自愈引擎 | playwright-healer | 多级修复管道（启发式 → DOM 模糊 → AI） |
| 配置 | PyYAML + 环境变量 | 三级合并，双下划线嵌套路径 |
| 测试 | pytest + pytest-asyncio + pytest-mock | 纯函数 + mock，无需真实浏览器 |
| AI 修复 (Level 5-6) | Groq / OpenAI / DeepSeek | 统一配置源，通过 `llm.*` 或 `PH_*` 环境变量 |

> 关于 AI 决策层的扩展：未来可集成 `browser-use` 或 `pywebtask` 实现自然语言→脚本的转换。

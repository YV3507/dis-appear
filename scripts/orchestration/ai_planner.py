"""
AI 规划器 — LLM 生成执行步骤，缓存并逐步固化

核心流程:
  1. 接收任务描述（如"登录系统并完成日报填写"）
  2. 检查 PlanCache → 命中高置信度计划则直接使用
  3. 未命中 → 调用 LLM 生成编排图
  4. 执行器执行 → 成功则缓存+提高置信度，失败则重规划

"逐渐固定"机制:
  - 每个计划有 confidence (0.0 ~ 1.0)
  - 每次成功增加置信度，每次失败降低
  - 置信度 > FIX_THRESHOLD 时自动使用（跳过 LLM）
  - 置信度 = 1.0 时标记为"已固化"
"""

from __future__ import annotations

import json
import time
import hashlib
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from core.config_center import ConfigCenter
from core.log_center import LogCenter
from core.service_locator import Shutdownable

from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.nodes import (
    ClickNode, FillNode, SelectNode, CheckNode, UncheckNode,
    UploadFileNode, FocusNode, HoverNode, PressKeyNode,
    ScrollIntoViewNode, WaitNode, NavigateNode,
    ScreenshotNode, SleepNode, WaitForLoadNode,
    GetTextNode, GetAttributeNode, EvaluateNode,
    SwitchFrameNode, SwitchToDefaultFrameNode,
    LoopNode, ConditionNode,
)

if TYPE_CHECKING:
    from scripts.heal_knowledge_base import HealKnowledgeBase

# ======================================================================
# 常量
# ======================================================================

# 置信度阈值：超过此值时跳过 LLM 直接使用缓存
FIX_THRESHOLD = 0.7
# 置信度 = 1.0 时标记为已固化
FIXED_CONFIDENCE = 1.0

# 默认 LLM 模型
DEFAULT_MODEL = "deepseek-r1-distill-llama-70b"

# 生成计划的系统提示
PLANNER_SYSTEM_PROMPT = """你是一个网页自动化编排专家。根据用户的任务描述，生成一个可执行的步骤图。

可用节点类型（输出 JSON 数组）:
1. navigate       — 导航到 URL                    参数: url
2. click          — 点击元素                       参数: selector, label, description
3. fill           — 填写输入框                     参数: selector, value, label, description
4. select         — 选择下拉框选项                 参数: selector, value
5. check          — 勾选复选框                     参数: selector
6. uncheck        — 取消勾选复选框                 参数: selector
7. upload_file    — 上传文件                       参数: selector, file_path
8. focus          — 聚焦到元素                     参数: selector
9. hover          — 悬停在元素上                   参数: selector
10. press_key     — 在元素上按键（Enter/Tab等）     参数: selector, key
11. scroll_into_view — 滚动到元素可见              参数: selector
12. wait          — 等待元素出现                    参数: selector, timeout(ms)
13. wait_for_load — 等待页面加载                    参数: state (默认 networkidle)
14. screenshot    — 截图                           参数: name
15. sleep         — 等待秒数                       参数: seconds
16. get_text      — 获取元素文本                   参数: selector
17. get_attribute — 获取元素属性                   参数: selector, attribute
18. evaluate      — 执行 JS                       参数: expression
19. switch_frame  — 切换到 iframe                 参数: selector
20. switch_to_default_frame — 切回主页面           参数: 无
21. loop          — 循环（控制节点）                参数: max_times, children(节点ID列表), break_selector
22. condition     — 条件分支（控制节点）            参数: selector, then_branch(节点ID列表), else_branch(节点ID列表)

输出格式（JSON）:
{
  "steps": [
    { "id": "s1", "type": "navigate", "url": "https://...", "label": "打开页面" },
    { "id": "s2", "type": "click", "selector": "#login-btn", "label": "点击登录" }
  ],
  "edges": [
    { "from": "s1", "to": "s2" }
  ],
  "task_summary": "简短描述计划"
}

规则:
1. id 格式: s1, s2, s3...
2. selector 必须是有效的 CSS 选择器
3. 步骤按执行顺序排列，edges 定义依赖关系
4. 重要操作添加 label 和 description 便于调试
5. 对于登录等敏感操作，使用 fill 节点
6. 循环操作用 loop 节点，内部子节点用 children 字段
7. 数据提取用 get_text / get_attribute / evaluate，结果存在执行记录中
"""


# ======================================================================
# 计划缓存
# ======================================================================

@dataclass
class CachedPlan:
    """缓存的执行计划"""
    task_hash: str
    task_description: str
    graph_json: str
    confidence: float = 0.0
    execution_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    created_at: float = 0.0
    last_used_at: float = 0.0
    is_fixed: bool = False  # 已固化，不再需要 LLM 生成

    @property
    def is_usable(self) -> bool:
        """是否可直接使用（置信度达标或已固化）"""
        return self.is_fixed or self.confidence >= FIX_THRESHOLD

    def record_success(self):
        """记录一次成功执行"""
        self.execution_count += 1
        self.success_count += 1
        self.last_used_at = time.time()
        self.confidence = self.success_count / max(self.execution_count, 1)
        if self.confidence >= 1.0:
            self.is_fixed = True

    def record_failure(self):
        """记录一次失败执行"""
        self.execution_count += 1
        self.failure_count += 1
        self.last_used_at = time.time()
        self.confidence = self.success_count / max(self.execution_count, 1)
        if self.is_fixed and self.confidence < 1.0:
            self.is_fixed = False  # 降级

    def to_dict(self) -> dict:
        return {
            "task_hash": self.task_hash,
            "task_description": self.task_description,
            "graph_json": self.graph_json,
            "confidence": self.confidence,
            "execution_count": self.execution_count,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "is_fixed": self.is_fixed,
        }

    @classmethod
    def from_dict(cls, data: dict) -> CachedPlan:
        return cls(**data)

    @classmethod
    def from_graph(cls, task_description: str, graph: OrchGraph) -> CachedPlan:
        """从编排图创建新的缓存计划"""
        task_hash = cls._hash_task(task_description)
        return cls(
            task_hash=task_hash,
            task_description=task_description,
            graph_json=graph.to_json(),
            confidence=0.0,
            created_at=time.time(),
            last_used_at=time.time(),
        )

    @staticmethod
    def _hash_task(task: str) -> str:
        return hashlib.sha256(task.encode()).hexdigest()[:16]


class PlanCache:
    """
    计划缓存 — 管理 knowledge_base/plans/ 下的计划文件
    """

    def __init__(self, cache_dir: Optional[Path] = None):
        if cache_dir is None:
            from config.settings import DIRS
            cache_dir = DIRS.get("knowledge_base", Path("knowledge_base")) / "plans"
        self._cache_dir = Path(cache_dir)
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._logger = LogCenter().get_logger("orchestration.cache")
        # 内存缓存: task_hash → CachedPlan
        self._memory_cache: Dict[str, CachedPlan] = {}
        self._load_all()

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def get(self, task_description: str) -> Optional[CachedPlan]:
        """根据任务描述查找缓存计划"""
        h = CachedPlan._hash_task(task_description)
        plan = self._memory_cache.get(h)
        if plan and plan.is_usable:
            self._logger.info(f"缓存命中: {task_description[:40]}... (置信度: {plan.confidence:.2f})")
            return plan
        return None

    def save(self, plan: CachedPlan):
        """保存/更新缓存计划"""
        self._memory_cache[plan.task_hash] = plan
        self._persist(plan)
        status = "已固化" if plan.is_fixed else f"置信度: {plan.confidence:.2f}"
        self._logger.info(f"计划已缓存: {plan.task_description[:40]}... [{status}]")

    def record_success(self, task_description: str) -> Optional[CachedPlan]:
        """记录一次成功执行"""
        h = CachedPlan._hash_task(task_description)
        plan = self._memory_cache.get(h)
        if plan:
            plan.record_success()
            self._persist(plan)
        return plan

    def record_failure(self, task_description: str) -> Optional[CachedPlan]:
        """记录一次失败执行"""
        h = CachedPlan._hash_task(task_description)
        plan = self._memory_cache.get(h)
        if plan:
            plan.record_failure()
            self._persist(plan)
        return plan

    def get_fixed_plans(self) -> List[CachedPlan]:
        """获取所有已固化的计划"""
        return [p for p in self._memory_cache.values() if p.is_fixed]

    def list_all(self) -> List[dict]:
        """列出所有缓存计划摘要"""
        return [
            {
                "task": p.task_description[:60],
                "confidence": p.confidence,
                "fixed": p.is_fixed,
                "executions": p.execution_count,
                "success": p.success_count,
            }
            for p in sorted(
                self._memory_cache.values(),
                key=lambda x: x.last_used_at,
                reverse=True,
            )
        ]

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _load_all(self):
        """从磁盘加载所有缓存"""
        if not self._cache_dir.exists():
            return
        for f in self._cache_dir.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                plan = CachedPlan.from_dict(data)
                self._memory_cache[plan.task_hash] = plan
            except Exception as e:
                self._logger.warning(f"加载缓存失败 {f.name}: {e}")

    def _persist(self, plan: CachedPlan):
        """写入磁盘"""
        filepath = self._cache_dir / f"{plan.task_hash}.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(plan.to_dict(), f, ensure_ascii=False, indent=2)


# ======================================================================
# LLM 客户端
# ======================================================================

class LLMClient(Shutdownable):
    """
    简易 LLM API 客户端

    支持 OpenAI 兼容接口（Groq, DeepSeek, OpenAI 等）。
    优先从 ConfigCenter 读取配置。

    内部复用 httpx.AsyncClient 连接池以提升频繁调用时的性能。
    实现 Shutdownable 接口，可通过 ServiceLocator 统一关闭。
    """

    def __init__(self):
        cfg = ConfigCenter()
        self._provider = cfg.get("llm.provider", "groq")
        self._api_key = cfg.get("llm.api_key", "")
        self._model = cfg.get("llm.model", DEFAULT_MODEL)
        self._temperature = cfg.get_float("llm.temperature", 0.1)
        self._timeout = cfg.get_int("llm.timeout_seconds", 30)
        self._logger = LogCenter().get_logger("orchestration.llm")
        self._client: Optional["httpx.AsyncClient"] = None

        # 构建 base_url
        provider_urls = {
            "groq": "https://api.groq.com/openai/v1",
            "openai": "https://api.openai.com/v1",
            "deepseek": "https://api.deepseek.com",
        }
        self._base_url = cfg.get("llm.base_url", provider_urls.get(self._provider, ""))

    @property
    def is_available(self) -> bool:
        """LLM 是否可用"""
        return bool(self._api_key) and bool(self._base_url)

    async def _get_client(self) -> "httpx.AsyncClient":
        """获取或创建 HTTP 客户端（复用连接池，避免每次调用新建连接）"""
        if self._client is None:
            import httpx
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def chat(self, messages: List[dict], response_format: Optional[dict] = None) -> Optional[str]:
        """
        调用 LLM 聊天接口

        Args:
            messages: 消息列表 [{"role": "system", "content": ...}, {"role": "user", "content": ...}]
            response_format: 响应格式约束（如 {"type": "json_object"}）

        Returns:
            LLM 响应文本，失败时返回 None
        """
        if not self.is_available:
            self._logger.warning("LLM 未配置 (api_key 或 base_url 缺失)")
            return None

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        body = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": 4096,
        }
        if response_format:
            body["response_format"] = response_format

        import httpx

        try:
            client = await self._get_client()
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return content
        except httpx.TimeoutException:
            self._logger.error(f"LLM 调用超时 ({self._timeout}s)")
            return None
        except Exception as e:
            self._logger.error(f"LLM 调用失败: {e}")
            return None

    async def close(self):
        """关闭 HTTP 客户端，释放连接池"""
        if self._client:
            import httpx
            await self._client.aclose()
            self._client = None
            self._logger.debug("HTTP 客户端已关闭")

    async def shutdown(self):
        """Shutdownable 接口实现，委托给 close()"""
        await self.close()


# ======================================================================
# AI 规划器
# ======================================================================

class AIPlanner:
    """
    AI 规划器 — 任务描述 → 编排图

    使用流程:
      planner = AIPlanner()
      graph = await planner.plan("登录系统并完成日报填写")
      # 如果使用缓存，不需要 LLM 调用

    依赖注入:
      - llm_client: 可传入 mock 或自定义的 LLMClient，不传则内部创建
      - cache: 可传入自定义 PlanCache，不传则内部创建
    """

    def __init__(self, cache: Optional[PlanCache] = None, llm_client: Optional[LLMClient] = None,
                 heal_kb: Optional[HealKnowledgeBase] = None):
        self._cache = cache or PlanCache()
        self._llm = llm_client or LLMClient()
        self._heal_kb = heal_kb
        self._logger = LogCenter().get_logger("orchestration.planner")

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------

    async def plan(
        self,
        task_description: str,
        force_refresh: bool = False,
        page_context: Optional[str] = None,
    ) -> OrchGraph:
        """
        根据任务描述生成编排图

        Args:
            task_description: 任务描述（如 "打开游戏并登录"）
            force_refresh: 强制重新生成（忽略缓存）
            page_context: 当前页面上下文（URL、DOM 结构等），用于 LLM 生成

        Returns:
            编排图（可能为空图，如果 LLM 不可用）
        """
        # 1. 检查缓存
        if not force_refresh:
            cached = self._cache.get(task_description)
            if cached is not None:
                self._logger.info(f"使用缓存计划 (置信度: {cached.confidence:.2f})")
                return OrchGraph.from_json(cached.graph_json)

        # 2. 调用 LLM 生成计划
        self._logger.info(f"AI 规划: {task_description[:60]}...")
        graph = await self._generate_plan(task_description, page_context)

        if graph and graph.node_count > 0:
            # 3. 缓存新计划
            cached_plan = CachedPlan.from_graph(task_description, graph)
            self._cache.save(cached_plan)
            self._logger.info(f"新计划已生成 ({graph.node_count} 节点)")
        else:
            self._logger.warning("AI 规划失败，返回空图")
            graph = OrchGraph(metadata={"task": task_description})

        return graph

    async def replan(
        self,
        task_description: str,
        failed_graph: OrchGraph,
        failure_node_id: str,
        failure_reason: str,
        page_context: Optional[str] = None,
        page_url: str = "",
    ) -> OrchGraph:
        """
        失败后重新规划

        记录失败，然后重新生成计划。
        如果配置了 HealKnowledgeBase，会查询已知修复方案并作为上下文传入。
        """
        self._cache.record_failure(task_description)
        self._logger.info(f"重新规划 (失败节点: {failure_node_id})")

        # 结合失败上下文重新生成
        context = f"之前失败于步骤 {failure_node_id}: {failure_reason}\n"
        if page_context:
            context += f"当前页面: {page_context}\n"

        # 查询修复知识库，获取已知修复方案
        if self._heal_kb and page_url:
            known = self._heal_kb.lookup_all(url=page_url)
            if known:
                context += "\n已知的修复方案（可优先尝试）:\n"
                for r in known[:5]:  # 最多传 5 条
                    context += f"  - {r.original_selector} → {r.healed_selector} (via {r.stage}, 已使用 {r.count} 次)\n"

        context += "请参考失败原因和已知修复方案重新生成计划。"

        return await self.plan(
            task_description=f"{task_description} (修复: {failure_node_id})",
            force_refresh=True,
            page_context=context,
        )

    def record_success(self, task_description: str):
        """记录成功执行"""
        self._cache.record_success(task_description)

    # ------------------------------------------------------------------
    # LLM 计划生成
    # ------------------------------------------------------------------

    async def _generate_plan(
        self,
        task_description: str,
        page_context: Optional[str] = None,
    ) -> OrchGraph:
        """调用 LLM 生成计划"""
        user_content = f"任务: {task_description}\n"
        if page_context:
            user_content += f"\n页面上下文:\n{page_context}\n"
        user_content += "\n请按指定 JSON 格式输出执行计划。"

        messages = [
            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

        response = await self._llm.chat(messages, response_format={"type": "json_object"})
        if response is None:
            return OrchGraph(metadata={"task": task_description})

        return self._parse_llm_response(response, task_description)

    def _parse_llm_response(self, response: str, task_description: str) -> OrchGraph:
        """解析 LLM 响应为编排图"""
        try:
            # 清理可能的 markdown 标记
            text = response.strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[-1]
                if text.endswith("```"):
                    text = text[:-3]
                text = text.strip()

            data = json.loads(text)

            graph = OrchGraph(metadata={
                "task": task_description,
                "task_summary": data.get("task_summary", ""),
                "generated_by": "ai_planner",
            })

            # 添加节点
            id_map = {}  # LLM 生成的 id → 真实 node_id
            for step in data.get("steps", []):
                node = self._step_to_node(step)
                if node:
                    real_id = graph.add_node(node)
                    id_map[step["id"]] = real_id

            # 添加边
            for edge in data.get("edges", []):
                from_id = id_map.get(edge["from"])
                to_id = id_map.get(edge["to"])
                if from_id and to_id:
                    graph.add_edge(from_id, to_id)

            # 处理控制节点的 children/branch 引用
            for step in data.get("steps", []):
                node = graph.get_node(id_map.get(step["id"], ""))
                if node and node.node_type == "loop":
                    loop = node  # type: LoopNode
                    loop.children = [
                        id_map[cid] for cid in step.get("children", [])
                        if id_map.get(cid)
                    ]
                elif node and node.node_type == "condition":
                    cond = node  # type: ConditionNode
                    cond.then_branch = [
                        id_map[cid] for cid in step.get("then_branch", [])
                        if id_map.get(cid)
                    ]
                    cond.else_branch = [
                        id_map[cid] for cid in step.get("else_branch", [])
                        if id_map.get(cid)
                    ]

            return graph

        except (json.JSONDecodeError, KeyError) as e:
            self._logger.error(f"解析 LLM 响应失败: {e}")
            self._logger.debug(f"原始响应: {response[:500]}")
            return OrchGraph(metadata={"task": task_description})

    def _step_to_node(self, step: dict) -> Optional[object]:
        """将 LLM 输出的 step 转换为具体的 OrchNode 实例"""
        type_name = step.get("type", "")
        label = step.get("label", "")
        description = step.get("description", "")

        type_map = {
            "navigate": (NavigateNode, {"url": step.get("url", "")}),
            "click": (ClickNode, {"selector": step.get("selector", "")}),
            "fill": (FillNode, {
                "selector": step.get("selector", ""),
                "value": step.get("value", ""),
            }),
            "select": (SelectNode, {
                "selector": step.get("selector", ""),
                "value": step.get("value", ""),
            }),
            "check": (CheckNode, {"selector": step.get("selector", "")}),
            "uncheck": (UncheckNode, {"selector": step.get("selector", "")}),
            "upload_file": (UploadFileNode, {
                "selector": step.get("selector", ""),
                "file_path": step.get("file_path", ""),
            }),
            "focus": (FocusNode, {"selector": step.get("selector", "")}),
            "hover": (HoverNode, {"selector": step.get("selector", "")}),
            "press_key": (PressKeyNode, {
                "selector": step.get("selector", ""),
                "key": step.get("key", ""),
            }),
            "scroll_into_view": (ScrollIntoViewNode, {
                "selector": step.get("selector", ""),
            }),
            "wait": (WaitNode, {
                "selector": step.get("selector", ""),
                "timeout": step.get("timeout", 30000),
            }),
            "wait_for_load": (WaitForLoadNode, {
                "state": step.get("state", "networkidle"),
            }),
            "screenshot": (ScreenshotNode, {"name": step.get("name", "")}),
            "sleep": (SleepNode, {"seconds": step.get("seconds", 1.0)}),
            "get_text": (GetTextNode, {"selector": step.get("selector", "")}),
            "get_attribute": (GetAttributeNode, {
                "selector": step.get("selector", ""),
                "attribute": step.get("attribute", ""),
            }),
            "evaluate": (EvaluateNode, {
                "expression": step.get("expression", ""),
            }),
            "switch_frame": (SwitchFrameNode, {
                "selector": step.get("selector", ""),
            }),
            "switch_to_default_frame": (SwitchToDefaultFrameNode, {}),
            "loop": (LoopNode, {
                "max_times": step.get("max_times", 10),
                "break_selector": step.get("break_selector", ""),
            }),
            "condition": (ConditionNode, {
                "selector": step.get("selector", ""),
            }),
        }

        cls_info = type_map.get(type_name)
        if cls_info is None:
            self._logger.warning(f"未知步骤类型: {type_name}")
            return None

        cls, kwargs = cls_info
        return cls(label=label, description=description, **kwargs)

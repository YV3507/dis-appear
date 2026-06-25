"""
图执行器 — 执行编排图，与 HealingPage 交互

执行流程:
  1. 获取执行顺序（拓扑排序）
  2. 遍历节点，调用对应的操作方法
  3. 记录每个节点的执行状态和时间
  4. 支持从失败节点恢复/重试
  5. 支持部分执行（从指定节点开始）
  6. 可选的修复知识库集成（记录修复事件、预热 healer 缓存）

节点状态枚举:
  - pending: 未执行
  - running: 执行中
  - success: 执行成功
  - failed: 执行失败
  - skipped: 已跳过（条件不满足等）
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from core.log_center import LogCenter

from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.nodes import (
    OrchNode,
    ClickNode,
    FillNode,
    WaitNode,
    NavigateNode,
    ScreenshotNode,
    SleepNode,
    WaitForLoadNode,
    LoopNode,
    ConditionNode,
    ScriptRefNode,
)

if TYPE_CHECKING:
    from scripts.heal_knowledge_base import HealKnowledgeBase


class NodeStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class NodeExecutionRecord:
    """单节点执行记录"""
    node_id: str
    status: NodeStatus = NodeStatus.PENDING
    start_time: float = 0.0
    end_time: float = 0.0
    error: Optional[str] = None
    retry_count: int = 0
    metadata: dict = field(default_factory=dict)

    @property
    def duration(self) -> float:
        if self.end_time and self.start_time:
            return self.end_time - self.start_time
        return 0.0


@dataclass
class ExecutionResult:
    """一次完整的图执行结果"""
    success: bool
    graph: OrchGraph
    records: Dict[str, NodeExecutionRecord] = field(default_factory=dict)
    total_duration: float = 0.0
    failed_node_id: Optional[str] = None
    failed_reason: Optional[str] = None

    def get_record(self, node_id: str) -> Optional[NodeExecutionRecord]:
        return self.records.get(node_id)

    def summary(self) -> dict:
        """执行摘要"""
        total = len(self.records)
        succeeded = sum(1 for r in self.records.values() if r.status == NodeStatus.SUCCESS)
        failed = sum(1 for r in self.records.values() if r.status == NodeStatus.FAILED)
        skipped = sum(1 for r in self.records.values() if r.status == NodeStatus.SKIPPED)
        return {
            "success": self.success,
            "total_nodes": total,
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
            "total_duration_s": round(self.total_duration, 2),
            "failed_node": self.failed_node_id,
            "failed_reason": self.failed_reason,
        }


class GraphExecutor:
    """
    图执行器

    Args:
        graph: 待执行的编排图
        hp: HealingPage 实例（或 mock 对象）
        page: 原生 Playwright Page 实例
        max_retries: 单节点最大重试次数
        screenshot_on_error: 失败时自动截图
        heal_kb: 可选的修复知识库实例（用于记录修复事件）
        current_url: 当前页面 URL（用于知识库键）
    """

    def __init__(
        self,
        graph: OrchGraph,
        hp: Any,
        page: Any = None,
        max_retries: int = 2,
        screenshot_on_error: bool = True,
        heal_kb: Optional[HealKnowledgeBase] = None,
        current_url: str = "",
    ):
        self.graph = graph
        self.hp = hp
        self.page = page
        self.max_retries = max_retries
        self.screenshot_on_error = screenshot_on_error
        self.heal_kb = heal_kb
        self.current_url = current_url
        self.logger = LogCenter().get_logger("orchestration.executor")

    # ------------------------------------------------------------------
    # 主执行入口
    # ------------------------------------------------------------------

    async def execute(self, start_ids: Optional[List[str]] = None) -> ExecutionResult:
        """
        执行整个图

        Args:
            start_ids: 起始节点 ID 列表（None 表示从头开始）

        Returns:
            ExecutionResult 包含每个节点的执行记录
        """
        self.logger.info(f"开始执行编排图 (共 {self.graph.node_count} 节点)")

        # 确定执行顺序
        if start_ids:
            exec_graph = self.graph.subgraph_from(start_ids)
        else:
            exec_graph = self.graph

        try:
            order = exec_graph.get_execution_order()
        except ValueError as e:
            self.logger.error(f"拓扑排序失败: {e}")
            return ExecutionResult(
                success=False,
                graph=self.graph,
                failed_reason=str(e),
            )

        records: Dict[str, NodeExecutionRecord] = {}
        start_time = time.time()
        overall_success = True
        failed_id = None
        failed_reason = None

        # 执行每个节点
        for i, node_id in enumerate(order):
            node = exec_graph.get_node(node_id)
            if node is None:
                continue

            record = NodeExecutionRecord(node_id=node_id)
            records[node_id] = record

            # 检查父节点是否全部成功
            parents = exec_graph.get_parents(node_id)
            parent_failed = any(
                records.get(pid, NodeExecutionRecord(pid)).status == NodeStatus.FAILED
                for pid in parents
            )
            if parent_failed:
                record.status = NodeStatus.SKIPPED
                record.metadata["skip_reason"] = "父节点失败，跳过"
                continue

            # 执行节点，支持重试
            record.status = NodeStatus.RUNNING
            record.start_time = time.time()
            node_success = False

            for attempt in range(self.max_retries + 1):
                if attempt > 0:
                    self.logger.warning(f"[{node_id}] 第 {attempt} 次重试...")
                    await asyncio.sleep(1 * attempt)  # 递增等待

                try:
                    await self._execute_node(node, exec_graph, records)
                    node_success = True
                    break
                except Exception as e:
                    record.retry_count = attempt + 1
                    record.error = str(e)
                    self.logger.warning(f"[{node_id}] 执行失败 (尝试 {attempt + 1}): {e}")

            record.end_time = time.time()

            if node_success:
                record.status = NodeStatus.SUCCESS
                self.logger.info(f"[{node_id}] ✓ {node.node_type} ({record.duration:.2f}s)")

                # 记录到修复知识库
                if self.heal_kb and hasattr(node, "selector"):
                    self.heal_kb.record(
                        original_selector=node.selector,
                        url=self.current_url,
                        stage="executor",
                        node_type=node.node_type,
                        label=getattr(node, "label", "") or node_id,
                        success=True,
                    )
            else:
                record.status = NodeStatus.FAILED
                overall_success = False
                failed_id = node_id
                failed_reason = record.error

                if self.screenshot_on_error:
                    await self._auto_screenshot(node_id)

                # 记录失败到修复知识库
                if self.heal_kb and hasattr(node, "selector"):
                    self.heal_kb.record(
                        original_selector=node.selector,
                        url=self.current_url,
                        stage="executor",
                        node_type=node.node_type,
                        label=getattr(node, "label", "") or node_id,
                        success=False,
                    )

                self.logger.error(f"[{node_id}] ✗ {node.node_type}: {record.error}")
                break  # 失败时停止执行

        total_duration = time.time() - start_time

        result = ExecutionResult(
            success=overall_success,
            graph=self.graph,
            records=records,
            total_duration=total_duration,
            failed_node_id=failed_id,
            failed_reason=failed_reason,
        )

        self.logger.info(f"执行完成: {'成功' if overall_success else '失败'} "
                         f"({total_duration:.2f}s)")
        return result

    # ------------------------------------------------------------------
    # 节点分发执行
    # ------------------------------------------------------------------

    async def _execute_node(
        self,
        node: OrchNode,
        graph: OrchGraph,
        records: Dict[str, NodeExecutionRecord],
    ):
        """根据节点类型分发执行"""
        dispatch = {
            "navigate": self._exec_navigate,
            "click": self._exec_click,
            "fill": self._exec_fill,
            "wait": self._exec_wait,
            "wait_for_load": self._exec_wait_for_load,
            "screenshot": self._exec_screenshot,
            "sleep": self._exec_sleep,
            "loop": self._exec_loop,
            "condition": self._exec_condition,
            "script_ref": self._exec_script_ref,
        }
        handler = dispatch.get(node.node_type)
        if handler is None:
            raise ValueError(f"不支持执行节点类型: {node.node_type}")
        await handler(node, graph, records)

    # ------------------------------------------------------------------
    # 各类型节点执行逻辑
    # ------------------------------------------------------------------

    async def _exec_navigate(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: NavigateNode
        await self.hp.goto(n.url)

    async def _exec_click(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: ClickNode
        await self.hp.click(n.selector, n.label or n.description or n.selector)

    async def _exec_fill(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: FillNode
        await self.hp.fill(n.selector, n.label or n.description or n.selector, n.value)

    async def _exec_wait(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: WaitNode
        await self.hp.wait_for_selector(n.selector, timeout=n.timeout)

    async def _exec_wait_for_load(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: WaitForLoadNode
        if self.page:
            await self.page.wait_for_load_state(n.state)

    async def _exec_screenshot(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: ScreenshotNode
        if self.page:
            from utils.helpers import save_screenshot
            name = n.name or n.label or f"node_{n.node_id}"
            await save_screenshot(self.page, name)

    async def _exec_sleep(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: SleepNode
        await asyncio.sleep(n.seconds)

    async def _exec_loop(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: LoopNode
        for i in range(n.max_times):
            self.logger.info(f"[{n.node_id}] 循环 {i + 1}/{n.max_times}")
            for child_id in n.children:
                child = graph.get_node(child_id)
                if child is None:
                    continue
                await self._execute_node(child, graph, records)

            # 检查提前退出条件
            if n.break_selector:
                try:
                    await self.hp.wait_for_selector(n.break_selector, timeout=3000)
                    self.logger.info(f"[{n.node_id}] 检测到 break 条件，退出循环")
                    break
                except Exception:
                    pass

    async def _exec_condition(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: ConditionNode
        try:
            await self.hp.wait_for_selector(n.selector, timeout=5000)
            branch = n.then_branch
            self.logger.info(f"[{n.node_id}] 条件满足 (存在 {n.selector})")
        except Exception:
            branch = n.else_branch
            self.logger.info(f"[{n.node_id}] 条件不满足 (不存在 {n.selector})")

        for child_id in branch:
            child = graph.get_node(child_id)
            if child is None:
                continue
            await self._execute_node(child, graph, records)

    async def _exec_script_ref(self, node: OrchNode, graph: OrchGraph, records: dict):
        n = node  # type: ScriptRefNode
        from scripts.script_engine import ScriptEngine
        engine = ScriptEngine()
        await engine.run(n.script_name, **n.script_kwargs)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------

    async def _auto_screenshot(self, node_id: str):
        """失败时自动截图"""
        try:
            if self.page:
                from utils.helpers import save_screenshot
                await save_screenshot(self.page, f"error_{node_id}")
        except Exception as e:
            self.logger.warning(f"自动截图失败: {e}")

"""
编排系统 — 树/图驱动的 AI 生成执行步骤

核心概念:
  - 基本单元节点 (Node): 页面操作的最小原子
  - 编排图 (OrchGraph): DAG 连接各节点定义执行流程
  - 图执行器 (GraphExecutor): 执行编排图
  - AI 规划器 (AIPlanner): 根据任务描述生成编排图，逐步固化成功路径

设计原则:
  1. 初始状态为空 → 完全由 AI 生成执行步骤
  2. 成功路径缓存 → 逐步固化高频路径
  3. 图结构可序列化 → 支持持久化和共享
"""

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
    node_from_dict,
    NODE_REGISTRY,
)
from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.executor import GraphExecutor, ExecutionResult, NodeStatus
from scripts.orchestration.ai_planner import AIPlanner, PlanCache

__all__ = [
    # nodes
    "OrchNode",
    "ClickNode",
    "FillNode",
    "WaitNode",
    "NavigateNode",
    "ScreenshotNode",
    "SleepNode",
    "WaitForLoadNode",
    "LoopNode",
    "ConditionNode",
    "ScriptRefNode",
    "node_from_dict",
    "NODE_REGISTRY",
    # graph
    "OrchGraph",
    # executor
    "GraphExecutor",
    "ExecutionResult",
    "NodeStatus",
    # planner
    "AIPlanner",
    "PlanCache",
]

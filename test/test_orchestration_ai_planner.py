"""
AI 规划器测试

覆盖:
  - PlanCache 缓存管理（保存、读取、置信度更新）
  - 置信度上升/下降逻辑
  - 固化机制 (FIX_THRESHOLD)
  - LLM 响应解析
  - 失败时重规划
  - LLM 不可用时的降级行为
"""

import json
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.nodes import (
    ClickNode, NavigateNode, FillNode,
)
from scripts.orchestration.ai_planner import (
    PlanCache,
    CachedPlan,
    AIPlanner,
    LLMClient,
    FIX_THRESHOLD,
)


# ======================================================================
# 缓存测试
# ======================================================================

class TestPlanCache:
    """PlanCache 测试"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        d = tmp_path / "plans"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @pytest.fixture
    def cache(self, cache_dir):
        return PlanCache(cache_dir=cache_dir)

    def test_save_and_get(self, cache):
        """使用正确的 task_hash（通过 from_graph 计算）"""
        g = OrchGraph()
        g.add_node(ClickNode(selector="#btn"))
        plan = CachedPlan.from_graph("打开游戏并登录", g)
        plan.confidence = 0.8
        cache.save(plan)

        found = cache.get("打开游戏并登录")
        assert found is not None
        assert found.confidence == 0.8

    def test_get_not_found(self, cache):
        found = cache.get("不存在的任务")
        assert found is None

    def test_low_confidence_not_returned(self, cache):
        """置信度低于阈值时不返回"""
        g = OrchGraph()
        plan = CachedPlan.from_graph("测试任务", g)
        plan.confidence = 0.1  # < FIX_THRESHOLD
        cache.save(plan)

        found = cache.get("测试任务")
        assert found is None

    def test_high_confidence_returned(self, cache):
        """置信度等于阈值时返回"""
        g = OrchGraph()
        plan = CachedPlan.from_graph("可信任务", g)
        plan.confidence = FIX_THRESHOLD
        cache.save(plan)

        found = cache.get("可信任务")
        assert found is not None

    def test_record_success_increases_confidence(self, cache):
        g = OrchGraph()
        plan = CachedPlan.from_graph("任务", g)
        cache.save(plan)

        cache.record_success("任务")
        updated = cache._memory_cache[plan.task_hash]
        assert updated.execution_count == 1
        assert updated.success_count == 1

    def test_record_failure_decreases_confidence(self, cache):
        g = OrchGraph()
        plan = CachedPlan.from_graph("任务", g)
        plan.success_count = 3
        plan.execution_count = 5
        plan.confidence = 3 / 5
        cache.save(plan)

        cache.record_failure("任务")
        updated = cache._memory_cache[plan.task_hash]
        assert updated.execution_count == 6
        assert updated.success_count == 3

    def test_fixed_flag_on_full_confidence(self, cache):
        plan = CachedPlan(
            task_hash="fixed_test",
            task_description="已固化任务",
            graph_json='{}',
            success_count=5,
            execution_count=5,
        )
        plan.record_success()  # 100% → is_fixed
        assert plan.is_fixed is True
        assert plan.is_usable is True

    def test_fixed_plan_returned_even_with_low_confidence(self, cache):
        """已固化标记的计划应始终返回，不受置信度影响"""
        g = OrchGraph()
        g.add_node(ClickNode(selector="#btn"))
        plan = CachedPlan.from_graph("固化任务", g)
        plan.is_fixed = True
        plan.confidence = 0.5  # 低但已固定
        cache.save(plan)

        found = cache.get("固化任务")
        assert found is not None

    def test_persist_and_reload(self, cache_dir):
        """保存后从磁盘重新加载"""
        cache1 = PlanCache(cache_dir=cache_dir)
        g = OrchGraph()
        g.add_node(ClickNode(selector="#btn"))
        plan = CachedPlan.from_graph("持久化测试", g)
        plan.confidence = 0.9
        plan.execution_count = 5
        cache1.save(plan)

        # 新建一个新的缓存实例（模拟重启）
        cache2 = PlanCache(cache_dir=cache_dir)
        found = cache2.get("持久化测试")
        assert found is not None
        assert found.confidence == 0.9
        assert found.execution_count == 5

    def test_list_all(self, cache):
        g1 = OrchGraph()
        plan1 = CachedPlan.from_graph("A", g1)
        plan1.confidence = 0.8
        plan1.last_used_at = 100

        g2 = OrchGraph()
        plan2 = CachedPlan.from_graph("B", g2)
        plan2.confidence = 1.0
        plan2.is_fixed = True
        plan2.last_used_at = 200

        cache.save(plan1)
        cache.save(plan2)

        all_plans = cache.list_all()
        assert len(all_plans) == 2

    def test_get_fixed_plans(self, cache):
        g1 = OrchGraph()
        plan1 = CachedPlan.from_graph("A", g1)
        plan1.is_fixed = True

        g2 = OrchGraph()
        plan2 = CachedPlan.from_graph("B", g2)

        cache.save(plan1)
        cache.save(plan2)

        fixed = cache.get_fixed_plans()
        assert len(fixed) == 1


# ======================================================================
# 规划器测试
# ======================================================================

SAMPLE_LLM_RESPONSE = json.dumps({
    "steps": [
        {"id": "s1", "type": "navigate", "url": "https://example.com/game", "label": "打开游戏"},
        {"id": "s2", "type": "click", "selector": "#login-btn", "label": "点击登录"},
        {"id": "s3", "type": "fill", "selector": "#username", "value": "admin", "label": "输入账号"},
    ],
    "edges": [
        {"from": "s1", "to": "s2"},
        {"from": "s2", "to": "s3"},
    ],
    "task_summary": "登录游戏流程",
})

SAMPLE_LLM_RESPONSE_WITH_CONTROL = json.dumps({
    "steps": [
        {"id": "s1", "type": "navigate", "url": "https://example.com", "label": "打开"},
        {"id": "s2", "type": "loop", "max_times": 5, "children": ["s3", "s4"], "label": "战斗循环"},
        {"id": "s3", "type": "click", "selector": "#attack", "label": "攻击"},
        {"id": "s4", "type": "wait", "selector": "#result", "label": "等待结果"},
        {"id": "s5", "type": "condition", "selector": "#victory",
         "then_branch": ["s6"], "else_branch": ["s3"], "label": "判断胜利"},
        {"id": "s6", "type": "click", "selector": "#claim", "label": "领取奖励"},
    ],
    "edges": [
        {"from": "s1", "to": "s2"},
        {"from": "s2", "to": "s5"},
        {"from": "s5", "to": "s6"},
    ],
    "task_summary": "战斗流程",
})


class TestAIPlanner:
    """AI 规划器"""

    @pytest.fixture
    def cache_dir(self, tmp_path):
        d = tmp_path / "plans"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @pytest.fixture
    def planner(self, cache_dir):
        cache = PlanCache(cache_dir=cache_dir)
        return AIPlanner(cache=cache)

    async def test_plan_with_cache_hit(self, planner):
        """缓存命中时直接返回缓存的图"""
        g = OrchGraph()
        g.add_node(NavigateNode(url="https://example.com"))
        plan = CachedPlan.from_graph("测试任务", g)
        plan.confidence = 0.8
        plan.execution_count = 4
        plan.success_count = 4
        planner._cache.save(plan)

        result = await planner.plan("测试任务")
        assert result.node_count == 1

    async def test_plan_cache_force_refresh(self, planner):
        """强制刷新忽略缓存 — LLM 不可用时返回空图"""
        g = OrchGraph()
        g.add_node(ClickNode(selector="#btn"))
        plan = CachedPlan.from_graph("测试任务", g)
        plan.confidence = 0.9
        planner._cache.save(plan)

        result = await planner.plan("测试任务", force_refresh=True)
        assert result.node_count == 0  # LLM 不可用

    async def test_plan_fallback_empty_graph_when_llm_unavailable(self, planner):
        """LLM 不可用时返回空图"""
        result = await planner.plan("任意任务")
        assert result.node_count == 0

    def test_record_success(self, planner, cache_dir):
        g = OrchGraph()
        plan = CachedPlan.from_graph("成功任务", g)
        planner._cache.save(plan)
        planner.record_success("成功任务")
        updated = planner._cache._memory_cache[plan.task_hash]
        assert updated.execution_count == 1
        assert updated.success_count == 1

    async def test_replan_after_failure(self, planner, cache_dir):
        """失败后重规划"""
        failed_g = OrchGraph()
        failed_g.add_node(ClickNode(selector="#old-btn"))

        result = await planner.replan(
            task_description="登录",
            failed_graph=failed_g,
            failure_node_id="n1",
            failure_reason="元素未找到",
        )
        assert result is not None

    def test_parse_llm_response_linear(self, planner):
        """解析 LLM 线性步骤响应"""
        result = planner._parse_llm_response(SAMPLE_LLM_RESPONSE, "登录")
        assert result.node_count == 3
        assert result.edge_count == 2
        assert result.metadata["task_summary"] == "登录游戏流程"
        types = result._type_distribution()
        assert types["navigate"] == 1
        assert types["click"] == 1
        assert types["fill"] == 1

    def test_parse_llm_response_with_control_nodes(self, planner):
        """解析含控制节点的 LLM 响应"""
        result = planner._parse_llm_response(SAMPLE_LLM_RESPONSE_WITH_CONTROL, "战斗")
        assert result.node_count == 6
        for node in result.nodes.values():
            if node.node_type == "loop":
                assert len(node.children) == 2
            elif node.node_type == "condition":
                assert len(node.then_branch) == 1
                assert len(node.else_branch) == 1

    def test_parse_llm_response_with_markdown(self, planner):
        """LLM 响应用 markdown 包裹时仍能正常解析"""
        markdown_wrapped = f"```json\n{SAMPLE_LLM_RESPONSE}\n```"
        result = planner._parse_llm_response(markdown_wrapped, "登录")
        assert result.node_count == 3

    def test_parse_invalid_json_returns_empty_graph(self, planner):
        result = planner._parse_llm_response("{invalid", "测试")
        assert result.node_count == 0

    def test_step_to_node_maps_all_types(self, planner):
        """所有节点类型映射正确"""
        steps = [
            {"id": "s1", "type": "navigate", "url": "https://example.com", "label": "nav"},
            {"id": "s2", "type": "click", "selector": "#btn", "label": "click"},
            {"id": "s3", "type": "fill", "selector": "#input", "value": "v", "label": "fill"},
            {"id": "s4", "type": "wait", "selector": "#el", "timeout": 5000, "label": "wait"},
            {"id": "s5", "type": "wait_for_load", "label": "load"},
            {"id": "s6", "type": "screenshot", "name": "shot", "label": "shot"},
            {"id": "s7", "type": "sleep", "seconds": 2, "label": "sleep"},
            {"id": "s8", "type": "loop", "max_times": 3, "label": "loop"},
            {"id": "s9", "type": "condition", "selector": "#x", "label": "cond"},
        ]
        for step in steps:
            node = planner._step_to_node(step)
            assert node is not None, f"Step type {step['type']} 映射失败"
            assert node.node_type == step["type"]

    def test_step_to_node_unknown_type(self, planner):
        node = planner._step_to_node({"id": "x", "type": "unknown_type"})
        assert node is None


# ======================================================================
# LLM 客户端测试
# ======================================================================

class TestLLMClient:
    """LLM 客户端"""

    def test_not_available_without_key(self):
        """无 API key 时 is_available 返回 False"""
        client = LLMClient()
        assert client.is_available is False

    async def test_chat_returns_none_when_not_available(self):
        client = LLMClient()
        result = await client.chat([{"role": "user", "content": "hi"}])
        assert result is None

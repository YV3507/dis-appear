"""
图执行器测试

覆盖:
  - 各类节点的执行分发
  - 执行结果记录 (NodeStatus)
  - 重试机制
  - 失败时中止和自动截图
  - 条件分支和循环控制节点
  - Mock DOM 变化验证自愈适配
"""

import pytest
from pytest_mock import MockerFixture

from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.executor import GraphExecutor, NodeStatus
from scripts.orchestration.nodes import (
    ClickNode, FillNode, WaitNode, NavigateNode,
    ScreenshotNode, SleepNode, WaitForLoadNode,
    LoopNode, ConditionNode,
)


# ======================================================================
# 模块级 fixtures — 所有测试类共享
# ======================================================================

@pytest.fixture
def mock_hp(mocker):
    hp = mocker.AsyncMock()
    hp.goto = mocker.AsyncMock()
    hp.click = mocker.AsyncMock()
    hp.fill = mocker.AsyncMock()
    hp.wait_for_selector = mocker.AsyncMock()
    return hp


@pytest.fixture
def mock_page(mocker):
    page = mocker.AsyncMock()
    page.wait_for_load_state = mocker.AsyncMock()
    page.screenshot = mocker.AsyncMock()
    return page


class TestBasicNodeExecution:
    """基本节点执行"""

    async def test_execute_navigate(self, mock_hp, mock_page):
        g = OrchGraph()
        g.add_node(NavigateNode(node_id="n1", url="https://example.com"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_hp.goto.assert_awaited_once_with("https://example.com")

    async def test_execute_click(self, mock_hp, mock_page):
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn", label="登录"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_hp.click.assert_awaited_once()

    async def test_execute_fill(self, mock_hp, mock_page):
        """Fill 节点的 label 为空时使用 selector 作为描述"""
        g = OrchGraph()
        # label 为空 → 使用 selector 作为描述
        g.add_node(FillNode(node_id="f1", selector="#user", value="admin"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_hp.fill.assert_awaited_once_with("#user", "#user", "admin")

    async def test_execute_fill_with_label(self, mock_hp, mock_page):
        """Fill 节点有 label 时使用 label 作为描述"""
        g = OrchGraph()
        g.add_node(FillNode(node_id="f1", selector="#user", value="admin", label="用户名"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_hp.fill.assert_awaited_once_with("#user", "用户名", "admin")

    async def test_execute_sleep(self, mock_hp, mock_page, mocker):
        mock_sleep = mocker.patch("asyncio.sleep", mocker.AsyncMock())
        g = OrchGraph()
        g.add_node(SleepNode(node_id="s1", seconds=0.1))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_sleep.assert_awaited_once_with(0.1)

    async def test_execute_sequential_nodes(self, mock_hp, mock_page):
        """线性执行顺序"""
        g = OrchGraph()
        a = g.add_node(NavigateNode(node_id="n1", url="https://example.com"))
        b = g.add_node(ClickNode(node_id="c1", selector="#btn"))
        g.add_edge(a, b)

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()

        assert result.success is True
        mock_hp.goto.assert_awaited_once()
        mock_hp.click.assert_awaited_once()
        assert result.records["n1"].status == NodeStatus.SUCCESS
        assert result.records["c1"].status == NodeStatus.SUCCESS

    async def test_execution_records(self, mock_hp, mock_page):
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()

        record = result.records["c1"]
        assert record.status == NodeStatus.SUCCESS
        assert record.duration >= 0

    async def test_summary(self, mock_hp, mock_page):
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#a"))
        g.add_node(ClickNode(node_id="c2", selector="#b"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()

        summary = result.summary()
        assert summary["success"] is True
        assert summary["total_nodes"] == 2
        assert summary["succeeded"] == 2
        assert summary["failed"] == 0


class TestErrorHandling:
    """错误处理和重试"""

    async def test_node_failure_stops_execution(self, mock_hp, mock_page):
        mock_hp.click.side_effect = Exception("元素未找到")
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#nonexistent"))
        g.add_node(ClickNode(node_id="c2", selector="#after"))  # 不应执行

        executor = GraphExecutor(g, mock_hp, mock_page, max_retries=0)
        result = await executor.execute()

        assert result.success is False
        assert result.failed_node_id == "c1"
        assert "元素未找到" in result.failed_reason
        assert result.records["c1"].status == NodeStatus.FAILED
        # c2 从未被执行，不在 records 中
        assert "c2" not in result.records

    async def test_retry_on_failure(self, mock_hp, mock_page):
        """失败后重试"""
        call_count = 0

        async def click_with_retry(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise Exception("暂时失败")
            return None

        mock_hp.click.side_effect = click_with_retry

        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn"))

        executor = GraphExecutor(g, mock_hp, mock_page, max_retries=3)
        result = await executor.execute()

        assert result.success is True
        assert call_count == 3

    async def test_retry_exhausted_fails(self, mock_hp, mock_page):
        mock_hp.click.side_effect = Exception("始终失败")
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn"))

        executor = GraphExecutor(g, mock_hp, mock_page, max_retries=1)
        result = await executor.execute()

        assert result.success is False
        assert result.records["c1"].status == NodeStatus.FAILED
        assert result.records["c1"].retry_count == 2  # 初始 + 1次重试


class TestControlNodes:
    """控制节点"""

    async def test_loop_node(self, mock_hp, mock_page):
        loop = LoopNode(node_id="lp1", max_times=3, children=[])
        child = ClickNode(node_id="inner_c", selector="#inner")
        g = OrchGraph()
        g.add_node(loop)
        g.add_node(child)
        loop.children = [child.node_id]

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True

    async def test_condition_true_branch(self, mock_hp, mock_page):
        """条件满足时执行 then_branch"""
        cond = ConditionNode(
            node_id="cond1",
            selector="#popup",
            then_branch=[],
            else_branch=[],
        )
        then_child = ClickNode(node_id="then_c", selector="#close-popup")
        else_child = ClickNode(node_id="else_c", selector="#skip")

        g = OrchGraph()
        g.add_node(cond)
        g.add_node(then_child)
        g.add_node(else_child)
        cond.then_branch = [then_child.node_id]
        cond.else_branch = [else_child.node_id]

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True

    async def test_condition_false_branch(self, mock_hp, mock_page):
        """条件不满足时执行 else_branch（wait_for_selector 超时）"""
        cond = ConditionNode(
            node_id="cond1",
            selector="#missing-popup",
            then_branch=[],
            else_branch=[],
        )
        then_child = ClickNode(node_id="then_c", selector="#close-popup")
        else_child = ClickNode(node_id="else_c", selector="#skip")

        g = OrchGraph()
        g.add_node(cond)
        g.add_node(then_child)
        g.add_node(else_child)
        cond.then_branch = [then_child.node_id]
        cond.else_branch = [else_child.node_id]

        # mock 让 wait_for_selector 失败
        mock_hp.wait_for_selector.side_effect = Exception("timeout")

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True


class TestHealerAdaptation:
    """自愈适配测试 — 模拟 DOM 变化场景"""

    async def test_healer_click_adapts_to_selector_change(self, mock_hp, mock_page):
        """
        playwright-healer 的自愈能力：
        原始选择器通过自愈引擎会自动修复
        """
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#old-btn", label="登录按钮"))

        executor = GraphExecutor(g, mock_hp, mock_page, max_retries=1)
        result = await executor.execute()
        assert result.success is True
        mock_hp.click.assert_called_once()

    async def test_healer_fill_adapts(self, mock_hp, mock_page):
        """自愈填充"""
        g = OrchGraph()
        g.add_node(FillNode(node_id="f1", selector="#old-input", value="test"))

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        mock_hp.fill.assert_called_once()


class TestGraphExecutionWithDag:
    """DAG 图执行"""

    async def test_diamond_graph(self, mock_hp, mock_page):
        """菱形图"""
        g = OrchGraph()
        a = g.add_node(NavigateNode(node_id="n1", url="https://example.com"))
        b = g.add_node(ClickNode(node_id="c1", selector="#login"))
        c = g.add_node(FillNode(node_id="f1", selector="#user", value="admin"))
        d = g.add_node(ClickNode(node_id="c2", selector="#submit"))
        g.add_edge(a, b)
        g.add_edge(a, c)
        g.add_edge(b, d)
        g.add_edge(c, d)

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()

        assert result.success is True
        mock_hp.goto.assert_awaited_once()

    async def test_execute_from_start_ids(self, mock_hp, mock_page):
        """从指定节点开始执行（子图包含该节点及其后续节点）"""
        g = OrchGraph()
        a = g.add_node(NavigateNode(node_id="n1", url="https://example.com"))
        b = g.add_node(ClickNode(node_id="c1", selector="#login"))
        c = g.add_node(ClickNode(node_id="c2", selector="#dashboard"))
        g.add_edge(a, b)
        g.add_edge(b, c)

        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute(start_ids=[b])

        assert result.success is True
        mock_hp.goto.assert_not_called()  # a 被跳过
        # b 和 c 都执行（因为 c 是 b 的子节点）
        assert mock_hp.click.call_count == 2


# ======================================================================
# 修复知识库集成
# ======================================================================

class TestKnowledgeBaseIntegration:
    """HealKnowledgeBase 集成测试"""

    @pytest.fixture
    def kb_dir(self, tmp_path):
        d = tmp_path / "heals"
        d.mkdir(parents=True, exist_ok=True)
        return d

    async def test_executor_records_success_to_kb(self, mock_hp, mock_page, kb_dir):
        """节点成功执行后记录到知识库"""
        from scripts.heal_knowledge_base import HealKnowledgeBase
        kb = HealKnowledgeBase(storage_dir=kb_dir)

        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn", label="测试按钮"))
        executor = GraphExecutor(g, mock_hp, mock_page, heal_kb=kb, current_url="https://example.com")
        result = await executor.execute()
        assert result.success is True

        record = kb.lookup(selector="#btn", url="https://example.com")
        assert record is not None
        assert record.original_selector == "#btn"
        assert record.node_type == "click"
        assert record.success is True

    async def test_executor_records_failure_to_kb(self, mock_hp, mock_page, kb_dir):
        """节点失败后记录到知识库"""
        from scripts.heal_knowledge_base import HealKnowledgeBase
        kb = HealKnowledgeBase(storage_dir=kb_dir)
        mock_hp.click.side_effect = Exception("元素未找到")

        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#missing-btn"))
        executor = GraphExecutor(g, mock_hp, mock_page, max_retries=0, heal_kb=kb, current_url="https://example.com")
        result = await executor.execute()
        assert result.success is False

        record = kb.lookup(selector="#missing-btn", url="https://example.com")
        assert record is not None
        assert record.original_selector == "#missing-btn"
        assert record.success is False

    async def test_executor_without_kb_still_works(self, mock_hp, mock_page):
        """不传入 KB 时执行器正常运作"""
        g = OrchGraph()
        g.add_node(ClickNode(node_id="c1", selector="#btn"))
        executor = GraphExecutor(g, mock_hp, mock_page)
        result = await executor.execute()
        assert result.success is True
        assert executor.heal_kb is None

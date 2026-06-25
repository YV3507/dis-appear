"""
编排节点测试

覆盖:
  - 各类节点创建和属性
  - 节点序列化/反序列化 (to_dict / from_dict)
  - 节点类型注册表 (NODE_REGISTRY)
  - 控制节点 (Loop, Condition)
"""

import pytest

from scripts.orchestration.nodes import (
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


class TestBasicNodes:
    """基本操作节点测试"""

    def test_click_node(self):
        node = ClickNode(selector="#login-btn", label="登录按钮", description="点击登录按钮")
        assert node.node_type == "click"
        assert node.selector == "#login-btn"
        assert node.label == "登录按钮"
        assert node.node_id  # 自动生成

    def test_fill_node(self):
        node = FillNode(selector="#username", value="test_user", label="用户名输入")
        assert node.node_type == "fill"
        assert node.selector == "#username"
        assert node.value == "test_user"

    def test_navigate_node(self):
        node = NavigateNode(url="https://example.com")
        assert node.node_type == "navigate"
        assert node.url == "https://example.com"

    def test_wait_node(self):
        node = WaitNode(selector="#result", timeout=5000)
        assert node.node_type == "wait"
        assert node.timeout == 5000

    def test_wait_for_load_node(self):
        node = WaitForLoadNode(state="domcontentloaded")
        assert node.node_type == "wait_for_load"
        assert node.state == "domcontentloaded"

    def test_screenshot_node(self):
        node = ScreenshotNode(name="login_page")
        assert node.node_type == "screenshot"

    def test_sleep_node(self):
        node = SleepNode(seconds=2.5)
        assert node.node_type == "sleep"
        assert node.seconds == 2.5

    def test_auto_generated_id(self):
        """每个节点自动生成唯一 ID"""
        n1 = ClickNode(selector="#a")
        n2 = ClickNode(selector="#b")
        assert n1.node_id != n2.node_id

    def test_custom_id(self):
        node = ClickNode(node_id="my_custom_id", selector="#btn")
        assert node.node_id == "my_custom_id"


class TestControlNodes:
    """控制节点测试"""

    def test_loop_node(self):
        node = LoopNode(max_times=5, children=["c1", "c2"], break_selector="#done")
        assert node.node_type == "loop"
        assert node.max_times == 5
        assert node.children == ["c1", "c2"]
        assert node.break_selector == "#done"

    def test_loop_default_values(self):
        node = LoopNode()
        assert node.max_times == 10
        assert node.children == []
        assert node.break_selector == ""

    def test_condition_node(self):
        node = ConditionNode(
            selector="#popup",
            then_branch=["c1"],
            else_branch=["c2"],
        )
        assert node.node_type == "condition"
        assert node.selector == "#popup"
        assert node.then_branch == ["c1"]
        assert node.else_branch == ["c2"]

    def test_script_ref_node(self):
        node = ScriptRefNode(script_name="login_script", script_kwargs={"url": "https://example.com"})
        assert node.node_type == "script_ref"
        assert node.script_name == "login_script"


class TestSerialization:
    """序列化/反序列化测试"""

    SERIALIZABLE_TYPES = [
        ("click", ClickNode(selector="#btn", label="按钮")),
        ("fill", FillNode(selector="#input", value="v")),
        ("wait", WaitNode(selector="#el")),
        ("navigate", NavigateNode(url="https://example.com")),
        ("screenshot", ScreenshotNode(name="shot")),
        ("sleep", SleepNode(seconds=3.0)),
        ("wait_for_load", WaitForLoadNode()),
        ("loop", LoopNode(max_times=3, children=["a", "b"])),
        ("condition", ConditionNode(selector="#x", then_branch=["a"], else_branch=["b"])),
        ("script_ref", ScriptRefNode(script_name="test")),
    ]

    def test_all_types_serialize_deserialize(self):
        """验证所有节点类型的 to_dict / from_dict 往返"""
        for type_name, node in self.SERIALIZABLE_TYPES:
            d = node.to_dict()
            assert d["type"] == type_name, f"{type_name}: type mismatch"

            restored = node_from_dict(d)
            assert restored.node_type == node.node_type
            assert restored.node_id == node.node_id
            assert restored.label == node.label
            assert restored.to_dict() == d, f"{type_name}: round-trip mismatch"

    def test_node_from_dict_invalid_type(self):
        with pytest.raises(ValueError, match="未知节点类型"):
            node_from_dict({"type": "nonexistent"})

    def test_node_registry_contains_all_types(self):
        """注册表包含所有节点类型"""
        expected_types = {
            "click", "fill", "wait", "navigate",
            "screenshot", "sleep", "wait_for_load",
            "loop", "condition", "script_ref",
        }
        assert expected_types.issubset(set(NODE_REGISTRY.keys()))

    def test_serialization_preserves_description(self):
        node = ClickNode(selector="#btn", label="按钮", description="描述文本")
        d = node.to_dict()
        restored = node_from_dict(d)
        assert restored.description == "描述文本"

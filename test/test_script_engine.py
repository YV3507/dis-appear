"""
ScriptEngine + BaseScript 测试

覆盖:
  - 脚本注册/解析/发现
  - 脚本生命周期（setup → execute → teardown）
  - _camel_to_snake 纯函数
  - BaseScript 依赖注入（mock 浏览器服务）
  - 异常路径
"""

import pytest
from pytest_mock import MockerFixture

from scripts.base_script import BaseScript, ScriptError, ScriptAbort
from scripts.script_engine import ScriptEngine, _camel_to_snake
from core.service_locator import ServiceLocator


# ======================================================================
# 纯函数测试
# ======================================================================

@pytest.mark.parametrize("camel,expected", [
    ("ExampleGame", "example_game"),
    ("DailyQuest", "daily_quest"),
    ("Simple", "simple"),
    ("HTTPServer", "http_server"),
    ("XMLParser", "xml_parser"),
    ("AlreadySnake", "already_snake"),
])
def test_camel_to_snake(camel, expected):
    assert _camel_to_snake(camel) == expected


# ======================================================================
# ScriptEngine 注册与解析
# ======================================================================

class TestScriptEngineRegistry:

    def setup_method(self):
        self.engine = ScriptEngine()

    def test_register(self):
        class SimpleScript(BaseScript):
            async def execute(self):
                pass

        self.engine.register("simple", SimpleScript)
        assert "simple" in self.engine.available_scripts

    def test_register_non_subclass(self):
        class NotAScript:
            pass

        with pytest.raises(TypeError, match="必须继承"):
            self.engine.register("bad", NotAScript)

    def test_register_base_class_directly(self):
        with pytest.raises(TypeError, match="必须继承"):
            self.engine.register("base", BaseScript)

    def test_register_all(self):
        class ScriptA(BaseScript):
            async def execute(self): pass

        class ScriptB(BaseScript):
            async def execute(self): pass

        self.engine.register_all(ScriptA, ScriptB)
        assert "script_a" in self.engine.available_scripts
        assert "script_b" in self.engine.available_scripts

    def test_resolve_by_name(self):
        class MyGame(BaseScript):
            async def execute(self): pass

        self.engine.register("my_game", MyGame)
        cls = self.engine.resolve("my_game")
        assert cls is MyGame

    def test_resolve_unregistered(self):
        with pytest.raises(KeyError, match="未找到"):
            self.engine.resolve("nonexistent")

    def test_get_nonexistent(self):
        assert self.engine.get("nonexistent") is None

    def test_create(self):
        class TestScript(BaseScript):
            async def execute(self): pass

        self.engine.register("test", TestScript)
        instance = self.engine.create("test")
        assert isinstance(instance, TestScript)


# ======================================================================
# ScriptEngine 发现
# ======================================================================

class TestScriptEngineDiscovery:

    def test_discover_finds_example_game(self):
        """自动发现应该找到 scripts 下的 example_game"""
        engine = ScriptEngine()
        discovered = engine.discover("scripts")
        assert "example_game" in discovered

    def test_discover_skips_base_and_engine(self):
        engine = ScriptEngine()
        discovered = engine.discover("scripts")
        assert "base" not in discovered
        assert "script_engine" not in discovered


# ======================================================================
# BaseScript 生命周期（注入 mock 浏览器服务）
# ======================================================================

class TestBaseScriptLifecycle:

    async def test_run_calls_lifecycle(self, mock_browser_service):
        """run() 应按序调用 setup → execute → teardown"""
        calls = []

        class LifecycleScript(BaseScript):
            async def setup(self):
                calls.append("setup")

            async def execute(self):
                calls.append("execute")

            async def teardown(self):
                calls.append("teardown")

        script = LifecycleScript(_browser_svc=mock_browser_service)
        await script.run()

        assert calls == ["setup", "execute", "teardown"]

    async def test_execute_required(self, mock_browser_service):
        """不实现 execute 的子类应抛 TypeError"""
        with pytest.raises(TypeError):
            script = BaseScript(_browser_svc=mock_browser_service)
            await script.run()

    async def test_script_abort_skips_error(self, mock_browser_service):
        """ScriptAbort 不应传播"""
        class AbortScript(BaseScript):
            async def execute(self):
                raise ScriptAbort("主动中止")

        script = AbortScript(_browser_svc=mock_browser_service)
        result = await script.run()
        assert result is None  # ScriptAbort 返回 None

    async def test_script_error_propagates(self, mock_browser_service):
        """普通异常应传播"""
        class FailScript(BaseScript):
            async def execute(self):
                raise ScriptError("执行失败")

        script = FailScript(_browser_svc=mock_browser_service)
        with pytest.raises(ScriptError, match="执行失败"):
            await script.run()


# ======================================================================
# BaseScript 快捷方法
# ======================================================================

class TestBaseScriptShortcuts:

    async def test_goto_delegates(self, mock_browser_service):
        script = _make_script(mock_browser_service)
        await script.goto("https://test.com")
        mock_browser_service.healer_page.goto.assert_awaited_once_with("https://test.com")

    async def test_click_delegates(self, mock_browser_service):
        script = _make_script(mock_browser_service)
        await script.click("#btn", "按钮")
        mock_browser_service.healer_page.click.assert_awaited_once()

    async def test_fill_delegates(self, mock_browser_service):
        script = _make_script(mock_browser_service)
        await script.fill("#input", "value", "输入框")
        mock_browser_service.healer_page.fill.assert_awaited_once()

    async def test_wait_for_load_delegates(self, mock_browser_service):
        script = _make_script(mock_browser_service)
        await script.wait_for_load()
        mock_browser_service.page.wait_for_load_state.assert_awaited_once_with("networkidle")

    async def test_hp_property_uses_injected_svc(self, mock_browser_service):
        """注入 browser_svc 后 hp 应由此获取，而非 ServiceLocator"""
        script = _make_script(mock_browser_service)
        hp = script.hp
        assert hp is mock_browser_service.healer_page


# ======================================================================
# ScriptEngine 批量执行
# ======================================================================

class TestScriptEngineBatch:

    async def test_run_all_collects_results(self, mock_browser_service):
        engine = ScriptEngine()

        # 注册两个简单脚本
        def _make_cls(name):
            cls_name = name

            class DynamicScript(BaseScript):
                def __init__(self, *args, **kwargs):
                    super().__init__(script_name=cls_name, _browser_svc=mock_browser_service)

                async def execute(self):
                    return f"{cls_name}_done"

            DynamicScript.__name__ = f"{name.capitalize()}Script"
            return DynamicScript

        engine.register("script_a", _make_cls("A"))
        engine.register("script_b", _make_cls("B"))

        results = await engine.run_all("script_a", "script_b")
        assert results["script_a"] == "A_done"
        assert results["script_b"] == "B_done"

    async def test_run_all_continues_on_failure(self, mock_browser_service):
        engine = ScriptEngine()

        class GoodScript(BaseScript):
            def __init__(self, *args, **kwargs):
                super().__init__(_browser_svc=mock_browser_service)

            async def execute(self):
                return "ok"

        class BadScript(BaseScript):
            def __init__(self, *args, **kwargs):
                super().__init__(_browser_svc=mock_browser_service)

            async def execute(self):
                raise RuntimeError("oops")

        engine.register("good", GoodScript)
        engine.register("bad", BadScript)

        results = await engine.run_all("good", "bad")
        assert results["good"] == "ok"
        assert isinstance(results["bad"], RuntimeError)


# ======================================================================
# 帮助函数
# ======================================================================

def _make_script(mock_browser_service) -> BaseScript:
    """创建 TestScript 实例"""

    class TestScript(BaseScript):
        async def execute(self):
            pass

    return TestScript(_browser_svc=mock_browser_service)

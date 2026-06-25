"""
ServiceLocator 测试

覆盖:
  - 注册与解析（工厂/实例）
  - 单例 vs 非单例
  - 异步工厂
  - 生命周期管理（init_all / shutdown_all）
  - 异常路径
"""

import pytest
from pytest_mock import MockerFixture

from core.service_locator import (
    ServiceLocator,
    Initializable,
    Shutdownable,
)


# ======================================================================
# 基础注册与解析
# ======================================================================

class TestRegistration:
    """注册与解析基础功能"""

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    def test_register_with_factory(self):
        self.svc.register("greeter", lambda: "hello")
        assert self.svc.get("greeter") == "hello"

    def test_register_with_instance(self):
        obj = {"my": "object"}
        self.svc.register_instance("obj", obj)
        assert self.svc.get("obj") is obj  # 同一引用（单例）

    def test_register_none(self):
        self.svc.register("none_val", instance=None)
        assert self.svc.get("none_val") is None

    def test_register_without_factory_or_instance(self):
        with pytest.raises(ValueError, match="必须提供"):
            self.svc.register("bad")

    def test_get_unregistered(self):
        with pytest.raises(KeyError, match="not_registered"):
            self.svc.get("not_registered")

    def test_get_or_none(self):
        assert self.svc.get_or_none("nonexistent") is None

    def test_has(self):
        self.svc.register_instance("x", 1)
        assert self.svc.has("x") is True
        assert self.svc.has("y") is False


# ======================================================================
# 单例 vs 非单例
# ======================================================================

class TestSingleton:

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    def test_singleton_returns_same_instance(self):
        self.svc.register("counter", lambda: {}, singleton=True)
        a = self.svc.get("counter")
        b = self.svc.get("counter")
        assert a is b

    def test_non_singleton_returns_new_instance(self):
        self.svc.register("counter", lambda: {}, singleton=False)
        a = self.svc.get("counter")
        b = self.svc.get("counter")
        assert a is not b


# ======================================================================
# 异步工厂
# ======================================================================

class TestAsync:

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    async def test_async_factory_singleton(self):
        async def factory():
            return {"async": True}

        self.svc.register("async_svc", factory, singleton=True)
        result = await self.svc.get_async("async_svc")
        assert result["async"] is True

        # 单例: 第二次返回同一实例
        result2 = await self.svc.get_async("async_svc")
        assert result2 is result

    async def test_async_factory_non_singleton(self):
        call_count = 0

        async def factory():
            nonlocal call_count
            call_count += 1
            return {"count": call_count}

        self.svc.register("async_ns", factory, singleton=False)
        r1 = await self.svc.get_async("async_ns")
        r2 = await self.svc.get_async("async_ns")
        assert r1["count"] == 1
        assert r2["count"] == 2
        assert r1 is not r2


# ======================================================================
# 生命周期
# ======================================================================

class TestLifecycle:

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    async def test_init_all_calls_init(self):
        init_called = []

        class MyService(Initializable, Shutdownable):
            async def init(self):
                init_called.append("init")

            async def shutdown(self):
                init_called.append("shutdown")

        self.svc.register("my_svc", MyService, singleton=True)
        await self.svc.init_all()

        assert init_called == ["init"]

        await self.svc.shutdown_all()
        assert init_called == ["init", "shutdown"]

    async def test_shutdown_reverse_order(self):
        order = []

        class SvcA(Shutdownable):
            async def shutdown(self):
                order.append("A")

        class SvcB(Shutdownable):
            async def shutdown(self):
                order.append("B")

        self.svc.register("b", SvcB, singleton=True)
        self.svc.register("a", SvcA, singleton=True)

        await self.svc.init_all()
        await self.svc.shutdown_all()

        # 逆序: B 先注册，应后关闭
        # B 先注册 → shutdown 顺序: A → B
        assert order == ["A", "B"]

    async def test_shutdown_swallows_exceptions(self, mocker):
        """shutdown 异常不应传播"""

        class BadService(Shutdownable):
            async def shutdown(self):
                raise RuntimeError("boom")

        self.svc.register_instance("bad", BadService())
        await self.svc.init_all()
        await self.svc.shutdown_all()  # 不应抛异常

    async def test_non_initializable_skipped(self):
        """未实现 Initializable/Shutdownable 的服务应跳过"""

        class PlainService:
            pass

        inst = PlainService()
        self.svc.register_instance("plain", inst)
        await self.svc.init_all()  # 不应抛异常


# ======================================================================
# 并发安全
# ======================================================================

class TestConcurrency:

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    def test_thread_safe_registration(self):
        """并发注册不应死锁或丢失"""
        import threading

        results = []

        def register_svc(name):
            self.svc.register_instance(name, name)
            results.append(name)

        threads = [threading.Thread(target=register_svc, args=(f"s{i}",)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        svc = self.svc.registered_services
        for i in range(10):
            assert f"s{i}" in svc


# ======================================================================
# 查询
# ======================================================================

class TestQuery:

    def setup_method(self):
        from core.service_locator import ServiceLocator
        ServiceLocator._reset_singleton()
        self.svc = ServiceLocator()

    def test_contains(self):
        self.svc.register_instance("a", 1)
        assert "a" in self.svc
        assert "b" not in self.svc

    def test_registered_services(self):
        self.svc.register_instance("x", 1)
        self.svc.register_instance("y", 2)
        assert "x" in self.svc.registered_services
        assert "y" in self.svc.registered_services

    def test_repr(self):
        self.svc.register_instance("svc1", 1)
        rep = repr(self.svc)
        assert "svc1" in rep

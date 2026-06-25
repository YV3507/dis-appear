"""
服务定位器 (ServiceLocator)

应用级 IoC 容器，统一管理服务的注册、解析和生命周期。

设计思路:
  为什么不直接使用依赖注入框架（如 dependency-injector）？
  - 项目规模小，不需要完整的 DI 框架
  - ServiceLocator 模式在这里更合适：大多数服务是全局单例
    （浏览器、LLM 客户端），不需要在每个构造函数中注入
  - 测试时可以通过 register() 替换为 mock 实例

核心原则:
  - 按名称注册工厂或实例
  - 延迟初始化（首次 get() 时创建）
  - 支持单例 / 非单例模式
  - 统一的生命周期管理 (init / shutdown)
  - 服务间依赖通过 get() 获取，在 init() 阶段完成

与 ConfigCenter 的对比:
  ConfigCenter 管理"数据"（配置），ServiceLocator 管理"服务实例"（对象）。
  两者都采用线程安全单例模式，但职责正交。
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# 哨兵值，用于区分"未传参"和"传了 None"
# 因为 instance=None 是合法调用（注册一个 None 值的服务），
# 不能直接用 None 做默认值来判断用户是否传了 instance 参数
_MISSING = object()

# 工厂类型: () -> T 或 async () -> T
Factory = Callable[[], Any]
AsyncFactory = Callable[[], Any]


# ======================================================================
# 可选生命周期接口
# 服务类可以选择性实现这些接口来参与 ServiceLocator 的生命周期管理
# ======================================================================

class Initializable(ABC):
    """
    服务初始化接口（可选）。

    实现此接口的服务会在 ServiceLocator.init_all() 时自动调用 init()。
    典型用途：建立数据库连接、启动浏览器、加载资源等。
    """
    @abstractmethod
    async def init(self) -> None: ...


class Shutdownable(ABC):
    """
    服务关闭接口（可选）。

    实现此接口的服务会在 ServiceLocator.shutdown_all() 时自动调用 shutdown()。
    关闭顺序与注册顺序相反（LIFO）。
    典型用途：关闭浏览器、关闭 HTTP 连接、刷新缓冲区等。
    """
    @abstractmethod
    async def shutdown(self) -> None: ...


# ======================================================================
# 服务注册条目
# 内部数据结构，不对外暴露
# ======================================================================

class _ServiceEntry:
    """
    服务注册条目。

    封装服务实例的创建策略（工厂 vs 预创建实例）和生命周期信息。
    __slots__ 优化内存占用（注册的服务较多时有用）。
    """

    __slots__ = ("name", "factory", "singleton", "instance", "initialized")

    def __init__(self, name: str, factory: Optional[Factory], singleton: bool):
        self.name = name
        self.factory = factory
        self.singleton = singleton
        self.instance: Any = None
        self.initialized = False

    def resolve(self) -> Any:
        """
        同步解析服务实例。
        单例模式：首次调用时创建，后续返回缓存实例。
        非单例模式：每次调用都创建新实例。
        """
        if self.singleton:
            if self.instance is None:
                self.instance = self.factory() if self.factory else None
                self.initialized = True
            return self.instance
        return self.factory() if self.factory else None

    async def resolve_async(self) -> Any:
        """
        异步解析服务实例。
        支持异步工厂函数（返回 awaitable 的工厂）。
        单例模式下，如果工厂是异步的，等待其完成。
        """
        if self.singleton:
            if self.instance is None:
                result = self.factory()
                self.instance = await result if hasattr(result, "__await__") else result
                self.initialized = True
            return self.instance
        result = self.factory()
        return await result if hasattr(result, "__await__") else result


# ======================================================================
# 服务定位器
# ======================================================================

class ServiceLocator:
    """
    服务定位器 - 线程安全单例。

    同一进程内的所有服务都注册到同一个 ServiceLocator 实例，
    模块间通过服务名称解耦。

    使用方法:
      svc = ServiceLocator()

      # 注册工厂（延迟创建）
      svc.register("browser", BrowserService, singleton=True)

      # 注册已有实例
      svc.register_instance("config", my_config)

      # 解析
      browser = svc.get("browser")

      # 生命周期
      await svc.init_all()
      # ... 使用服务 ...
      await svc.shutdown_all()
    """

    _instance: Optional["ServiceLocator"] = None
    _singleton_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        """双检锁单例模式"""
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._entries: dict[str, _ServiceEntry] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------

    def register(
        self,
        name: str,
        factory: Optional[Factory] = None,
        *,
        instance: Any = _MISSING,
        singleton: bool = True,
    ) -> "ServiceLocator":
        """
        注册服务。

        Args:
            name: 服务唯一名称，其他模块通过此名称获取服务实例
            factory: 工厂函数（延迟创建时使用）。可以是同步或异步函数。
            instance: 直接传入实例（优先级高于 factory）。传 None 也是有效值。
            singleton: 是否单例模式（默认 True）。非单例时每次 get() 都新建实例。

        NOTE:
          factory 和 instance 不能同时提供。当 instance 参数被传入时（即使是 None），
          factory 参数被忽略。使用 _MISSING 哨兵值来区分"没传"和"传了 None"。
        """
        with self._lock:
            if instance is not _MISSING:
                entry = _ServiceEntry(name, None, singleton)
                entry.instance = instance
                entry.initialized = True
            elif factory is not None:
                entry = _ServiceEntry(name, factory, singleton)
            else:
                raise ValueError(f"注册 '{name}' 必须提供 factory 或 instance")
            self._entries[name] = entry
        logger.debug(f"服务已注册: {name} (singleton={singleton})")
        return self

    def register_instance(self, name: str, instance: Any) -> "ServiceLocator":
        """
        注册已创建的服务实例（快捷方式）。
        等同于 register(name, instance=instance, singleton=True)。
        常用于注册测试 mock 对象。
        """
        return self.register(name, instance=instance, singleton=True)

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------

    def get(self, name: str) -> Any:
        """
        同步解析服务。
        如果服务未注册，抛 KeyError。
        单例服务的工厂函数只在首次调用时执行。
        """
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                raise KeyError(f"服务未注册: {name}")
            return entry.resolve()

    async def get_async(self, name: str) -> Any:
        """
        异步解析服务。
        和 get() 的区别在于支持异步工厂函数。
        如果工厂是异步的，get() 会失败（返回 coroutine 对象而非实例）。
        """
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                raise KeyError(f"服务未注册: {name}")
            return await entry.resolve_async()

    def get_or_none(self, name: str) -> Optional[Any]:
        """安全获取，服务不存在时返回 None 而非抛异常"""
        try:
            return self.get(name)
        except KeyError:
            return None

    def has(self, name: str) -> bool:
        """检查服务是否已注册"""
        with self._lock:
            return name in self._entries

    # ------------------------------------------------------------------
    # 生命周期
    # init_all / shutdown_all 按注册顺序（正序/逆序）执行
    # ------------------------------------------------------------------

    async def init_all(self) -> None:
        """
        初始化所有已注册但尚未初始化的单例服务。
        按注册顺序调用实现了 Initializable.init() 的服务。
        幂等操作：已初始化的服务跳过。
        """
        with self._lock:
            entries = list(self._entries.values())

        for entry in entries:
            if not entry.singleton or entry.initialized:
                continue
            instance = entry.instance or entry.resolve()
            if isinstance(instance, Initializable):
                logger.info(f"正在初始化服务: {entry.name}")
                await instance.init()
                entry.initialized = True

    async def shutdown_all(self) -> None:
        """
        优雅关闭所有服务。
        逆序调用实现了 Shutdownable.shutdown() 的服务（后注册的先关闭）。
        单个服务的关闭失败不会阻止其他服务关闭（for 循环捕获异常）。
        """
        with self._lock:
            entries = list(reversed(list(self._entries.values())))

        for entry in entries:
            if not entry.initialized or entry.instance is None:
                continue
            instance = entry.instance
            if isinstance(instance, Shutdownable):
                logger.info(f"正在关闭服务: {entry.name}")
                try:
                    await instance.shutdown()
                except Exception as e:
                    logger.error(f"关闭服务 '{entry.name}' 失败: {e}")

    def clear(self) -> None:
        """清空所有注册（仅用于测试）"""
        with self._lock:
            self._entries.clear()

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    @property
    def registered_services(self) -> list[str]:
        """返回所有已注册服务的名称列表"""
        with self._lock:
            return list(self._entries.keys())

    def __contains__(self, name: str) -> bool:
        return self.has(name)

    def __repr__(self) -> str:
        return f"ServiceLocator(services={self.registered_services})"

    # ------------------------------------------------------------------
    # 测试工具
    # ------------------------------------------------------------------

    @classmethod
    def _reset_singleton(cls) -> None:
        """
        重置单例（仅用于测试）。
        删除 _instance，下次 __new__ 会创建新实例。
        """
        with cls._singleton_lock:
            cls._instance = None

"""
脚本基类 — 所有脚本的抽象基类

设计意图:
  - 统一脚本生命周期: setup → execute → teardown
  - 自动获取浏览器服务实例（通过 ServiceLocator）
  - 内置日志、截图、错误处理能力
  - 提供 hp/page 属性直接访问自愈浏览器页面
  - 脚本间可继承复用公共流程

生命周期:
  run() → setup() → execute() → teardown()
              ↑          ↑           ↑
           可选覆盖    必须实现      可选覆盖

用法:
  class MyScript(BaseScript):
      async def execute(self):
          await self.goto("https://example.com")
          await self.click("#login-btn")

约定:
  - 异常用 ScriptError 表示脚本逻辑错误
  - 用 ScriptAbort 表示主动中止（非错误），teardown 仍会执行
  - 子类在 setup() 中初始化资源，execute() 中执行业务逻辑
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any, Optional

from core.log_center import LogCenter
from core.service_locator import ServiceLocator


class ScriptError(Exception):
    """
    脚本执行异常。
    表示脚本逻辑层面的错误（如"需要点击的元素不存在"），
    和系统异常（如网络断开）区分开。
    """
    pass


class ScriptAbort(Exception):
    """
    脚本中止信号（非错误）。
    用于脚本内部主动退出（如"已达到每日上限，停止执行"），
    run() 会将其视为正常结束而非异常。
    """
    pass


class BaseScript(ABC):
    """
    脚本基类。

    子类需实现 execute() 方法。
    内置 hp (HealingPage, 自愈页面) 和 logger 供子类使用。
    自动从 ServiceLocator 解析浏览器服务，子类不需要关心浏览器初始化。

    Attributes:
        hp:     自愈 HealingPage 实例（延迟初始化）
        page:   原生 Playwright Page 实例（通过 hp 触发初始化）
        logger: 模块级 logger，日志名包含脚本名便于区分
        name:   脚本显示名称
    """

    def __init__(self, script_name: str = "", _browser_svc=None):
        """
        Args:
            script_name: 脚本显示名称（日志中使用）
            _browser_svc: 浏览器服务实例（测试注入用，不传则从 ServiceLocator 获取）
        """
        self._name = script_name or self.__class__.__name__
        self.logger = LogCenter().get_logger(f"script.{self._name}")
        self._browser_svc = _browser_svc
        self._hp = None
        self._page = None

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def hp(self):
        """
        自愈 HealingPage 实例。

        延迟初始化：首次访问时从 _browser_svc 或 ServiceLocator 获取。
        测试时可以通过 _browser_svc 参数注入 mock 对象。
        """
        if self._hp is None:
            if self._browser_svc is not None:
                self._hp = self._browser_svc.healer_page
                self._page = self._browser_svc.page
            else:
                svc = ServiceLocator()
                self._browser_svc = svc.get("browser")
                self._hp = self._browser_svc.healer_page
                self._page = self._browser_svc.page
        return self._hp

    @property
    def page(self):
        """
        原生 Playwright Page 实例。

        如果先访问 page 后访问 hp，page 会触发 hp 的延迟初始化。
        推荐只使用 hp（自愈版本），原生 page 仅用于 wait_for_load_state 等
        playwright-healer 未包装的 API。
        """
        if self._page is None:
            _ = self.hp  # 触发延迟初始化
        return self._page

    @property
    def name(self) -> str:
        return self._name

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def setup(self) -> None:
        """
        脚本初始化（可选覆盖）。

        在 execute() 之前调用。适合做:
          - 配置验证
          - 资源预加载
          - 条件检查（如检查是否已达到每日上限）
        """
        self.logger.info(f"[{self._name}] 开始初始化...")

    @abstractmethod
    async def execute(self) -> Any:
        """
        ★ 脚本核心逻辑 — 子类必须实现。

        在此方法中调用 self.goto/click/fill 等快捷操作。
        返回值会被 run() 返回给调用方。
        """
        ...

    async def teardown(self) -> None:
        """
        脚本清理（可选覆盖）。

        无论 execute() 成功还是失败（ScriptAbort 除外），teardown 都会执行。
        适合做:
          - 资源释放
          - 最终截图
          - 结果记录
        """
        self.logger.info(f"[{self._name}] 执行完成。")

    async def run(self) -> Any:
        """
        完整生命周期入口。

        执行顺序: setup() → execute() → teardown()
        异常处理:
          - ScriptAbort: 正常中止，不视为错误
          - 其他异常: 记录错误日志后重新抛出

        Returns:
            execute() 的返回值
        """
        self.logger.info(f"{'='*40}")
        self.logger.info(f"  ▶ 开始执行: {self._name}")
        self.logger.info(f"{'='*40}")
        try:
            await self.setup()
            result = await self.execute()
            await self.teardown()
            return result
        except ScriptAbort:
            self.logger.info(f"[{self._name}] 脚本已中止")
        except Exception as e:
            self.logger.error(f"[{self._name}] 执行失败: {e}", exc_info=True)
            raise

    # ------------------------------------------------------------------
    # 常用操作快捷方法
    # 封装 HealingPage 的常用 API，减少子类中的样板代码
    # ------------------------------------------------------------------

    async def goto(self, url: str, **kwargs) -> None:
        """导航到 URL"""
        self.logger.info(f"导航到: {url}")
        await self.hp.goto(url, **kwargs)

    async def click(self, selector: str, description: str = "") -> None:
        """点击元素。description 用于日志记录"""
        desc = f" ({description})" if description else ""
        self.logger.info(f"点击: {selector}{desc}")
        await self.hp.click(selector, description or selector)

    async def fill(self, selector: str, value: str, description: str = "") -> None:
        """填写输入框。description 用于日志记录"""
        desc = f" ({description})" if description else ""
        self.logger.info(f"填写: {selector}{desc} = '{value}'")
        await self.hp.fill(selector, description or selector, value)

    async def wait(self, selector: str, timeout: Optional[int] = None, **kwargs) -> None:
        """等待元素出现"""
        await self.hp.wait_for_selector(selector, timeout=timeout, **kwargs)

    async def wait_for_load(self) -> None:
        """等待页面加载完成（networkidle 状态）"""
        await self.page.wait_for_load_state("networkidle")

    async def sleep(self, seconds: float) -> None:
        """等待指定秒数（用于操作间隔、动画等待等）"""
        await asyncio.sleep(seconds)

    async def screenshot(self, name: str = "") -> str:
        """截图并返回文件路径"""
        timestamp = __import__("datetime").datetime.now().strftime("%H%M%S")
        label = name or f"{self._name}_{timestamp}"
        return str(await self._browser_svc.screenshot(label))

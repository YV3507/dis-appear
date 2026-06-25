"""
浏览器服务 — 管理 Playwright 浏览器实例的生命周期

职责:
  - 启动/关闭浏览器
  - 创建页面上下文
  - 包装 HealingPage（自愈定位器）
  - 管理页面导航、Cookie、会话等
  - 集成 playwright-healer 的自愈引擎（三路径降级策略）

配置策略（_setup_healer 的三路径降级）:
  1. enable_ai_repair=true → 从项目 llm.* 配置构建 AI provider
  2. use_auto_config=true  → 读取环境变量（GROQ_API_KEY 等）自动配置
  3. 兜底 → 无 AI 的启发式 + DOM 模糊匹配

设计说明:
  - 实现 Initializable + Shutdownable 接口，通过 ServiceLocator 管理生命周期
  - Cookie 持久化使重启后不需要重新登录
  - 视图大小、区域等通过 ConfigCenter 配置，不硬编码

使用方式（通过 ServiceLocator）:
  svc = ServiceLocator()
  browser_svc = svc.get("browser")
  hp = browser_svc.healer_page
  await hp.goto("https://...")
"""

from __future__ import annotations

from typing import Optional

from core.config_center import ConfigCenter
from core.log_center import LogCenter
from core.service_locator import Initializable, Shutdownable


class BrowserService(Initializable, Shutdownable):
    """
    浏览器服务 - 管理 Playwright 浏览器实例的生命周期

    Attributes:
        browser: 原生 playwright Browser 对象
        context: 浏览器上下文（一组页面共享的会话状态、Cookie 等）
        page: 原生 playwright Page 对象
        healer_page: playwright-healer 包装的 HealingPage（自动修复定位失败）
    """

    def __init__(self):
        self._playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self.healer_page = None
        self._cookie_file = None  # 持久化 Cookie 文件路径

    async def init(self) -> None:
        """
        初始化浏览器。

        按顺序:
          1. 启动 Playwright 驱动
          2. 启动浏览器实例（headless/channel/slow_mo 来自配置）
          3. 创建浏览器上下文（viewport/locale）
          4. 恢复 Cookie（如有）
          5. 创建页面
          6. 包装自愈引擎
        """
        cfg = ConfigCenter()
        logger = LogCenter().get_logger(__name__)
        logger.info("正在启动浏览器...")

        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()

        launch_kwargs = {
            "headless": cfg.get_bool("browser.headless", False),
            "slow_mo": cfg.get_int("browser.slow_mo", 100),
        }
        channel = cfg.get("browser.channel")
        if channel:
            launch_kwargs["channel"] = channel

        self.browser = await self._playwright.chromium.launch(**launch_kwargs)

        # 创建浏览器上下文（独立的 Cookie/存储/会话）
        self.context = await self.browser.new_context(
            viewport=cfg.get_dict("browser.viewport", {"width": 1280, "height": 720}),
            locale=cfg.get("browser.locale", "zh-CN"),
        )

        # 如果有持久用户数据目录，尝试恢复 Cookie
        user_data_dir = cfg.get("browser.user_data_dir")
        if user_data_dir:
            from pathlib import Path
            self._cookie_file = Path(user_data_dir) / "cookies.json"
            await self._restore_cookies()

        self.page = await self.context.new_page()

        # 使用 playwright-healer 的自愈能力包装页面
        self.healer_page = await self._setup_healer(self.page, cfg)

        logger.info(f"浏览器已启动 (channel={channel or 'default'})")

    async def _setup_healer(self, page, cfg):
        """
        配置 playwright-healer 自愈引擎。

        三路径降级策略:
          1. enable_ai_repair=true → 从 llm.* 配置构建 AIProviderConfig
          2. use_auto_config=true   → 调用 auto_config()（读取 GROQ_API_KEY 等环境变量）
          3. 兜底 → 无 AI 的 HealerConfig（仅启发式 + DOM 模糊匹配）

        Returns:
            HealingPage 实例
        """
        from playwright_healer import HealingPage, HealerConfig, AIProviderConfig
        log = LogCenter().get_logger(__name__)

        # ---- 路径 1: 从项目配置构建 AI provider ----
        # 需要启用 AI 修复且 llm.* 配置完整
        if cfg.get_bool("healer.enable_ai_repair", False):
            provider_cfg = self._build_ai_provider(cfg)
            if provider_cfg:
                log.info("AI 修复已启用 (provider=%s, model=%s)",
                         provider_cfg.provider, provider_cfg.model)
                return HealingPage(page, HealerConfig(providers=[provider_cfg]))
            log.warning("enable_ai_repair=true 但 LLM 未配置，降级到无 AI 模式")

        # ---- 路径 2: auto_config（读取 GROQ_API_KEY 等环境变量） ----
        # playwright-healer 的 auto_config() 会尝试从标准环境变量自动配置
        if cfg.get_bool("healer.use_auto_config", True):
            try:
                from playwright_healer import auto_config
                return HealingPage(page, auto_config())
            except (ValueError, ImportError) as e:
                log.info("auto_config 不可用 (%s)，使用默认配置", e)

        # ---- 路径 3: 兜底 — 无 AI 的手动配置 ----
        # 只使用启发式（Level 1-4）和 DOM 模糊匹配，不需要 API 调用
        log.info("使用无 AI 的自愈配置 (启发式 + DOM 模糊匹配)")
        return HealingPage(page, HealerConfig(providers=[]))

    def _build_ai_provider(self, cfg):
        """
        从项目 ConfigCenter 的 llm.* 配置构建 AIProviderConfig。

        需要 llm.provider 和 llm.api_key 都配置，缺失任一则返回 None。
        (返回 None 时调用方会降级到路径 2 或 3)
        """
        provider = (cfg.get("llm.provider") or "").upper().strip()
        api_key = cfg.get("llm.api_key") or ""
        model = cfg.get("llm.model") or ""

        if not provider or not api_key:
            return None

        from playwright_healer import AIProviderConfig
        return AIProviderConfig(
            provider=provider,
            api_key=api_key,
            model=model,
            temperature=cfg.get_float("llm.temperature", 0.1),
            api_url=cfg.get("llm.base_url") or None,
        )

    async def shutdown(self) -> None:
        """
        关闭浏览器。

        关闭顺序:
          1. 持久化 Cookie（如需下次会话复用）
          2. 关闭浏览器
          3. 停止 Playwright 驱动
        """
        logger = LogCenter().get_logger(__name__)
        logger.info("正在关闭浏览器...")

        # 持久化 Cookie（下次启动可恢复登录态）
        if self.context and self._cookie_file:
            await self._save_cookies()

        if self.browser:
            await self.browser.close()
        if self._playwright:
            await self._playwright.stop()
        logger.info("浏览器已关闭")

    async def goto(self, url: str, **kwargs) -> None:
        """导航到 URL（快捷方法）"""
        await self.healer_page.goto(url, **kwargs)

    async def screenshot(self, name: str) -> str:
        """截取页面截图并返回文件路径"""
        from utils.helpers import save_screenshot
        path = await save_screenshot(self.page, name)
        return str(path)

    # ------------------------------------------------------------------
    # Cookie 管理
    # 支持保存/恢复浏览器 Cookie，实现登录态跨会话持久化
    # ------------------------------------------------------------------

    async def save_cookies(self, filepath: Optional[str] = None) -> None:
        """保存当前浏览器上下文的 Cookie 到 JSON 文件"""
        import json
        fp = filepath or self._cookie_file
        if not fp:
            return
        cookies = await self.context.cookies()
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(cookies, f, ensure_ascii=False, indent=2)
        LogCenter().get_logger(__name__).info(f"Cookie 已保存: {fp}")

    async def restore_cookies(self, filepath: Optional[str] = None) -> bool:
        """
        从 JSON 文件恢复 Cookie 到浏览器上下文。
        文件不存在或读取失败时返回 False。
        """
        import json
        from pathlib import Path
        fp = Path(filepath) if filepath else self._cookie_file
        if not fp or not fp.exists():
            return False
        with open(fp, "r", encoding="utf-8") as f:
            cookies = json.load(f)
        await self.context.add_cookies(cookies)
        LogCenter().get_logger(__name__).info(f"Cookie 已恢复: {fp} (共 {len(cookies)} 条)")
        return True

    async def _save_cookies(self) -> None:
        """shutdown 时的安全保存（吞掉异常不阻止关闭流程）"""
        try:
            await self.save_cookies()
        except Exception as e:
            LogCenter().get_logger(__name__).warning(f"Cookie 持久化失败: {e}")

    async def _restore_cookies(self) -> None:
        """初始化时的安全恢复"""
        try:
            await self.restore_cookies()
        except Exception as e:
            LogCenter().get_logger(__name__).debug(f"Cookie 恢复跳过: {e}")

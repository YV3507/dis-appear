"""
BrowserService 测试

所有测试均使用 mock，不启动真实浏览器。
覆盖:
  - 初始化流程（playwright/chromium launch）
  - 关闭流程
  - Cookie 持久化（保存/恢复）
  - goto / screenshot 快捷方法
  - HealingPage 包装逻辑
"""

import json
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from core.config_center import ConfigCenter


# ======================================================================
# 初始化和关闭
# ======================================================================

class TestInitAndShutdown:
    """浏览器初始化和关闭流程"""

    @pytest.fixture(autouse=True)
    def setup_config(self):
        cfg = ConfigCenter()
        cfg.load_defaults({
            "browser": {"headless": False, "channel": "msedge", "slow_mo": 100,
                        "viewport": {"width": 1280, "height": 720}, "locale": "zh-CN"},
            "healer": {"use_auto_config": True},
        })

    async def test_init_launches_browser(self, mocker):
        """验证 init() 调用 playwright.chromium.launch"""
        # Mock playwright-healer 避免需要 API key
        mocker.patch("playwright_healer.HealingPage")
        mocker.patch("playwright_healer.auto_config", return_value=mocker.MagicMock())

        mock_playwright = mocker.AsyncMock()
        mock_browser = mocker.AsyncMock()
        mock_context = mocker.AsyncMock()
        mock_page = mocker.AsyncMock()

        mock_playwright.chromium.launch = mocker.AsyncMock(return_value=mock_browser)
        mock_browser.new_context = mocker.AsyncMock(return_value=mock_context)
        mock_context.new_page = mocker.AsyncMock(return_value=mock_page)

        mocker.patch("playwright.async_api.async_playwright",
                     return_value=mocker.AsyncMock(start=mocker.AsyncMock(return_value=mock_playwright)))

        from services.browser_service import BrowserService
        svc = BrowserService()
        await svc.init()

        mock_playwright.chromium.launch.assert_called_once_with(
            headless=False, slow_mo=100, channel="msedge",
        )
        assert svc.browser is mock_browser
        assert svc.page is mock_page
        assert svc.healer_page is not None

    async def test_shutdown_closes_browser(self, mocker):
        """验证 shutdown() 关闭浏览器"""
        mock_browser = mocker.AsyncMock()
        mock_playwright = mocker.AsyncMock()

        from services.browser_service import BrowserService
        svc = BrowserService()
        svc.browser = mock_browser
        svc._playwright = mock_playwright

        await svc.shutdown()

        mock_browser.close.assert_awaited_once()
        mock_playwright.stop.assert_awaited_once()

    async def test_init_without_channel(self, mocker):
        """channel 为 None 时 launch 不应传 channel"""
        mocker.patch("playwright_healer.HealingPage")
        mocker.patch("playwright_healer.auto_config", return_value=mocker.MagicMock())
        cfg = ConfigCenter()
        cfg.load_defaults({
            "browser": {"headless": True, "channel": None, "slow_mo": 0,
                        "viewport": {"width": 800, "height": 600}, "locale": "zh-CN"},
            "healer": {"use_auto_config": False},
        })

        mock_playwright = mocker.AsyncMock()
        mock_browser = mocker.AsyncMock()
        mock_playwright.chromium.launch = mocker.AsyncMock(return_value=mock_browser)
        mocker.patch("playwright.async_api.async_playwright",
                     return_value=mocker.AsyncMock(start=mocker.AsyncMock(return_value=mock_playwright)))

        from services.browser_service import BrowserService
        svc = BrowserService()
        await svc.init()

        mock_playwright.chromium.launch.assert_called_once_with(headless=True, slow_mo=0)
        assert svc.healer_page is not None
        # use_auto_config=False 时仍然使用 HealingPage 包装
        # （只是不使用 auto_config 自动配置）


# ======================================================================
# Cookie 管理
# ======================================================================

class TestCookieManagement:

    async def test_save_cookies(self, mocker, tmp_path):
        """保存 Cookie 到文件"""
        mock_context = mocker.AsyncMock()
        mock_context.cookies = mocker.AsyncMock(return_value=[
            {"name": "session", "value": "abc123"},
        ])

        from services.browser_service import BrowserService
        svc = BrowserService()
        svc.context = mock_context

        cookie_file = tmp_path / "cookies.json"
        await svc.save_cookies(str(cookie_file))

        assert cookie_file.exists()
        data = json.loads(cookie_file.read_text(encoding="utf-8"))
        assert data[0]["name"] == "session"

    async def test_restore_cookies(self, mocker, tmp_path):
        """从文件恢复 Cookie"""
        cookie_file = tmp_path / "cookies.json"
        cookie_file.write_text(json.dumps([{"name": "session", "value": "abc123"}]), encoding="utf-8")

        mock_context = mocker.AsyncMock()
        mock_context.add_cookies = mocker.AsyncMock()

        from services.browser_service import BrowserService
        svc = BrowserService()
        svc.context = mock_context

        result = await svc.restore_cookies(str(cookie_file))
        assert result is True
        mock_context.add_cookies.assert_awaited_once()

    async def test_restore_cookies_file_not_found(self):
        """文件不存在时返回 False"""
        from services.browser_service import BrowserService
        svc = BrowserService()

        result = await svc.restore_cookies("/nonexistent/cookies.json")
        assert result is False

    async def test_save_cookies_no_filepath(self, mocker):
        """save_cookies 无 filepath 且 _cookie_file 为 None 时静默跳过"""
        from services.browser_service import BrowserService
        svc = BrowserService()
        await svc.save_cookies()  # 不应抛异常


# ======================================================================
# 自愈引擎配置（AI 修复模式）
# ======================================================================

class TestHealerSetup:
    """_setup_healer 和 _build_ai_provider 测试"""

    @pytest.fixture(autouse=True)
    def setup_basic_config(self):
        cfg = ConfigCenter()
        cfg.load_defaults({
            "browser": {"headless": False, "channel": "msedge", "slow_mo": 100,
                        "viewport": {"width": 1280, "height": 720}, "locale": "zh-CN"},
            "healer": {"use_auto_config": True, "enable_ai_repair": False},
            "llm": {"provider": "groq", "api_key": "", "model": "test-model",
                    "temperature": 0.1, "base_url": ""},
        })

    # ------------------------------------------------------------------
    # _build_ai_provider
    # ------------------------------------------------------------------

    def test_build_ai_provider_valid(self):
        """完整的 llm 配置返回 AIProviderConfig"""
        cfg = ConfigCenter()
        cfg.load_defaults({
            "llm": {"provider": "groq", "api_key": "sk-test", "model": "llama-3",
                    "temperature": 0.1, "base_url": ""},
        })

        from services.browser_service import BrowserService
        svc = BrowserService()
        result = svc._build_ai_provider(cfg)
        assert result is not None
        assert result.provider == "GROQ"
        assert result.api_key == "sk-test"
        assert result.model == "llama-3"

    def test_build_ai_provider_missing_api_key(self):
        """缺少 api_key 时返回 None"""
        cfg = ConfigCenter()
        cfg.load_defaults({
            "llm": {"provider": "groq", "api_key": "", "model": "llama-3"},
        })

        from services.browser_service import BrowserService
        svc = BrowserService()
        result = svc._build_ai_provider(cfg)
        assert result is None

    def test_build_ai_provider_missing_provider(self):
        """缺少 provider 时返回 None"""
        cfg = ConfigCenter()
        cfg.load_defaults({
            "llm": {"provider": "", "api_key": "sk-test", "model": "llama-3"},
        })

        from services.browser_service import BrowserService
        svc = BrowserService()
        result = svc._build_ai_provider(cfg)
        assert result is None

    def test_build_ai_provider_lowercase_provider(self):
        """小写 provider 名自动转为大写"""
        cfg = ConfigCenter()
        cfg.load_defaults({
            "llm": {"provider": "deepseek", "api_key": "sk-ds", "model": "deepseek-chat"},
        })

        from services.browser_service import BrowserService
        svc = BrowserService()
        result = svc._build_ai_provider(cfg)
        assert result.provider == "DEEPSEEK"

    # ------------------------------------------------------------------
    # _setup_healer
    # ------------------------------------------------------------------

    async def test_setup_healer_ai_repair_enabled(self, mocker):
        """enable_ai_repair=true + 有效 llm 配置 → HealerConfig 含 providers"""
        mocker.patch("playwright_healer.HealingPage")
        cfg = ConfigCenter()
        cfg.load_defaults({
            "healer": {"use_auto_config": False, "enable_ai_repair": True},
            "llm": {"provider": "openai", "api_key": "sk-valid", "model": "gpt-4o",
                    "temperature": 0.1, "base_url": ""},
        })

        mock_page = mocker.AsyncMock()
        from services.browser_service import BrowserService
        svc = BrowserService()
        result = await svc._setup_healer(mock_page, cfg)

        from playwright_healer import HealingPage
        HealingPage.assert_called_once()
        # 验证 HealerConfig 包含了 provider
        call_args = HealingPage.call_args[0]
        healer_cfg = call_args[1]
        assert len(healer_cfg.providers) == 1
        assert healer_cfg.providers[0].provider == "OPENAI"
        assert healer_cfg.providers[0].api_key == "sk-valid"

    async def test_setup_healer_ai_repair_no_key_fallback(self, mocker):
        """enable_ai_repair=true 但无 api_key → 降级到 auto_config"""
        mocker.patch("playwright_healer.HealingPage")
        mocker.patch("playwright_healer.auto_config", return_value=mocker.MagicMock())
        cfg = ConfigCenter()
        cfg.load_defaults({
            "healer": {"use_auto_config": True, "enable_ai_repair": True},
            "llm": {"provider": "groq", "api_key": "", "model": ""},
        })

        mock_page = mocker.AsyncMock()
        from services.browser_service import BrowserService
        svc = BrowserService()
        result = await svc._setup_healer(mock_page, cfg)

        from playwright_healer import HealingPage
        # auto_config 被调用（兜底路径）
        from playwright_healer import auto_config
        auto_config.assert_called_once()

    async def test_setup_healer_auto_config_fallback(self, mocker):
        """auto_config 不可用时降级到默认无 AI 配置"""
        mocker.patch("playwright_healer.HealingPage")
        mocker.patch("playwright_healer.auto_config", side_effect=ValueError("No AI provider"))
        cfg = ConfigCenter()
        cfg.load_defaults({
            "healer": {"use_auto_config": True, "enable_ai_repair": False},
            "llm": {"provider": "", "api_key": ""},
        })

        mock_page = mocker.AsyncMock()
        from services.browser_service import BrowserService
        svc = BrowserService()
        result = await svc._setup_healer(mock_page, cfg)

        from playwright_healer import HealingPage
        HealingPage.assert_called_once()
        call_args = HealingPage.call_args[0]
        healer_cfg = call_args[1]
        assert len(healer_cfg.providers) == 0  # 无 AI provider

    async def test_setup_healer_manual_no_ai(self, mocker):
        """use_auto_config=false + enable_ai_repair=false → 默认无 AI 配置"""
        mocker.patch("playwright_healer.HealingPage")
        cfg = ConfigCenter()
        cfg.load_defaults({
            "healer": {"use_auto_config": False, "enable_ai_repair": False},
            "llm": {"provider": "", "api_key": ""},
        })

        mock_page = mocker.AsyncMock()
        from services.browser_service import BrowserService
        svc = BrowserService()
        result = await svc._setup_healer(mock_page, cfg)

        from playwright_healer import HealingPage
        HealingPage.assert_called_once()
        call_args = HealingPage.call_args[0]
        healer_cfg = call_args[1]
        assert len(healer_cfg.providers) == 0

    async def test_setup_healer_env_auto_config_success(self, mocker):
        """use_auto_config=true 且 auto_config 成功 → 使用 auto_config 结果"""
        mock_auto_cfg = mocker.MagicMock()
        mocker.patch("playwright_healer.HealingPage")
        mocker.patch("playwright_healer.auto_config", return_value=mock_auto_cfg)
        cfg = ConfigCenter()
        cfg.load_defaults({
            "healer": {"use_auto_config": True, "enable_ai_repair": False},
            "llm": {"provider": "", "api_key": ""},
        })

        mock_page = mocker.AsyncMock()
        from services.browser_service import BrowserService
        svc = BrowserService()
        result = await svc._setup_healer(mock_page, cfg)

        from playwright_healer import HealingPage
        HealingPage.assert_called_once_with(mock_page, mock_auto_cfg)


# ======================================================================
# 快捷方法
# ======================================================================

class TestShortcuts:

    async def test_goto(self, mocker):
        mock_hp = mocker.AsyncMock()

        from services.browser_service import BrowserService
        svc = BrowserService()
        svc.healer_page = mock_hp

        await svc.goto("https://example.com")
        mock_hp.goto.assert_awaited_once_with("https://example.com")

    async def test_screenshot(self, mocker):
        mock_page = mocker.AsyncMock()

        from services.browser_service import BrowserService
        svc = BrowserService()
        svc.page = mock_page

        result = await svc.screenshot("test_shot")
        mock_page.screenshot.assert_awaited_once()
        assert "test_shot" in result

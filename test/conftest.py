"""
pytest 共享 fixtures

核心职责:
  1. 测试前重置所有单例（ConfigCenter, LogCenter, ServiceLocator）
  2. 提供通用的 mock 浏览器服务 fixture
  3. 提供临时目录 fixture

测试隔离策略:
  - 每个测试用例自动重置单例（autouse fixture），测试间互不干扰
  - mock_browser_service 提供完整的 mock 浏览器环境
  - temp_dir 和 temp_config_dir 提供隔离的文件系统

设计原则:
  - 纯函数测试无需 mock（如 helpers.py 中的文件名生成函数）
  - 依赖外部资源（浏览器、文件系统）的测试使用 mock 而非真实资源
  - conftest.py 是 pytest 自动发现的配置文件，fixtures 自动对所有测试文件可用
"""

import pytest
from pytest_mock import MockerFixture


# ======================================================================
# 自动重置单例
# ======================================================================

@pytest.fixture(autouse=True)
def reset_singletons():
    """
    每个测试用例前自动重置所有单例。

    确保测试间隔离，互不干扰。
    测试结束后也重置一次以防泄漏。
    """
    from core.config_center import ConfigCenter
    from core.log_center import LogCenter
    from core.service_locator import ServiceLocator

    ConfigCenter._reset_singleton()
    LogCenter._reset_singleton()
    ServiceLocator._reset_singleton()

    yield

    # 测试结束后再清理一次（防止 fixture 中创建的状态泄漏）
    ConfigCenter._reset_singleton()
    LogCenter._reset_singleton()
    ServiceLocator._reset_singleton()


# ======================================================================
# Mock 浏览器服务
# ======================================================================

@pytest.fixture
def mock_browser_service(mocker: MockerFixture):
    """
    创建完全 mock 的 BrowserService 实例。

    所有浏览器相关调用都被 AsyncMock 替换，无需真实浏览器。
    模拟的方法:
      - healer_page.goto / click / fill / wait_for_selector
      - page.wait_for_load_state
      - screenshot

    用法:
      async def test_something(mock_browser_service):
          svc = ServiceLocator()
          svc.register_instance("browser", mock_browser_service)
          script = MyScript()
          result = await script.run()
    """
    svc = mocker.MagicMock()
    svc.healer_page = mocker.AsyncMock()
    svc.page = mocker.AsyncMock()
    svc.browser = mocker.MagicMock()
    svc.context = mocker.AsyncMock()

    # mock 常用方法
    svc.healer_page.goto = mocker.AsyncMock()
    svc.healer_page.click = mocker.AsyncMock()
    svc.healer_page.fill = mocker.AsyncMock()
    svc.healer_page.wait_for_selector = mocker.AsyncMock()
    svc.page.wait_for_load_state = mocker.AsyncMock()
    svc.screenshot = mocker.AsyncMock(return_value="mock_screenshot.png")

    return svc


@pytest.fixture
def mock_logger(mocker: MockerFixture):
    """mock 日志记录器（用于验证日志调用）"""
    return mocker.MagicMock()


# ======================================================================
# 临时目录 fixture
# ======================================================================

@pytest.fixture
def temp_dir(tmp_path) -> str:
    """
    临时目录路径（字符串形式）。

    使用 pytest 的 tmp_path fixture，自动创建和清理。
    适合需要写入文件的测试。
    """
    d = tmp_path / "disappear_test"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


@pytest.fixture
def temp_config_dir(tmp_path) -> str:
    """
    存放测试配置文件的临时目录。
    适合需要加载自定义配置文件的测试场景。
    """
    d = tmp_path / "config"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)

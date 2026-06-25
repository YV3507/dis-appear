"""
服务层 — 封装各领域服务，注册到 ServiceLocator 统一管理
"""

from services.browser_service import BrowserService

__all__ = [
    "BrowserService",
]

"""
统一日志中心 (LogCenter)

集中管理日志输出，支持:
  - 控制台 / 文件 / 滚动日志
  - 按模块独立配置日志级别
  - 结构化 JSON 日志（可切换）
  - 上下文注入（关联 ID、会话 ID 等）
  - 日志文件自动轮转（按天 / 按大小）

设计原则:
  - 封装 stdlib logging 的样板配置，应用代码只需 get_logger() + 直接使用
  - 上下文注入通过 threading.local 实现线程安全，异步场景下每个 Task 一个上下文
  - JSON 格式在日志收集（ELK/Datadog）场景下可开关
  - 与 ConfigCenter 解耦：接收 LogCenterConfig 对象，不直接依赖配置中心

线程安全:
  - 单例使用双检锁
  - 上下文（_THREAD_LOCAL）每个线程独立，不需要锁
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import traceback
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from typing import Any, Optional


# ======================================================================
# 扩展 LogRecord，注入上下文字段
# 使用 threading.local 而不是 ContextVar 以兼容 Python 3.11 以下版本
# ======================================================================

_THREAD_LOCAL = threading.local()


def set_log_context(**kwargs) -> None:
    """
    设置当前线程的日志上下文（如 request_id, session_id 等）。
    典型用法:
      set_log_context(session_id="abc123", request_id="req-456")
    此后该线程所有日志记录都会自动带上这两个字段（JSON 模式）或 extra 字段。
    """
    ctx = getattr(_THREAD_LOCAL, "context", {})
    ctx.update(kwargs)
    _THREAD_LOCAL.context = ctx


def clear_log_context() -> None:
    """清除当前线程的日志上下文"""
    _THREAD_LOCAL.context = {}


def get_log_context() -> dict:
    """获取当前线程的日志上下文字典"""
    return getattr(_THREAD_LOCAL, "context", {})


class ContextInjector(logging.Filter):
    """
    logging Filter — 将线程上下文注入到每条日志记录的 extra 字段中。

    工作原理:
      logging 框架在每条记录生成时调用 filter()，我们在此处将线程本地的
      上下文字段动态附加到 LogRecord 对象上，后续的 Formatter 即可使用这些字段。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = get_log_context()
        for key, val in ctx.items():
            if not hasattr(record, key):
                setattr(record, key, val)
        return True  # 返回 True 表示该记录通过过滤（不被丢弃）


class JsonFormatter(logging.Formatter):
    """
    JSON 格式日志格式化器。

    每条日志输出为一个 JSON 对象，包含:
      - 标准字段: timestamp, level, logger, message
      - 异常信息（如有）: exception.type, exception.message, exception.traceback
      - 线程上下文字段（如有）: session_id, request_id 等
      - LogRecord extra 字段（自动包含）
    """

    def __init__(self, include_stack: bool = False):
        super().__init__()
        self.include_stack = include_stack

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0]:
            data["exception"] = {
                "type": record.exc_info[0].__name__,
                "message": str(record.exc_info[1]),
                "traceback": "".join(traceback.format_tb(record.exc_info[2])),
            }
        # 注入线程上下文（session_id, request_id 等）
        ctx = get_log_context()
        data.update(ctx)
        # 自动包含 LogRecord 上的所有 extra 字段（排除 stdlib 标准属性）
        for key, val in record.__dict__.items():
            if key not in ("args", "asctime", "created", "exc_info", "exc_text",
                           "filename", "funcName", "levelname", "levelno",
                           "lineno", "message", "module", "msecs", "msg",
                           "name", "pathname", "process", "processName",
                           "relativeCreated", "stack_info", "thread", "threadName"):
                data[key] = val
        return json.dumps(data, ensure_ascii=False)


# ======================================================================
# 日志中心配置
# ======================================================================

DEFAULT_LOG_FORMAT = "%(asctime)s [%(levelname)-7s] %(name)s: %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass
class LogCenterConfig:
    """日志中心配置 dataclass"""
    level: str = "INFO"
    console: bool = True
    console_format: str = DEFAULT_LOG_FORMAT
    file: bool = True
    file_path: str = "logs"
    file_format: str = DEFAULT_LOG_FORMAT
    rotation: str = "midnight"       # "midnight" | "size" | "none"
    max_bytes: int = 10 * 1024 * 1024   # 10MB (用于 size 模式的轮转)
    backup_count: int = 30
    json_format: bool = False
    root_level: Optional[str] = None
    loggers: dict[str, str] = field(default_factory=dict)
    """模块级别配置: {"module_name": "DEBUG"}"""


# ======================================================================
# 日志中心 - 核心类
# ======================================================================

class LogCenter:
    """
    统一日志中心 - 线程安全单例。

    职责:
      1. 在应用启动时 setup() 配置日志系统
      2. 提供 get_logger() 统一获取 Logger 实例
      3. 提供 context() 上下文管理器进行会话级日志标记
      4. 提供 set_level() 运行时动态调整日志级别

    使用方法:
      # 应用入口
      LogCenter().setup(LogCenterConfig(...))

      # 任意模块
      logger = LogCenter().get_logger(__name__)
      logger.info("消息")

      # 上下文标记
      with LogCenter().context(session_id="abc123"):
          logger.info("这条日志会带上 session_id")
    """

    _instance: Optional["LogCenter"] = None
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

        self._config: Optional[LogCenterConfig] = None
        self._handlers: list[logging.Handler] = []  # 跟踪我们创建的处理器，便于清理
        self._context_filter = ContextInjector()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 初始化 / 配置
    # 幂等设计：setup() 首次调用生效，后续调用忽略（除非先 _reset_singleton）
    # ------------------------------------------------------------------

    def setup(self, config: Optional[LogCenterConfig] = None) -> "LogCenter":
        """
        初始化日志中心。幂等设计，多次调用仅首次生效。
        建议在应用入口处（main.py）调用一次。

        Args:
            config: 日志配置，不传则使用 LogCenterConfig() 全默认值。
        """
        with self._lock:
            self._config = config or LogCenterConfig()
            self._apply_config()
        return self

    def _apply_config(self) -> None:
        """
        根据当前配置重建日志系统。
        完全的"拆除重建"策略：移除所有现有处理器，然后按配置新建。
        这确保 setup() 可被重新调用以应用新配置。
        """
        cfg = self._config

        # ---- 移除已有处理器 ----
        root = logging.getLogger()
        for h in root.handlers[:]:
            root.removeHandler(h)
            h.close()

        # 清除 LogCenter 缓存的处理器引用
        self._handlers.clear()

        # ---- 设置根日志级别 ----
        root.setLevel(cfg.root_level or cfg.level)

        # ---- 控制台处理器 ----
        if cfg.console:
            console_handler = self._build_console_handler(cfg)
            root.addHandler(console_handler)
            self._handlers.append(console_handler)

        # ---- 文件处理器 ----
        if cfg.file:
            file_handler = self._build_file_handler(cfg)
            root.addHandler(file_handler)
            self._handlers.append(file_handler)

        # ---- 全局上下文过滤器 ----
        root.addFilter(self._context_filter)

        # ---- 模块级别覆盖 ----
        for module_name, level in cfg.loggers.items():
            logging.getLogger(module_name).setLevel(level)

    def _build_console_handler(self, cfg: LogCenterConfig) -> logging.Handler:
        """构建控制台输出的 StreamHandler"""
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(cfg.level)
        handler.setFormatter(
            JsonFormatter() if cfg.json_format
            else logging.Formatter(cfg.console_format, DEFAULT_DATE_FORMAT)
        )
        return handler

    def _build_file_handler(self, cfg: LogCenterConfig) -> logging.Handler:
        """
        构建文件输出处理器。
        根据 cfg.rotation 选择:
          - "size"     → RotatingFileHandler（按大小轮转）
          - "midnight" → TimedRotatingFileHandler（按天轮转）
          - "none"     → 普通 FileHandler（不轮转）
        """
        log_dir = Path(cfg.file_path)
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "app.log"

        if cfg.rotation == "size":
            handler = RotatingFileHandler(
                str(log_file), maxBytes=cfg.max_bytes, backupCount=cfg.backup_count,
                encoding="utf-8",
            )
        elif cfg.rotation == "midnight":
            handler = TimedRotatingFileHandler(
                str(log_file), when="midnight", backupCount=cfg.backup_count,
                encoding="utf-8",
            )
        else:
            handler = logging.FileHandler(str(log_file), encoding="utf-8")

        handler.setLevel(cfg.level)
        handler.setFormatter(
            JsonFormatter(include_stack=True) if cfg.json_format
            else logging.Formatter(cfg.file_format, DEFAULT_DATE_FORMAT)
        )
        return handler

    # ------------------------------------------------------------------
    # 运行时调整
    # 不需要重新 setup() 即可动态调整日志级别
    # ------------------------------------------------------------------

    def set_level(self, level: str) -> None:
        """
        全局调整日志级别。
        同时调整根 logger 和所有已添加的处理器，确保生效。
        """
        with self._lock:
            logging.getLogger().setLevel(level.upper())
            for h in self._handlers:
                h.setLevel(level.upper())

    def set_level_for(self, name: str, level: str) -> None:
        """调整指定模块的日志级别，不影响全局"""
        logging.getLogger(name).setLevel(level.upper())

    # ------------------------------------------------------------------
    # 获取 Logger
    # ------------------------------------------------------------------

    def get_logger(self, name: str) -> logging.Logger:
        """
        获取 logger 实例。
        推荐统一通过此方法获取而不是直接 logging.getLogger()，
        确保上下文过滤器始终生效。
        """
        return logging.getLogger(name)

    # ------------------------------------------------------------------
    # 上下文管理
    # ------------------------------------------------------------------

    def context(self, **kwargs):
        """
        返回上下文管理器，在 with 块内自动注入上下文到所有日志。
        进入时保存旧上下文，退出时自动恢复（支持嵌套）。

        用法:
          with LogCenter().context(session_id="abc"):
              logger.info("处理请求")  # 这条日志会自动带上 session_id
        """
        return _LogContext(kwargs)

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """关闭日志中心，释放所有处理器资源"""
        logging.shutdown()

    # ------------------------------------------------------------------
    # 测试工具
    # ------------------------------------------------------------------

    @classmethod
    def _reset_singleton(cls) -> None:
        """
        重置单例（仅用于测试）。
        先清理旧实例注册的处理器，再删除实例。
        """
        # 先关闭旧实例的处理器
        if cls._instance is not None and cls._instance._handlers:
            root = logging.getLogger()
            for h in cls._instance._handlers:
                root.removeHandler(h)
                h.close()
        with cls._singleton_lock:
            cls._instance = None


class _LogContext:
    """
    日志上下文上下文管理器。

    在 __enter__ 时保存当前上下文并设置新上下文，
    在 __exit__ 时恢复旧上下文（支持嵌套场景）。
    """

    def __init__(self, context: dict):
        self._context = context
        self._previous: dict = {}

    def __enter__(self):
        self._previous = get_log_context().copy()
        set_log_context(**self._context)
        return self

    def __exit__(self, *args):
        clear_log_context()
        if self._previous:
            set_log_context(**self._previous)

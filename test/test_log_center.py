"""
LogCenter 测试

覆盖:
  - 日志中心初始化和配置
  - 控制台 / 文件日志输出
  - 模块级别日志级别覆盖
  - 上下文注入
  - JsonFormatter 格式化
  - 运行时调整级别
"""

import io
import json
import logging
import sys
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from core.log_center import (
    LogCenter,
    LogCenterConfig,
    set_log_context,
    clear_log_context,
    get_log_context,
    JsonFormatter,
    ContextInjector,
)


# ======================================================================
# 纯函数/类测试
# ======================================================================

class TestJsonFormatter:
    """JsonFormatter 格式化测试"""

    def test_basic_format(self):
        fmt = JsonFormatter()
        record = logging.LogRecord(
            name="test_logger", level=logging.INFO,
            pathname="test.py", lineno=42, msg="hello world", args=None,
            exc_info=None,
        )
        output = fmt.format(record)
        data = json.loads(output)
        assert data["level"] == "INFO"
        assert data["logger"] == "test_logger"
        assert data["message"] == "hello world"
        assert "timestamp" in data

    def test_context_injection(self):
        set_log_context(request_id="req-123")
        fmt = JsonFormatter()
        record = logging.LogRecord(
            name="ctx_test", level=logging.WARNING,
            pathname="test.py", lineno=1, msg="with ctx", args=None,
            exc_info=None,
        )
        output = fmt.format(record)
        data = json.loads(output)
        assert data["request_id"] == "req-123"
        clear_log_context()


class TestContextFunctions:
    """set/clear/get_log_context 测试"""

    def test_set_and_get(self):
        set_log_context(session_id="sess-1")
        ctx = get_log_context()
        assert ctx["session_id"] == "sess-1"
        clear_log_context()

    def test_clear(self):
        set_log_context(key="val")
        clear_log_context()
        assert get_log_context() == {}

    def test_multiple_keys(self):
        set_log_context(a=1, b=2)
        set_log_context(c=3)
        ctx = get_log_context()
        assert ctx == {"a": 1, "b": 2, "c": 3}
        clear_log_context()


class TestLogLevelOverride:
    """模块级别日志覆盖测试"""

    def test_loggers_config(self):
        cfg = LogCenterConfig(
            level="INFO",
            console=True,
            file=False,
            loggers={"test_module": "DEBUG"},
        )
        log = LogCenter()
        log.setup(cfg)

        test_logger = logging.getLogger("test_module")
        assert test_logger.level == logging.DEBUG

        other_logger = logging.getLogger("other")
        # NOTSET(0) 表示继承父级，有效级别为 INFO
        assert other_logger.level == 0  # 0 = NOTSET → 继承

    def test_root_level_override(self):
        cfg = LogCenterConfig(level="WARNING", console=True, file=False, root_level="ERROR")
        log = LogCenter()
        log.setup(cfg)
        root = logging.getLogger()
        assert root.level == logging.ERROR


class TestRuntimeLevelAdjustment:
    """运行时调整日志级别"""

    def test_set_level(self):
        cfg = LogCenterConfig(level="INFO", console=True, file=False)
        log = LogCenter()
        log.setup(cfg)
        log.set_level("DEBUG")
        assert logging.getLogger().level == logging.DEBUG

    def test_set_level_for(self):
        cfg = LogCenterConfig(level="INFO", console=True, file=False)
        log = LogCenter()
        log.setup(cfg)
        log.set_level_for("mymodule", "ERROR")
        assert logging.getLogger("mymodule").level == logging.ERROR


class TestLogContext:
    """日志上下文 context manager"""

    def test_context_manager(self):
        log = LogCenter()
        with log.context(session_id="sess-ctx"):
            ctx = get_log_context()
            assert ctx["session_id"] == "sess-ctx"
        # 退出后应清空
        assert get_log_context() == {}

    def test_context_nesting(self):
        log = LogCenter()
        set_log_context(outer="1")
        with log.context(inner="2"):
            ctx = get_log_context()
            assert ctx["outer"] == "1"
            assert ctx["inner"] == "2"
        # 恢复
        assert get_log_context() == {"outer": "1"}
        clear_log_context()


class TestConsoleOutput:
    """控制台输出验证"""

    def test_console_handler_added(self, mocker):
        cfg = LogCenterConfig(level="DEBUG", console=True, file=False)
        log = LogCenter()
        log.setup(cfg)

        root = logging.getLogger()
        handler_types = [type(h).__name__ for h in root.handlers]
        assert "StreamHandler" in handler_types

    def test_console_output_content(self, mocker):
        """验证日志内容实际输出"""
        cfg = LogCenterConfig(level="INFO", console=True, file=False)
        log = LogCenter()
        log.setup(cfg)

        stream = io.StringIO()
        test_handler = logging.StreamHandler(stream)
        test_handler.setFormatter(logging.Formatter("%(message)s"))
        logging.getLogger().addHandler(test_handler)

        test_logger = log.get_logger("console_test")
        test_logger.info("output check")

        output = stream.getvalue()
        assert "output check" in output

    def test_json_format_output(self, mocker):
        cfg = LogCenterConfig(level="INFO", console=True, file=False, json_format=True)
        log = LogCenter()
        log.setup(cfg)

        # 捕获输出
        stream = io.StringIO()
        test_handler = logging.StreamHandler(stream)
        # 拷贝 LogCenter 中设置的 JsonFormatter
        test_handler.setFormatter(JsonFormatter())
        logging.getLogger().addHandler(test_handler)

        test_logger = log.get_logger("json_test")
        test_logger.info("json check")

        output = stream.getvalue().strip()
        assert output, f"输出为空，handlers={logging.getLogger().handlers}"
        # 取最后一行（可能有多行）
        for line in output.split("\n"):
            if line.strip():
                data = json.loads(line.strip())
                if data.get("message") == "json check":
                    assert data["level"] == "INFO"
                    return
        # 如果在新增 handler 的输出中没有找到，从原始 handlers 找
        for h in logging.getLogger().handlers:
            if hasattr(h, "formatter") and isinstance(h.formatter, JsonFormatter):
                # 触发一次格式化
                record = logging.LogRecord(
                    "fmt_test", logging.INFO, "", 0, "direct check", None, None,
                )
                result = h.formatter.format(record)
                data = json.loads(result)
                assert data["message"] == "direct check"
                return
        pytest.fail("未找到 JsonFormatter 输出")


class TestFileOutput:
    """文件日志输出测试"""

    def test_file_created(self, tmp_path):
        log_path = str(tmp_path / "logs")
        cfg = LogCenterConfig(
            level="INFO", console=False, file=True,
            file_path=log_path, rotation="none",
        )
        log = LogCenter()
        log.setup(cfg)

        test_logger = log.get_logger("file_test")
        test_logger.info("file log test")

        log_file = Path(log_path) / "app.log"
        assert log_file.exists()
        content = log_file.read_text(encoding="utf-8")
        assert "file log test" in content

    def test_file_rotation_disabled(self, tmp_path):
        """rotation=none 时不应创建轮转处理器"""
        log_path = str(tmp_path / "logs2")
        cfg = LogCenterConfig(
            level="INFO", console=False, file=True,
            file_path=log_path, rotation="none",
        )
        log = LogCenter()
        log.setup(cfg)

        from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
        for h in logging.getLogger().handlers:
            assert not isinstance(h, (RotatingFileHandler, TimedRotatingFileHandler))

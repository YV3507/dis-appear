"""
ConfigCenter 测试

覆盖:
  - 纯函数：_coerce_value, _interpolate_env, _get_nested, _set_nested, _deep_merge
  - 生命周期：load_defaults → load_file → load_env 三级合并
  - 类型访问器：get_int, get_bool, get_float, get_list, get_dict
  - 异常路径：缺文件、未注册服务、require
"""

import json
import os
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from core.config_center import ConfigCenter


# ======================================================================
# 纯函数测试（无需实例化 ConfigCenter）
# ======================================================================

@pytest.mark.parametrize("value,expected", [
    ("true", True), ("TRUE", True), ("yes", True), ("on", True), ("y", True),
    ("false", False), ("FALSE", False), ("no", False), ("off", False), ("n", False),
    ("null", None), ("none", None),
    ("42", 42), ("-1", -1),
    ("3.14", 3.14),
    ("hello", "hello"), ("", ""),
])
def test_coerce_value(value, expected):
    assert ConfigCenter._coerce_value(value) == expected


def test_get_nested_simple():
    data = {"a": {"b": {"c": 42}}}
    assert ConfigCenter._get_nested(data, "a.b.c") == 42
    assert ConfigCenter._get_nested(data, "a.b") == {"c": 42}
    assert ConfigCenter._get_nested(data, "x") is None
    assert ConfigCenter._get_nested(data, "a.b.c.d") is None


def test_set_nested():
    data = {}
    ConfigCenter._set_nested(data, "browser.viewport.width", 1280)
    assert data == {"browser": {"viewport": {"width": 1280}}}

    ConfigCenter._set_nested(data, "browser.channel", "msedge")
    assert data["browser"]["channel"] == "msedge"


def test_deep_merge():
    base = {"a": 1, "b": {"c": 2, "d": 3}}
    override = {"b": {"c": 99, "e": 4}, "f": 5}
    ConfigCenter._deep_merge(base, override)
    assert base == {"a": 1, "b": {"c": 99, "d": 3, "e": 4}, "f": 5}


def test_interpolate_env(monkeypatch):
    monkeypatch.setenv("MY_VAL", "hello")
    data = {"key": "${MY_VAL}", "nested": {"inner": "${MY_VAL}"}}
    result = ConfigCenter._interpolate_env(data)
    assert result["key"] == "hello"
    assert result["nested"]["inner"] == "hello"


def test_interpolate_env_missing():
    """缺失的环境变量保留原样"""
    data = {"key": "${UNSET_VAR}"}
    result = ConfigCenter._interpolate_env(data)
    assert result["key"] == "${UNSET_VAR}"


# ======================================================================
# 集成测试
# ======================================================================

class TestConfigCenterLifecycle:
    """ConfigCenter 完整生命周期测试"""

    def test_defaults_only(self):
        cfg = ConfigCenter()
        cfg.load_defaults({"app": {"name": "test-app"}, "debug": True})
        assert cfg.get("app.name") == "test-app"
        assert cfg.get_bool("debug") is True

    def test_defaults_merged_with_file(self, tmp_path, mocker):
        """defaults < file"""
        cfg = ConfigCenter()
        cfg.load_defaults({"app": {"name": "default", "version": "1.0"}})

        yaml_file = tmp_path / "test.yaml"
        yaml_file.write_text("app:\n  name: from-file\n", encoding="utf-8")

        cfg.load_file(yaml_file)
        assert cfg.get("app.name") == "from-file"
        assert cfg.get("app.version") == "1.0"  # defaults 中未覆盖的保留

    def test_env_override(self, monkeypatch):
        """环境变量优先级最高（双下划线 → 点号路径）"""
        monkeypatch.setenv("DA_APP__NAME", "from-env")
        monkeypatch.setenv("DA_DEBUG", "true")

        cfg = ConfigCenter()
        cfg.load_defaults({"app": {"name": "default"}, "debug": False})
        cfg.load_env("DA_")

        assert cfg.get("app.name") == "from-env"
        assert cfg.get_bool("debug") is True

    def test_three_tier_merge(self, tmp_path, monkeypatch):
        """三级合并完整测试（双下划线 → 点号路径）"""
        monkeypatch.setenv("DA_BROWSER__TIMEOUT", "60000")

        cfg = ConfigCenter()
        cfg.load_defaults({
            "browser": {"headless": False, "timeout": 30000, "channel": "chromium"},
        })

        yaml_file = tmp_path / "browser.yaml"
        yaml_file.write_text("browser:\n  channel: msedge\n", encoding="utf-8")
        cfg.load_file(yaml_file)

        cfg.load_env("DA_")

        assert cfg.get_bool("browser.headless") is False  # 来自 defaults
        assert cfg.get("browser.channel") == "msedge"      # 来自 file
        assert cfg.get_int("browser.timeout") == 60000     # 来自 env


# ======================================================================
# 类型访问器
# ======================================================================

class TestConfigCenterAccessors:
    """类型安全访问器测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        self.cfg = ConfigCenter()
        self.cfg.load_defaults({
            "str_val": "hello",
            "int_val": "42",
            "float_val": "3.14",
            "bool_true": "true",
            "bool_false": "false",
            "list_val": [1, 2, 3],
            "dict_val": {"a": 1},
            "missing_key": None,
        })

    def test_get_int(self):
        assert self.cfg.get_int("int_val") == 42
        assert self.cfg.get_int("missing_key", 99) == 99
        assert self.cfg.get_int("str_val", 0) == 0  # 不能转

    def test_get_bool(self):
        assert self.cfg.get_bool("bool_true") is True
        assert self.cfg.get_bool("bool_false") is False
        assert self.cfg.get_bool("missing_key", True) is True

    def test_get_float(self):
        assert self.cfg.get_float("float_val") == 3.14

    def test_get_list(self):
        assert self.cfg.get_list("list_val") == [1, 2, 3]
        assert self.cfg.get_list("missing_key", []) == []

    def test_get_dict(self):
        assert self.cfg.get_dict("dict_val") == {"a": 1}

    def test_get_path(self):
        self.cfg._set_nested(self.cfg._data, "path_val", "/tmp/test")
        result = self.cfg.get_path("path_val")
        assert isinstance(result, Path)
        assert str(result) == "\\tmp\\test" or str(result) == "/tmp/test"

    def test_require_ok(self):
        assert self.cfg.require("str_val") == "hello"

    def test_require_missing(self):
        with pytest.raises(KeyError, match="missing_key"):
            self.cfg.require("missing_key")

    def test_all_property(self):
        all_cfg = self.cfg.all
        assert all_cfg["str_val"] == "hello"


# ======================================================================
# 异常路径
# ======================================================================

class TestConfigCenterErrors:

    def test_load_nonexistent_file(self):
        cfg = ConfigCenter()
        with pytest.raises(FileNotFoundError):
            cfg.load_file(Path("/nonexistent/config.yaml"))

    def test_load_unsupported_format(self, tmp_path):
        cfg = ConfigCenter()
        f = tmp_path / "bad.txt"
        f.write_text("hello")
        with pytest.raises(ValueError, match="不支持的格式"):
            cfg.load_file(f)

    def test_load_empty_yaml(self, tmp_path):
        cfg = ConfigCenter()
        f = tmp_path / "empty.yaml"
        f.write_text("", encoding="utf-8")
        cfg.load_file(f)  # 不应抛异常
        assert cfg.all == {}  # 空的 dict

    def test_load_dir_nonexistent(self, tmp_path):
        """不存在的目录应被创建而非报错"""
        cfg = ConfigCenter(config_dir=tmp_path / "new_dir")
        cfg.load_dir()
        assert (tmp_path / "new_dir").exists()


# ======================================================================
# 重载与订阅
# ======================================================================

def test_on_reload(tmp_path):
    cfg = ConfigCenter()
    cfg.load_defaults({"key": "original"})

    yaml_file = tmp_path / "test.yaml"
    yaml_file.write_text("key: updated\n", encoding="utf-8")
    cfg.load_file(yaml_file)

    callback_called = []

    def on_change(data):
        callback_called.append(data["key"])

    cfg.on_reload(on_change)

    # 修改文件后重载
    yaml_file.write_text("key: reloaded\n", encoding="utf-8")
    cfg.reload()

    assert len(callback_called) == 1
    assert callback_called[0] == "reloaded"
    assert cfg.get("key") == "reloaded"


def test_loaded_files_property(tmp_path):
    cfg = ConfigCenter()

    f1 = tmp_path / "a.yaml"
    f1.write_text("k: 1\n", encoding="utf-8")
    f2 = tmp_path / "b.json"
    f2.write_text('{"k": 2}\n', encoding="utf-8")

    cfg.load_file(f1)
    cfg.load_file(f2)

    assert len(cfg.loaded_files) == 2

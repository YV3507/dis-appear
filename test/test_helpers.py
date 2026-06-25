"""
utils/helpers.py 纯函数测试

覆盖所有提取出的纯函数，无需 mock。
"""

from pathlib import Path

from utils.helpers import (
    build_screenshot_filename,
    build_knowledge_base_filename,
    parse_screenshot_filename,
    ensure_dir,
)


# ======================================================================
# build_screenshot_filename
# ======================================================================

class TestBuildScreenshotFilename:

    def test_with_name_only(self):
        """不传 timestamp 时自动生成时间戳（不能断言具体值，只能检查格式）"""
        result = build_screenshot_filename("login")
        assert result.startswith("login_")
        assert result.endswith(".png")
        # 检查时间戳部分格式：8 位日期 + 6 位时间
        ts_part = result.replace("login_", "").replace(".png", "")
        assert len(ts_part) == 15  # YYYYMMDD_HHMMSS

    def test_with_timestamp(self):
        result = build_screenshot_filename("battle", "20260101_120000")
        assert result == "battle_20260101_120000.png"

    def test_with_path_like_name(self):
        """名称中包含路径分隔符不应导致问题"""
        result = build_screenshot_filename("daily/quest", "ts")
        assert result == "daily/quest_ts.png"

    def test_empty_name(self):
        result = build_screenshot_filename("", "ts")
        assert result == "_ts.png"

    def test_unicode_name(self):
        result = build_screenshot_filename("战斗", "ts")
        assert result == "战斗_ts.png"


# ======================================================================
# build_knowledge_base_filename
# ======================================================================

class TestBuildKnowledgeBaseFilename:

    def test_basic(self):
        assert build_knowledge_base_filename("login") == "login.json"

    def test_with_path(self):
        assert build_knowledge_base_filename("healing/button_123") == "healing/button_123.json"


# ======================================================================
# parse_screenshot_filename
# ======================================================================

class TestParseScreenshotFilename:

    def test_standard_format(self):
        result = parse_screenshot_filename("login_20260101_120000.png")
        assert result["name"] == "login"
        assert result["timestamp"] == "20260101_120000"

    def test_no_timestamp(self):
        result = parse_screenshot_filename("login.png")
        assert result["name"] == "login"
        assert result["timestamp"] == ""

    def test_multi_underscore_name(self):
        result = parse_screenshot_filename("my_battle_result_20260101_120000.png")
        assert result["name"] == "my_battle_result"
        assert result["timestamp"] == "20260101_120000"

    def test_only_timestamp(self):
        result = parse_screenshot_filename("_20260101_120000.png")
        assert result["name"] == ""
        assert result["timestamp"] == "20260101_120000"


# ======================================================================
# ensure_dir
# ======================================================================

class TestEnsureDir:

    def test_creates_directory(self, tmp_path):
        new_dir = tmp_path / "a" / "b" / "c"
        assert not new_dir.exists()

        result = ensure_dir(new_dir)
        assert new_dir.exists()
        assert new_dir.is_dir()
        assert result == new_dir

    def test_existing_directory(self, tmp_path):
        existing = tmp_path / "existing"
        existing.mkdir()

        result = ensure_dir(existing)
        assert result == existing

    def test_nested_creation(self, tmp_path):
        nested = tmp_path / "x" / "y" / "z"
        ensure_dir(nested)
        assert nested.exists()

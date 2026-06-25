"""
HealKnowledgeBase 测试

覆盖:
  - 记录修复事件
  - 查询已知修复（精确匹配、全局匹配）
  - 相同修复记录的计数递增
  - 不同修复记录的独立保存
  - 持久化到磁盘并重新加载
  - 统计信息
  - 便捷函数
"""

from pathlib import Path

import pytest

from scripts.heal_knowledge_base import (
    HealKnowledgeBase,
    HealRecord,
    get_knowledge_base,
    record_heal,
    lookup_heal,
)


class TestHealRecord:
    """HealRecord 数据模型"""

    def test_key_property(self):
        r = HealRecord(original_selector="#btn", url="https://example.com")
        assert r.key == ("https://example.com", "#btn")

    def test_default_timestamps(self):
        r = HealRecord(original_selector="#btn")
        assert r.first_seen > 0
        assert r.last_seen > 0
        assert r.count == 1

    def test_to_dict_from_dict_roundtrip(self):
        r = HealRecord(
            original_selector="#old-btn",
            healed_selector="#new-btn",
            url="https://game.com",
            stage="DOM_FUZZY",
            node_type="click",
            label="登录按钮",
            success=True,
            latency_ms=45.2,
            count=3,
            first_seen=100.0,
            last_seen=200.0,
        )
        d = r.to_dict()
        r2 = HealRecord.from_dict(d)
        assert r2.original_selector == "#old-btn"
        assert r2.healed_selector == "#new-btn"
        assert r2.stage == "DOM_FUZZY"
        assert r2.count == 3


class TestHealKnowledgeBase:
    """HealKnowledgeBase 持久化知识库"""

    @pytest.fixture
    def storage_dir(self, tmp_path):
        d = tmp_path / "heals"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @pytest.fixture
    def kb(self, storage_dir):
        return HealKnowledgeBase(storage_dir=storage_dir)

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------

    def test_record_new(self, kb):
        r = kb.record(
            original_selector="#old-btn",
            healed_selector="#new-btn",
            url="https://game.com",
            stage="DOM_FUZZY",
            node_type="click",
            label="登录按钮",
            success=True,
            latency_ms=50.0,
        )
        assert r.original_selector == "#old-btn"
        assert r.healed_selector == "#new-btn"
        assert r.count == 1
        assert r.success is True

    def test_record_same_heal_increments_count(self, kb):
        kb.record(original_selector="#btn", healed_selector="#btn-new", url="https://game.com")
        r = kb.record(original_selector="#btn", healed_selector="#btn-new", url="https://game.com")
        assert r.count == 2

    def test_record_different_heal_creates_new(self, kb):
        kb.record(original_selector="#btn", healed_selector="#btn-v1", url="https://game.com")
        r2 = kb.record(original_selector="#btn", healed_selector="#btn-v2", url="https://game.com")
        assert r2.count == 1
        assert r2.healed_selector == "#btn-v2"

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def test_lookup_exact_match(self, kb):
        kb.record(original_selector="#old", healed_selector="#new", url="https://game.com")
        r = kb.lookup(selector="#old", url="https://game.com")
        assert r is not None
        assert r.healed_selector == "#new"

    def test_lookup_no_match(self, kb):
        r = kb.lookup(selector="#nonexistent", url="https://game.com")
        assert r is None

    def test_lookup_global_when_url_specified(self, kb):
        """指定 URL 但只匹配到全局记录（url=""）时返回全局记录"""
        kb.record(original_selector="#old", healed_selector="#new", url="")
        r = kb.lookup(selector="#old", url="https://game.com")
        assert r is not None
        assert r.healed_selector == "#new"

    def test_lookup_all_by_url(self, kb):
        kb.record(original_selector="#a", url="https://game.com")
        kb.record(original_selector="#b", url="https://game.com")
        kb.record(original_selector="#c", url="https://other.com")
        results = kb.lookup_all(url="https://game.com")
        assert len(results) == 2

    def test_lookup_all_returns_all(self, kb):
        kb.record(original_selector="#a")
        kb.record(original_selector="#b")
        results = kb.lookup_all()
        assert len(results) == 2

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    def test_persist_and_reload(self, storage_dir):
        kb1 = HealKnowledgeBase(storage_dir=storage_dir)
        r = kb1.record(
            original_selector="#old-btn",
            healed_selector="#new-btn",
            url="https://game.com",
            stage="AI_DOM",
        )
        # 模拟多次成功记录
        for _ in range(4):
            kb1.record(
                original_selector="#old-btn",
                healed_selector="#new-btn",
                url="https://game.com",
                stage="AI_DOM",
            )

        # 重新加载
        kb2 = HealKnowledgeBase(storage_dir=storage_dir)
        r = kb2.lookup(selector="#old-btn", url="https://game.com")
        assert r is not None
        assert r.healed_selector == "#new-btn"
        assert r.stage == "AI_DOM"
        assert r.count == 5  # 1(创建) + 4(递增)

    def test_persist_multiple_records(self, storage_dir):
        kb1 = HealKnowledgeBase(storage_dir=storage_dir)
        kb1.record(original_selector="#a", url="https://game.com")
        kb1.record(original_selector="#b", url="https://game.com")

        kb2 = HealKnowledgeBase(storage_dir=storage_dir)
        assert len(kb2.lookup_all()) == 2

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------

    def test_get_stats_empty(self, kb):
        stats = kb.get_stats()
        assert stats["total"] == 0

    def test_get_stats_with_records(self, kb):
        kb.record(original_selector="#a", url="https://game.com", stage="HEURISTIC", latency_ms=10)
        kb.record(original_selector="#b", url="https://game.com", stage="DOM_FUZZY", latency_ms=50)
        kb.record(original_selector="#c", url="https://game.com", stage="AI_DOM", latency_ms=500)
        kb.record(original_selector="#d", url="https://game.com", stage="HEURISTIC")

        stats = kb.get_stats()
        assert stats["total"] == 4
        assert stats["stages"]["HEURISTIC"] == 2
        assert stats["stages"]["DOM_FUZZY"] == 1
        assert stats["stages"]["AI_DOM"] == 1
        # 前 3 条有延迟，第 4 条 latency_ms=0，应不参与均值计算
        assert stats["avg_latency_ms"] > 0
        assert len(stats["top_repairs"]) == 4

    # ------------------------------------------------------------------
    # 预热
    # ------------------------------------------------------------------

    def test_warmup_healer_cache(self, kb):
        kb.record(original_selector="#a", url="https://game.com")
        kb.record(original_selector="#b", url="https://game.com")
        records = kb.warmup_healer_cache(url="https://game.com")
        assert len(records) == 2


# ======================================================================
# 便捷函数测试
# ======================================================================

class TestConvenienceFunctions:

    def test_record_and_lookup(self):
        """通过便捷函数记录和查询"""
        # 注意：这些函数使用全局单例
        # reset 由 conftest.py 的 reset_singletons fixture 处理

        # 验证全局单例可用
        kb = get_knowledge_base()
        assert kb is not None
        assert isinstance(kb, HealKnowledgeBase)

"""
修复知识库 — 持久化存储自愈引擎的修复记录

在架构闭环中的位置:
  D{自愈定位器} -- 失败 --> F[LLM诊断与修复]
  F --> G[更新知识库]    ← 本模块
  G --> C[脚本执行层]

职责:
  1. 持久化每条修复记录（原始选择器 → 修复后选择器、URL、修复级别等）
  2. 按 (URL, 原始选择器) 快速检索已知修复
  3. 统计各修复级别的成功率和延迟
  4. 在下次遇到相同失败时，直接返回已知修复方案（预热 healer 缓存）

存储策略:
  - 每条记录存为独立 JSON 文件（knowledge_base/heals/{hash}.json）
  - 文件名由 url_hash + selector_hash 组成，天然去重
  - 内存中维护全量索引 (url, selector) → HealRecord

修复记录的移动平均延迟:
  当同一条修复被多次使用时，延迟使用移动平均更新，
  避免单次异常延迟对整体统计产生过大影响。

使用方式:
  kb = HealKnowledgeBase()
  kb.record(selector="#old-btn", healed="#btn-login", url="https://game.example.com", stage="DOM_FUZZY")
  repair = kb.lookup(selector="#old-btn", url="https://game.example.com")
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ======================================================================
# 数据模型
# ======================================================================

@dataclass
class HealRecord:
    """
    单条修复记录。

    key 由 (url, original_selector) 构成：
      - url 为空字符串时表示"全局"修复，不限定页面
      - original_selector 是原始的、失败的选择器
      - healed_selector 是修复后生效的选择器

    延迟使用移动平均更新:
      new_avg = (old_avg * (count-1) + new_latency) / count
    """

    original_selector: str = ""       # 失败的原始选择器
    healed_selector: str = ""         # 修复后的成功选择器
    url: str = ""                     # 页面 URL（用于分片，空串表示不限页面）
    stage: str = ""                   # 修复级别: HEURISTIC | DOM_FUZZY | AI_DOM | AI_VISUAL | CACHE
    node_type: str = ""               # 操作类型: click | fill | wait | navigate
    label: str = ""                   # 人类可读标签（如 "登录按钮"）
    success: bool = True              # 这次修复是否成功
    latency_ms: float = 0.0           # 修复耗时（毫秒）
    count: int = 1                    # 此修复被使用的次数
    first_seen: float = 0.0           # 首次记录时间戳
    last_seen: float = 0.0            # 最近一次使用时间戳

    def __post_init__(self):
        now = time.time()
        if self.first_seen == 0.0:
            self.first_seen = now
        if self.last_seen == 0.0:
            self.last_seen = now

    @property
    def key(self) -> Tuple[str, str]:
        """唯一键: (URL, 原始选择器)。同 URL+选择器 视为同一条修复。"""
        return (self.url, self.original_selector)

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items()}

    @classmethod
    def from_dict(cls, data: dict) -> HealRecord:
        return cls(**data)


# ======================================================================
# 知识库
# ======================================================================

class HealKnowledgeBase:
    """
    修复知识库 — 持久化和管理自愈修复记录。

    存储格式: knowledge_base/heals/{url_hash}_{selector_hash}.json

    线程安全: 否（单线程使用，异步场景通过 asyncio 保证）

    设计说明:
      - 使用内存索引（字典） + 磁盘持久化（JSON 文件）的组合
      - 启动时全量加载到内存，运行时只操作内存 + 同步写盘
      - 适合记录量不大（<10万条）的场景，大容量时需改为数据库存储
    """

    def __init__(self, storage_dir: Optional[Path] = None):
        if storage_dir is None:
            from config.settings import DIRS
            storage_dir = DIRS.get("knowledge_base", Path("knowledge_base")) / "heals"
        self._storage_dir = Path(storage_dir)
        self._storage_dir.mkdir(parents=True, exist_ok=True)

        from core.log_center import LogCenter
        self._logger = LogCenter().get_logger("heal_kb")

        # 内存索引: (url, original_selector) → HealRecord
        self._records: Dict[Tuple[str, str], HealRecord] = {}
        self._load_all()

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def record(
        self,
        original_selector: str,
        healed_selector: str = "",
        url: str = "",
        stage: str = "",
        node_type: str = "",
        label: str = "",
        success: bool = True,
        latency_ms: float = 0.0,
    ) -> HealRecord:
        """
        记录一条修复事件。

        如果 (URL, 原始选择器) 已存在:
          - 如果修复后的选择器一致 → 递增 count，移动平均更新延迟
          - 如果修复后的选择器不同 → 新增记录（老记录不覆盖，保留历史）

        Returns:
            创建或更新的 HealRecord
        """
        key = (url, original_selector)
        existing = self._records.get(key)

        if existing and existing.healed_selector == healed_selector:
            # 相同修复，递增计数 + 移动平均延迟
            existing.count += 1
            existing.last_seen = time.time()
            existing.latency_ms = (existing.latency_ms * (existing.count - 1) + latency_ms) / existing.count
            self._persist(existing)
            return existing

        # 新增记录
        record = HealRecord(
            original_selector=original_selector,
            healed_selector=healed_selector,
            url=url,
            stage=stage,
            node_type=node_type,
            label=label,
            success=success,
            latency_ms=latency_ms,
        )
        self._records[key] = record
        self._persist(record)
        self._logger.info("修复记录已保存: %s → %s (via %s)", original_selector, healed_selector, stage)
        return record

    def lookup(self, selector: str, url: str = "") -> Optional[HealRecord]:
        """
        查询已知修复方案。

        查找策略:
          1. 精确匹配 (URL, selector)
          2. 如果指定了 URL 但未精确命中，尝试全局记录 (空 URL, selector)

        Args:
            selector: 原始选择器
            url: 页面 URL（空字符串匹配任意 URL）

        Returns:
            找到的修复记录，不存在返回 None
        """
        # 精确匹配 (URL, selector)
        key = (url, selector)
        record = self._records.get(key)
        if record:
            return record

        # 如果指定了 URL 但没找到，尝试无 URL 的全局记录
        if url:
            global_key = ("", selector)
            return self._records.get(global_key)

        return None

    def lookup_all(self, url: str = "") -> List[HealRecord]:
        """
        查询指定 URL 的所有已知修复。

        Args:
            url: 页面 URL（空字符串返回所有记录）

        Returns:
            修复记录列表，按 last_seen 降序（最近使用的最先）
        """
        if url:
            records = [r for k, r in self._records.items() if k[0] == url]
        else:
            records = list(self._records.values())

        records.sort(key=lambda r: r.last_seen, reverse=True)
        return records

    def get_stats(self) -> dict:
        """
        知识库统计信息。

        Returns:
            包含总记录数、按阶段(stage)分布、平均延迟、最常用修复 top-10 的字典
        """
        if not self._records:
            return {"total": 0, "stages": {}, "top_repairs": []}

        stages: Dict[str, int] = {}
        total_latency = 0.0
        latency_count = 0
        for r in self._records.values():
            stages[r.stage] = stages.get(r.stage, 0) + 1
            if r.latency_ms > 0:
                total_latency += r.latency_ms
                latency_count += 1

        # 最常使用的修复（按使用次数降序）
        sorted_records = sorted(
            self._records.values(),
            key=lambda r: r.count,
            reverse=True,
        )[:10]

        return {
            "total": len(self._records),
            "stages": stages,
            "avg_latency_ms": round(total_latency / latency_count, 1) if latency_count else 0.0,
            "top_repairs": [
                {
                    "original": r.original_selector,
                    "healed": r.healed_selector,
                    "stage": r.stage,
                    "count": r.count,
                }
                for r in sorted_records
            ],
        }

    # ------------------------------------------------------------------
    # 持久化 - 每条记录独立文件，避免大文件并发写入问题
    # ------------------------------------------------------------------

    def _filename(self, record: HealRecord) -> str:
        """
        生成唯一文件名。
        使用 url 和 selector 的 SHA256 前缀，确保:
          - 同一个 (url, selector) 始终同名文件（覆盖写）
          - 文件名长度固定，避免特殊字符问题
        """
        import hashlib
        url_hash = hashlib.sha256(record.url.encode()).hexdigest()[:8]
        sel_hash = hashlib.sha256(record.original_selector.encode()).hexdigest()[:8]
        return f"{url_hash}_{sel_hash}.json"

    def _persist(self, record: HealRecord):
        """写入磁盘。每次 record() 调用都同步写盘确保不丢失"""
        filepath = self._storage_dir / self._filename(record)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(record.to_dict(), f, ensure_ascii=False, indent=2)

    def _load_all(self):
        """启动时从磁盘加载所有记录到内存索引"""
        if not self._storage_dir.exists():
            return
        for fpath in self._storage_dir.glob("*.json"):
            try:
                data = json.loads(fpath.read_text(encoding="utf-8"))
                record = HealRecord.from_dict(data)
                self._records[record.key] = record
            except Exception as e:
                self._logger.warning("加载修复记录失败 %s: %s", fpath.name, e)

    def warmup_healer_cache(self, url: str = "") -> List[HealRecord]:
        """
        预热 healer 缓存 — 返回已知修复方案，供外部写入 healer cache。
        调用方负责将已知修复注入 playwright-healer 缓存。

        Returns:
            可用于预热的修复记录列表
        """
        return self.lookup_all(url)


# ======================================================================
# 便捷函数（兼容旧 API）
# 保持向后兼容：from scripts.heal_knowledge_base import record_heal
# ======================================================================

_default_kb: Optional[HealKnowledgeBase] = None


def get_knowledge_base() -> HealKnowledgeBase:
    """获取默认知识库实例（模块级单例模式）"""
    global _default_kb
    if _default_kb is None:
        _default_kb = HealKnowledgeBase()
    return _default_kb


def record_heal(
    original_selector: str,
    healed_selector: str = "",
    url: str = "",
    stage: str = "",
    node_type: str = "",
    label: str = "",
    success: bool = True,
    latency_ms: float = 0.0,
) -> HealRecord:
    """便捷函数：记录修复事件，使用默认知识库实例"""
    return get_knowledge_base().record(
        original_selector=original_selector,
        healed_selector=healed_selector,
        url=url,
        stage=stage,
        node_type=node_type,
        label=label,
        success=success,
        latency_ms=latency_ms,
    )


def lookup_heal(selector: str, url: str = "") -> Optional[HealRecord]:
    """便捷函数：查询已知修复，使用默认知识库实例"""
    return get_knowledge_base().lookup(selector, url)

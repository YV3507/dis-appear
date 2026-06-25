"""
模式控制器 — 运行时状态机

管理系统的三种运行模式:
  - SCRIPT: 脚本驱动模式 — 执行预设脚本，AI 仅做辅助决策
  - AI: AI 驱动模式 — 由 AI 规划器自主生成并执行步骤
  - MANUAL: 人工介入模式 — 多次失败后暂停，等待人工处理

状态转换规则:
  SCRIPT ──(连续失败 N 次)──→ AI ──(连续失败 N 次)──→ MANUAL
  AI ──(连续成功 M 次)──→ SCRIPT
  MANUAL ──(人工确认)──→ SCRIPT
  AI ──(人工切换)──→ SCRIPT

设计目的:
  - 大多数时候在 SCRIPT 模式运行（高效、可预测）
  - 遇到脚本未覆盖的场景自动升维到 AI 模式（灵活）
  - AI 也解决不了时请求人工介入（安全兜底）
  - 问题解决后自动降级回 SCRIPT 模式（回到高效状态）

使用场景:
  脚本执行过程中，某个按钮的 CSS 类名变化导致点击失败。
  第一次失败 → SCRIPT 重试
  连续 3 次失败 → 自动切换到 AI 模式，让 AI 规划器处理
  AI 连续 3 次也失败 → 进入 MANUAL 模式，暂停等待人工处理
  人工确认修复后 → 回到 SCRIPT 模式继续执行
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional

from core.log_center import LogCenter


class RunMode(str, Enum):
    SCRIPT = "script"       # 脚本驱动模式（默认）
    AI = "ai"               # AI 驱动模式
    MANUAL = "manual"       # 人工介入模式


# ======================================================================
# 配置 - 默认阈值参数
# ======================================================================

# 默认连续失败阈值
DEFAULT_SCRIPT_FAIL_THRESHOLD = 3    # 脚本模式连续失败 3 次 → AI 模式
DEFAULT_AI_FAIL_THRESHOLD = 3        # AI 模式连续失败 3 次 → 人工模式
DEFAULT_SUCCESS_RESET = 2            # 连续成功 2 次 → 降级回脚本模式


# ======================================================================
# 模式控制器
# ======================================================================

@dataclass
class ModeTransition:
    """记录一次模式转换（用于审计和调试）"""
    from_mode: RunMode
    to_mode: RunMode
    reason: str
    timestamp: float = field(default_factory=time.time)


class ModeController:
    """
    运行时模式控制器 — 状态机。

    Args:
        on_mode_change: 模式切换时的回调（可用于通知、暂停、发警报等）
        script_fail_threshold: 脚本模式连续失败次数阈值（达到后升维到 AI）
        ai_fail_threshold: AI 模式连续失败次数阈值（达到后升维到 MANUAL）
        success_reset: 连续成功次数阈值（达到后从 MANUAL/AI 降级回 SCRIPT）

    用法:
        ctrl = ModeController()
        await ctrl.report_failure("元素未找到")
        if ctrl.mode == RunMode.AI:
            # 使用 AI 规划器
        elif ctrl.mode == RunMode.MANUAL:
            # 等待人工处理
    """

    def __init__(
        self,
        on_mode_change: Optional[Callable[[RunMode, RunMode, str], None]] = None,
        script_fail_threshold: int = DEFAULT_SCRIPT_FAIL_THRESHOLD,
        ai_fail_threshold: int = DEFAULT_AI_FAIL_THRESHOLD,
        success_reset: int = DEFAULT_SUCCESS_RESET,
    ):
        self._mode = RunMode.SCRIPT
        self._consecutive_failures = 0    # 连续失败计数（用于升维判定）
        self._consecutive_successes = 0   # 连续成功计数（用于降级判定）
        self._total_failures = 0
        self._total_successes = 0
        self._transitions: List[ModeTransition] = []

        self._script_fail_threshold = script_fail_threshold
        self._ai_fail_threshold = ai_fail_threshold
        self._success_reset = success_reset
        self._on_mode_change = on_mode_change
        self._logger = LogCenter().get_logger("mode_ctrl")

        self._logger.info("模式控制器初始化: SCRIPT (阈值: 失败%d→AI, 失败%d→人工, 成功%d→脚本)",
                         script_fail_threshold, ai_fail_threshold, success_reset)

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def mode(self) -> RunMode:
        return self._mode

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def consecutive_successes(self) -> int:
        return self._consecutive_successes

    @property
    def total_failures(self) -> int:
        return self._total_failures

    @property
    def total_successes(self) -> int:
        return self._total_successes

    @property
    def transitions(self) -> List[ModeTransition]:
        """所有模式转换记录（用于审计）"""
        return list(self._transitions)

    # ------------------------------------------------------------------
    # 事件上报
    # ------------------------------------------------------------------

    async def report_failure(self, reason: str = "") -> RunMode:
        """
        上报一次执行失败。

        根据当前模式和连续失败次数决定是否切换模式：
          - SCRIPT 模式连续失败 ≥ threshold → 升维到 AI
          - AI 模式连续失败 ≥ threshold → 升维到 MANUAL

        Returns:
            转换后的运行模式
        """
        self._consecutive_failures += 1
        self._consecutive_successes = 0
        self._total_failures += 1

        self._logger.info("失败上报 (#%d, 连续%d): %s",
                         self._total_failures, self._consecutive_failures, reason or "未知")

        if self._mode == RunMode.SCRIPT and self._consecutive_failures >= self._script_fail_threshold:
            await self._transition_to(RunMode.AI, f"脚本模式连续失败 {self._consecutive_failures} 次: {reason}")

        elif self._mode == RunMode.AI and self._consecutive_failures >= self._ai_fail_threshold:
            await self._transition_to(RunMode.MANUAL, f"AI 模式连续失败 {self._consecutive_failures} 次: {reason}")

        return self._mode

    async def report_success(self, reason: str = "") -> RunMode:
        """
        上报一次执行成功。

        连续成功达到阈值时从较高模式降级：
          - AI/MANUAL 模式连续成功 ≥ threshold → 降级回 SCRIPT

        Returns:
            转换后的运行模式
        """
        self._consecutive_successes += 1
        self._consecutive_failures = 0
        self._total_successes += 1

        if self._mode == RunMode.AI and self._consecutive_successes >= self._success_reset:
            await self._transition_to(RunMode.SCRIPT, f"AI 模式连续成功 {self._consecutive_successes} 次，降级回脚本模式")
        elif self._mode == RunMode.MANUAL and self._consecutive_successes >= self._success_reset:
            await self._transition_to(RunMode.SCRIPT, f"人工确认后连续成功 {self._consecutive_successes} 次，恢复脚本模式")

        return self._mode

    # ------------------------------------------------------------------
    # 模式控制
    # ------------------------------------------------------------------

    async def set_mode(self, mode: RunMode, reason: str = "手动切换") -> RunMode:
        """手动设置运行模式（会触发转换回调）"""
        if mode != self._mode:
            await self._transition_to(mode, reason)
        return self._mode

    async def reset(self):
        """重置状态到初始脚本模式（同时重置连续计数）"""
        if self._mode != RunMode.SCRIPT:
            await self._transition_to(RunMode.SCRIPT, "重置")
        self._consecutive_failures = 0
        self._consecutive_successes = 0

    # ------------------------------------------------------------------
    # 人工介入
    # ------------------------------------------------------------------

    @property
    def needs_human_intervention(self) -> bool:
        """是否需要人工介入（当前模式 == MANUAL）"""
        return self._mode == RunMode.MANUAL

    async def human_confirmed(self) -> RunMode:
        """
        人工确认问题已解决，切回脚本模式。
        通常在人工定位并修复问题（如更新选择器）后调用。
        """
        if self._mode == RunMode.MANUAL:
            self._consecutive_failures = 0
            await self._transition_to(RunMode.SCRIPT, "人工确认")
        return self._mode

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------

    def summary(self) -> dict:
        """当前状态摘要"""
        return {
            "mode": self._mode.value,
            "consecutive_failures": self._consecutive_failures,
            "consecutive_successes": self._consecutive_successes,
            "total_failures": self._total_failures,
            "total_successes": self._total_successes,
            "transitions_count": len(self._transitions),
        }

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    async def _transition_to(self, new_mode: RunMode, reason: str):
        """执行模式切换（记录转换、清零失败计数、触发回调）"""
        old_mode = self._mode
        self._mode = new_mode
        self._consecutive_failures = 0

        transition = ModeTransition(from_mode=old_mode, to_mode=new_mode, reason=reason)
        self._transitions.append(transition)

        self._logger.warning("模式转换: %s → %s (原因: %s)", old_mode.value, new_mode.value, reason)

        if self._on_mode_change:
            result = self._on_mode_change(old_mode, new_mode, reason)
            if hasattr(result, "__await__"):
                await result

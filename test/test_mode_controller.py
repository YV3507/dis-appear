"""
ModeController 测试

覆盖:
  - 初始模式为 SCRIPT
  - 连续失败达到阈值后切换模式
  - 连续成功达到阈值后降级
  - 手动设置模式
  - 人工介入和确认
  - 回调通知
  - 统计信息
"""

import pytest

from scripts.mode_controller import ModeController, RunMode, DEFAULT_SCRIPT_FAIL_THRESHOLD, DEFAULT_AI_FAIL_THRESHOLD


class TestModeController:
    """模式控制器状态机"""

    @pytest.fixture
    def ctrl(self):
        return ModeController(
            script_fail_threshold=2,
            ai_fail_threshold=2,
            success_reset=1,
        )

    # ------------------------------------------------------------------
    # 初始状态
    # ------------------------------------------------------------------

    def test_initial_mode_is_script(self, ctrl):
        assert ctrl.mode == RunMode.SCRIPT
        assert ctrl.needs_human_intervention is False

    def test_initial_counts(self, ctrl):
        s = ctrl.summary()
        assert s["consecutive_failures"] == 0
        assert s["consecutive_successes"] == 0
        assert s["total_failures"] == 0
        assert s["total_successes"] == 0

    # ------------------------------------------------------------------
    # 模式切换: 失败升维
    # ------------------------------------------------------------------

    async def test_script_to_ai_after_threshold_failures(self, ctrl):
        """0→1: 不足阈值，2: 达到阈值触发切换"""
        r1 = await ctrl.report_failure("错误1")
        assert r1 == RunMode.SCRIPT
        assert ctrl.mode == RunMode.SCRIPT

        r2 = await ctrl.report_failure("错误2")
        assert r2 == RunMode.AI
        assert ctrl.mode == RunMode.AI

    async def test_ai_to_manual_after_threshold_failures(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI

        r3 = await ctrl.report_failure("e3")  # AI模式下第一次
        assert r3 == RunMode.AI

        r4 = await ctrl.report_failure("e4")  # → MANUAL
        assert r4 == RunMode.MANUAL
        assert ctrl.needs_human_intervention is True

    # ------------------------------------------------------------------
    # 模式切换: 成功降维
    # ------------------------------------------------------------------

    async def test_ai_to_script_after_threshold_successes(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI

        r1 = await ctrl.report_success("修复成功")
        assert r1 == RunMode.SCRIPT  # success_reset=1, 立即降级
        assert ctrl.mode == RunMode.SCRIPT

    async def test_manual_to_script_after_threshold_successes(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI
        await ctrl.report_failure("e3")
        await ctrl.report_failure("e4")  # → MANUAL

        r1 = await ctrl.report_success("人工修复后成功")
        assert r1 == RunMode.SCRIPT
        assert ctrl.mode == RunMode.SCRIPT

    # ------------------------------------------------------------------
    # 连续失败重置
    # ------------------------------------------------------------------

    async def test_success_resets_consecutive_failures(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_success("ok")
        assert ctrl.consecutive_failures == 0
        assert ctrl.consecutive_successes == 1

    async def test_failure_resets_consecutive_successes(self, ctrl):
        await ctrl.report_success("ok1")
        await ctrl.report_success("ok2")
        assert ctrl.consecutive_successes == 2

        await ctrl.report_failure("e1")
        assert ctrl.consecutive_successes == 0

    # ------------------------------------------------------------------
    # 手动模式控制
    # ------------------------------------------------------------------

    async def test_set_mode(self, ctrl):
        await ctrl.set_mode(RunMode.AI, "手动切换")
        assert ctrl.mode == RunMode.AI

    async def test_set_mode_same_mode_no_transition(self, ctrl):
        await ctrl.set_mode(RunMode.SCRIPT, "不应切换")
        assert ctrl.mode == RunMode.SCRIPT

    async def test_human_confirmed(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI
        await ctrl.report_failure("e3")
        await ctrl.report_failure("e4")  # → MANUAL

        assert ctrl.needs_human_intervention is True
        r = await ctrl.human_confirmed()
        assert r == RunMode.SCRIPT
        assert ctrl.needs_human_intervention is False

    async def test_reset(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI
        assert ctrl.mode == RunMode.AI

        await ctrl.reset()
        assert ctrl.mode == RunMode.SCRIPT
        assert ctrl.consecutive_failures == 0
        assert ctrl.consecutive_successes == 0

    # ------------------------------------------------------------------
    # 回调通知
    # ------------------------------------------------------------------

    async def test_on_mode_change_callback(self):
        transitions = []

        async def on_change(old_mode, new_mode, reason):
            transitions.append((old_mode, new_mode, reason))

        ctrl = ModeController(
            script_fail_threshold=1,
            on_mode_change=on_change,
        )

        await ctrl.report_failure("测试失败")
        assert len(transitions) == 1
        assert transitions[0][0] == RunMode.SCRIPT
        assert transitions[0][1] == RunMode.AI

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------

    async def test_summary(self, ctrl):
        await ctrl.report_success("ok1")
        await ctrl.report_failure("e1")

        s = ctrl.summary()
        assert s["mode"] == "script"
        assert s["total_successes"] == 1
        assert s["total_failures"] == 1
        assert s["transitions_count"] == 0  # 未跨阈值，无切换

    async def test_transitions_recorded(self, ctrl):
        await ctrl.report_failure("e1")
        await ctrl.report_failure("e2")  # → AI

        assert len(ctrl.transitions) == 1
        t = ctrl.transitions[0]
        assert t.from_mode == RunMode.SCRIPT
        assert t.to_mode == RunMode.AI
        assert "失败" in t.reason

    # ------------------------------------------------------------------
    # 自定义阈值
    # ------------------------------------------------------------------

    async def test_custom_thresholds(self):
        ctrl = ModeController(
            script_fail_threshold=5,
            ai_fail_threshold=3,
            success_reset=3,
        )
        assert ctrl.mode == RunMode.SCRIPT

        # 4 次失败，仍为 SCRIPT
        for i in range(4):
            await ctrl.report_failure(f"e{i}")
        assert ctrl.mode == RunMode.SCRIPT

        # 第 5 次 → AI
        await ctrl.report_failure("e5")
        assert ctrl.mode == RunMode.AI

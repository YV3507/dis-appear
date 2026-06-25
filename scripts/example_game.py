"""
示例脚本 — 展示重复性网页操作自动化流程骨架

这是一个模板脚本，展示如何使用 BaseScript 编写网页自动化操作流程。
以游戏场景为例演示典型模式，实际使用时根据目标网页的 UI 替换选择器。

执行方式:
  uv run python main.py script=example_game
"""

from __future__ import annotations

from scripts.base_script import BaseScript, ScriptError


class ExampleGameScript(BaseScript):
    """
    示例脚本 — 以游戏场景演示重复性操作流程

    演示典型模式: 登录 → 进入任务 → 循环操作 → 领取结果
    """

    def __init__(self):
        super().__init__(script_name="示例脚本")
        # 目标网址 URL（需使用者替换）
        self.game_url = "https://example.com/game"
        self.battle_count = 0
        self.max_battles = 10

    async def setup(self):
        """脚本初始化"""
        self.logger.info("加载配置...")
        self.logger.info(f"目标网址: {self.game_url}")
        self.logger.info(f"预计循环次数: {self.max_battles}")

    async def execute(self):
        """★ 核心重复性操作逻辑"""

        # ---- 步骤 1: 登录 ----
        self.logger.info("--- 步骤 1/4: 登录 ---")
        await self.goto(self.game_url)

        # TODO: 替换为实际网页的选择器
        # await self.fill("#username", "your_account", "账号输入框")
        # await self.fill("#password", "your_password", "密码输入框")
        # await self.click("#login-btn", "登录按钮")
        # await self.wait_for_load()

        # ---- 步骤 2: 进入任务页面 ----
        self.logger.info("--- 步骤 2/4: 进入任务页面 ---")
        # await self.click(".task-entry", "任务入口")
        # await self.wait(".task-list", timeout=5000)
        # await self.click(".task-item:nth-child(1)", "第一个任务")
        # await self.wait_for_load()

        # ---- 步骤 3: 重复操作循环 ----
        self.logger.info("--- 步骤 3/4: 重复操作 ---")

        for i in range(1, self.max_battles + 1):
            self.logger.info(f"第 {i}/{self.max_battles} 次操作")

            # 点击开始
            # await self.click("#start-action", "开始操作按钮")

            # 等待操作完成（根据网页实现，可能需轮询检测）
            # await self.wait("#action-result", timeout=60000)

            # 领取结果
            # await self.click("#claim-result", "领取结果")

            self.battle_count = i

            # 操作间隔
            await self.sleep(0.5)

        # ---- 步骤 4: 汇总 ----
        self.logger.info("--- 步骤 4/4: 完成 ---")
        # await self.screenshot("操作完成")

    async def teardown(self):
        """脚本清理"""
        self.logger.info(f"完成次数: {self.battle_count}/{self.max_battles}")
        # await self.screenshot("最终结果")

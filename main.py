"""
网页重复性劳动自动化系统入口

架构:
  main()
    ├── LogCenter.setup()       ← 日志中心（从配置读取参数）
    ├── ServiceLocator.register ← 服务注册（BrowserService, LLMClient）
    ├── ServiceLocator.init_all ← 服务初始化（启动浏览器）
    ├── ScriptEngine.run()      ← 脚本执行（自动发现 + CLI 指定）
    └── ServiceLocator.shutdown ← 服务关闭（关闭浏览器、释放资源）

入口参数:
  script=xxx  — 指定执行哪个脚本（默认: example_game）
  --debug     — 开启调试模式（预留）

配置优先级:
  环境变量 DA_* > config/config.yaml > 代码默认值
  （CLI 参数仅用于选择脚本，不覆盖配置项）

设计说明:
  - 使用 asyncio.run(main()) 作为统一的异步入口
  - 所有生命周期管理通过 ServiceLocator 统一控制
  - 脚本通过 ScriptEngine 自动发现，新增脚本只需在 scripts/ 添加文件
  - 整个入口函数不需要 import 具体脚本类，保持松耦合
"""

from __future__ import annotations

import asyncio
import sys

from core.config_center import ConfigCenter
from core.log_center import LogCenter, LogCenterConfig
from core.service_locator import ServiceLocator
from scripts.script_engine import ScriptEngine


# ======================================================================
# 应用引导
# ======================================================================

def _parse_cli() -> dict:
    """
    解析命令行参数。

    支持的格式:
      - k=v:  "script=example_game"
      - --flag:  "--debug"

    Returns:
        {key: value} 字典
    """
    args = {}
    for arg in sys.argv[1:]:
        if "=" in arg:
            k, v = arg.split("=", 1)
            args[k.strip()] = v.strip()
        elif arg.startswith("--") and "=" not in arg:
            args[arg.lstrip("-")] = True
    return args


async def main():
    """应用主入口"""

    # ---- 0. 解析 CLI ----
    cli_args = _parse_cli()

    # ---- 1. 初始化配置中心 ----
    # import config.settings 时会自动触发 ConfigCenter 初始化（三级合并）
    from config.settings import cfg  # noqa: F401 — 触发 ConfigCenter 加载

    # ---- 2. 获取日志配置 ----
    log_cfg = ConfigCenter().get_dict("logging", {})

    # ---- 3. 初始化日志中心 ----
    LogCenter().setup(LogCenterConfig(
        level=log_cfg.get("level", "INFO"),
        console=log_cfg.get("console", True),
        console_format=log_cfg.get("console_format",
                                    "%(asctime)s [%(levelname)-7s] %(name)s: %(message)s"),
        file=log_cfg.get("file", True),
        file_path=log_cfg.get("file_path", "logs"),
        file_format=log_cfg.get("file_format",
                                 "%(asctime)s [%(levelname)-7s] %(name)s: %(message)s"),
        rotation=log_cfg.get("rotation", "midnight"),
        max_bytes=log_cfg.get("max_bytes", 10 * 1024 * 1024),
        backup_count=log_cfg.get("backup_count", 30),
        json_format=log_cfg.get("json_format", False),
        loggers=log_cfg.get("loggers", {}),
    ))

    logger = LogCenter().get_logger(__name__)
    cfg_center = ConfigCenter()
    logger.info("=" * 50)
    logger.info(f"  {cfg_center.get('app.name', 'dis-appear')} v{cfg_center.get('app.version', '0.2.1')}")
    logger.info(f"  配置: {cfg_center.loaded_files or '默认'}")
    logger.info("=" * 50)

    # ---- 4. 注册服务到 ServiceLocator ----
    svc = ServiceLocator()

    from services.browser_service import BrowserService
    svc.register("browser", BrowserService, singleton=True)

    from scripts.orchestration.ai_planner import LLMClient
    svc.register("llm_client", LLMClient, singleton=True)
    # 后续可注册更多: svc.register("knowledge_base", ...)

    # ---- 5. 初始化所有服务（启动浏览器、建立连接等） ----
    await svc.init_all()

    # ---- 6. 执行脚本 ----
    engine = ScriptEngine()

    # 自动发现 scripts/ 下所有脚本
    discovered = engine.discover("scripts")
    logger.info(f"可用脚本: {discovered}")

    # 确定要执行的脚本名: CLI 参数 > 配置文件 > 默认值
    script_name = cli_args.get("script") or cfg_center.get("script.default", "example_game")

    try:
        with LogCenter().context(session_id=cfg_center.get("app.name", "dis-appear")):
            await engine.run(script_name)
    except KeyError as e:
        logger.error(f"脚本不存在: {e}")
        logger.info(f"可用脚本: {engine.available_scripts}")
    except Exception as e:
        logger.error(f"执行异常: {e}", exc_info=True)

    # ---- 7. 优雅关闭 ----
    logger.info("正在关闭所有服务...")
    await svc.shutdown_all()
    logger.info("系统已安全退出。")


if __name__ == "__main__":
    asyncio.run(main())

"""
配置桥接模块 (settings → ConfigCenter)

设计说明:
  本模块是旧代码（from config.settings import XX）和新的 ConfigCenter
  之间的向后兼容桥接层。

  为什么不直接删除？
  项目早期阶段使用 settings.py 管理所有配置常量，后来迁移到 ConfigCenter
  统一管理。本模块保持导出旧接口，所有已存在的 import 无需修改。

加载逻辑:
  1. 首次 import 时自动触发 ConfigCenter 初始化
  2. 加载默认值 → 加载 YAML 文件 → 加载环境变量（三级合并）
  3. 导出 DIRS, PLAYWRIGHT_CONFIG, LLM_CONFIG 等旧接口字典
"""

from pathlib import Path
from core.config_center import ConfigCenter

# -------------------------------------------------------------------
# 确保 ConfigCenter 已初始化
# -------------------------------------------------------------------
_initialized = False


def _ensure_loaded():
    """
    首次调用时初始化 ConfigCenter。

    加载顺序（优先级递增）:
      1. 字典默认值（load_defaults）
      2. config 目录下的 .yaml/.json 文件（load_dir）
      3. DA_ 前缀环境变量（load_env）
    """
    global _initialized
    if _initialized:
        return
    _initialized = True

    cfg = ConfigCenter()

    # 默认配置（优先级最低，仅当无文件配置时生效）
    cfg.load_defaults({
        "app": {"name": "dis-appear", "version": "0.2.1"},
        "browser": {
            "headless": False,
            "channel": "msedge",
            "slow_mo": 100,
            "viewport": {"width": 1280, "height": 720},
            "timeout": 30000,
        },
        "logging": {
            "level": "INFO",
            "console": True,
            "file": True,
            "file_path": "logs",
            "rotation": "midnight",
            "backup_count": 30,
            "json_format": False,
        },
        "healer": {
            "use_auto_config": True,
        },
        "llm": {
            "provider": "groq",
            "api_key": "",
            "model": "deepseek-r1-distill-llama-70b",
            "temperature": 0.1,
        },
        "directories": {
            "scripts": "scripts",
            "knowledge_base": "knowledge_base",
            "screenshots": "screenshots",
            "logs": "logs",
            "utils": "utils",
            "config": "config",
        },
    })

    # 文件配置（加载 config/ 目录下的 .yaml 和 .json 文件）
    config_dir = Path(__file__).resolve().parent
    cfg.load_dir(config_dir)

    # 环境变量覆盖（最高优先级）
    cfg.load_env("DA_")


# 确保首次导入时加载
_ensure_loaded()
cfg = ConfigCenter()

# ===================================================================
# 向后兼容导出（旧代码 from config.settings import XX 仍能工作）
# ===================================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 目录路径（将所有 directories.* 配置展开为绝对路径字典）
DIRS = {
    "scripts": PROJECT_ROOT / cfg.get("directories.scripts", "scripts"),
    "config": PROJECT_ROOT / cfg.get("directories.config", "config"),
    "knowledge_base": PROJECT_ROOT / cfg.get("directories.knowledge_base", "knowledge_base"),
    "screenshots": PROJECT_ROOT / cfg.get("directories.screenshots", "screenshots"),
    "logs": PROJECT_ROOT / cfg.get("directories.logs", "logs"),
    "utils": PROJECT_ROOT / cfg.get("directories.utils", "utils"),
}

# Playwright 配置（简化的浏览器启动参数）
PLAYWRIGHT_CONFIG = {
    "headless": cfg.get_bool("browser.headless", False),
    "channel": cfg.get("browser.channel", "msedge"),
    "slow_mo": cfg.get_int("browser.slow_mo", 100),
    "viewport": cfg.get_dict("browser.viewport", {"width": 1280, "height": 720}),
    "timeout": cfg.get_int("browser.timeout", 30000),
}

# LLM 配置（供 AIPlanner 和 playwright-healer AI 修复共用）
LLM_CONFIG = {
    "provider": cfg.get("llm.provider", "groq"),
    "api_key": cfg.get("llm.api_key", ""),
    "model": cfg.get("llm.model", "deepseek-r1-distill-llama-70b"),
    "temperature": cfg.get_float("llm.temperature", 0.1),
}

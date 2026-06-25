"""
辅助工具模块

设计原则：核心计算逻辑提取为 **纯函数**（无副作用、无外部依赖），
方便使用 mock 进行单元测试。

纯函数（可直接测试，无需 mock）:
  - build_screenshot_filename
  - build_knowledge_base_filename
  - parse_screenshot_filename
  - ensure_dir

带副作用的工具函数（依赖 page、文件 IO）:
  - save_screenshot
  - save_to_knowledge_base
  - load_from_knowledge_base

纯函数与副作用函数的分离使单元测试专注于纯函数逻辑，
集成测试时再覆盖副作用函数。
"""

import json
from pathlib import Path
from datetime import datetime
from typing import Any, Optional

from core.log_center import LogCenter

logger = LogCenter().get_logger(__name__)


# ======================================================================
# 纯函数 — 可直接测试，无需 mock
# 这些函数不依赖任何外部状态，输入相同则输出一定相同
# ======================================================================

def build_screenshot_filename(name: str, timestamp: Optional[str] = None) -> str:
    """
    纯函数：生成截图文件名。

    Args:
        name: 截图名称标识
        timestamp: 时间戳（不传则使用当前时间）

    Returns:
        格式: "{name}_{YYYYMMDD_HHMMSS}.png"
    """
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{name}_{ts}.png"


def build_knowledge_base_filename(key: str) -> str:
    """
    纯函数：生成知识库文件名。

    Args:
        key: 知识库条目键名

    Returns:
        格式: "{key}.json"
    """
    return f"{key}.json"


def parse_screenshot_filename(filename: str) -> dict:
    """
    纯函数：解析截图文件名，返回 {name, timestamp}。

    假设文件名格式为 "{name}_{YYYYMMDD_HHMMSS}.png"。
    如果格式不匹配，返回 {name: 完整文件名, timestamp: ""}。
    """
    stem = Path(filename).stem  # 去掉 .png
    # 时间戳格式为 YYYYMMDD_HHMMSS（15 字符）
    if len(stem) > 15 and stem[-16] == "_":
        ts = stem[-15:]
        name = stem[:-16]
        return {"name": name, "timestamp": ts}
    return {"name": stem, "timestamp": ""}


def ensure_dir(path: Path) -> Path:
    """
    纯函数式目录创建（副作用是创建目录本身）。
    如果目录已存在，不报错。
    """
    path.mkdir(parents=True, exist_ok=True)
    return path


# ======================================================================
# 带副作用的工具函数（依赖 page、文件 IO）
# 这些函数需要 mock 或真实的外部环境
# ======================================================================

def get_dir(name: str) -> Path:
    """
    获取项目目录路径（延迟导入避免循环依赖）。

    通过 config.settings.DIRS 获取配置中的目录路径。

    Args:
        name: 目录名称（如 "screenshots", "knowledge_base"）
    """
    from config.settings import DIRS
    return DIRS[name]


async def save_screenshot(page, name: str, directory: Optional[Path] = None) -> Path:
    """
    保存页面截图。

    Args:
        page: Playwright Page 对象
        name: 截图名称
        directory: 存放目录（默认使用配置中的 screenshots 目录）

    Returns:
        截图文件的完整路径
    """
    dir_path = directory or get_dir("screenshots")
    ensure_dir(dir_path)
    filename = build_screenshot_filename(name)
    filepath = dir_path / filename
    await page.screenshot(path=str(filepath))
    logger.info(f"截图已保存: {filepath}")
    return filepath


def save_to_knowledge_base(key: str, data: dict) -> None:
    """
    保存修复记录到知识库。

    Args:
        key: 记录键名
        data: 要保存的字典数据
    """
    kb_dir = get_dir("knowledge_base")
    ensure_dir(kb_dir)
    filepath = kb_dir / build_knowledge_base_filename(key)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    logger.info(f"知识库记录已保存: {filepath}")


def load_from_knowledge_base(key: str) -> Optional[dict]:
    """
    从知识库加载修复记录。

    Args:
        key: 记录键名

    Returns:
        加载的字典数据，文件不存在返回 None
    """
    filepath = get_dir("knowledge_base") / build_knowledge_base_filename(key)
    if filepath.exists():
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    return None

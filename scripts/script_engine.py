"""
脚本引擎 — 管理脚本注册、发现、批量执行

核心功能:
  - 按名称查找并实例化脚本（支持简单名和点号路径）
  - 自动发现 scripts 包下的脚本类
  - 批量执行多个脚本（按序执行，独立错误处理）
  - 统一错误处理与结果收集

设计说明:
  - 使用类注册而非模块扫描：显式控制哪些脚本可用
  - discover() 用于开发期自动发现，生产环境可改用 register() 显式注册
  - 执行结果总是返回，不因单个脚本失败而中止整体流程

用法:
  engine = ScriptEngine()
  engine.register("daily", DailyQuestScript)
  await engine.run("daily")
"""

from __future__ import annotations

import importlib
import inspect
import re
import pkgutil
from pathlib import Path
from typing import Any, Optional, Type

from core.log_center import LogCenter
from scripts.base_script import BaseScript


def _camel_to_snake(name: str) -> str:
    """
    纯函数：CamelCase → snake_case。
    例如: "ExampleGameScript" → "example_game_script"
    BaseScript 的命名规范自动去除 Script 后缀，所以"ExampleGameScript" → "example_game"
    遵循规则:
      - XMLParser → xml_parser
      - ExampleGame → example_game
    """
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return name.lower()


class ScriptEngine:
    """
    脚本引擎 - 管理与执行脚本。

    维护一个名称 → 脚本类的注册表，支持：
      - 显式注册 (register)
      - 包自动发现 (discover)
      - 点号路径解析 (resolve)
    """

    def __init__(self):
        self._registry: dict[str, Type[BaseScript]] = {}
        self.logger = LogCenter().get_logger("script_engine")

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------

    def register(self, name: str, script_cls: Type[BaseScript]) -> None:
        """
        注册脚本类到指定名称。

        验证:
          - script_cls 必须是 BaseScript 的子类（非 BaseScript 自身）
          - 重复注册不会报错，后注册覆盖先注册
        """
        if not issubclass(script_cls, BaseScript) or script_cls is BaseScript:
            raise TypeError(f"{script_cls.__name__} 必须继承 BaseScript")
        self._registry[name] = script_cls
        self.logger.debug(f"脚本已注册: {name} → {script_cls.__name__}")

    def register_all(self, *script_classes: Type[BaseScript]) -> None:
        """
        批量注册，自动将 CamelCase 类名转为 snake_case。

        例如:
          register_all(ExampleGameScript) → 注册为 "example_game"
          register_all(DailyQuestScript)  → 注册为 "daily_quest"
        """
        for cls in script_classes:
            name = cls.__name__
            if name.endswith("Script"):
                name = name[:-6]
            name = _camel_to_snake(name)
            self.register(name, cls)

    def discover(self, package: str = "scripts") -> list[str]:
        """
        自动发现 scripts 包下所有脚本。

        遍历 package 的所有子模块，查找 BaseScript 子类。
        自动跳过 _ 前缀模块、base_script、script_engine。

        Returns:
            已注册的脚本名称列表
        """
        import scripts as scripts_pkg

        found = []
        for _, mod_name, _ in pkgutil.iter_modules(scripts_pkg.__path__):
            if mod_name.startswith("_") or mod_name == "base_script" or mod_name == "script_engine":
                continue
            try:
                module = importlib.import_module(f"{package}.{mod_name}")
                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if issubclass(obj, BaseScript) and obj is not BaseScript:
                        raw_name = name
                        if raw_name.endswith("Script"):
                            raw_name = raw_name[:-6]
                        script_name = _camel_to_snake(raw_name)
                        self.register(script_name, obj)
                        found.append(script_name)
                        self.logger.debug(f"自动发现: {script_name}")
            except Exception as e:
                self.logger.warning(f"发现脚本异常 ({mod_name}): {e}")
        return found

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------

    def get(self, name: str) -> Optional[Type[BaseScript]]:
        """获取已注册的脚本类，未注册返回 None"""
        return self._registry.get(name)

    def resolve(self, name_or_spec: str) -> Type[BaseScript]:
        """
        解析脚本引用。

        支持三种格式:
          1. 简单名称: "example_game" → 查注册表
          2. 完整路径: "scripts.example_game.ExampleGameScript" → import 解析
          3. 简写路径: "example_game.ExampleGameScript" → import 解析

        Raises:
            KeyError: 脚本未找到时
        """
        # 先查注册表
        cls = self._registry.get(name_or_spec)
        if cls:
            return cls

        # 尝试点号路径解析（支持完整 import 路径）
        if "." in name_or_spec:
            parts = name_or_spec.split(".")
            module_path = ".".join(parts[:-1])
            class_name = parts[-1]
            try:
                module = importlib.import_module(module_path)
                cls = getattr(module, class_name)
                if issubclass(cls, BaseScript) and cls is not BaseScript:
                    self.register(class_name.replace("Script", "").lower(), cls)
                    return cls
            except (ImportError, AttributeError):
                pass

        raise KeyError(f"脚本未找到: {name_or_spec} (已注册: {list(self._registry.keys())})")

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------

    def create(self, name: str, **kwargs) -> BaseScript:
        """
        创建脚本实例。
        通过 resolve() 获取类后实例化，kwargs 透传给构造函数。

        Args:
            name: 脚本名称或点号路径
            **kwargs: 脚本构造函数参数（ScriptRefNode.script_kwargs 等场景）
        """
        cls = self.resolve(name)
        return cls(**kwargs)

    async def run(self, name: str, **kwargs) -> Any:
        """
        执行单个脚本。
        自动完成 create → run 流程，kwargs 透传给脚本构造函数。
        """
        script = self.create(name, **kwargs)
        return await script.run()

    async def run_all(self, *names: str) -> dict[str, Any]:
        """
        按顺序批量执行多个脚本。

        每个脚本独立 try/except：单个脚本失败不影响后续脚本。
        返回 {脚本名: 结果} 字典，失败的结果是 Exception 对象。

        Returns:
            {name: result_or_exception, ...}
        """
        results = {}
        for name in names:
            try:
                self.logger.info(f"▶ 执行脚本: {name}")
                results[name] = await self.run(name)
                self.logger.info(f"✓ 脚本完成: {name}")
            except Exception as e:
                self.logger.error(f"✗ 脚本失败: {name} — {e}")
                results[name] = e
        return results

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    @property
    def available_scripts(self) -> list[str]:
        """返回所有已注册的脚本名称列表"""
        return list(self._registry.keys())

    def __repr__(self) -> str:
        return f"ScriptEngine(scripts={self.available_scripts})"

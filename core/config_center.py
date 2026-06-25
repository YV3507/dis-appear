"""
统一配置中心 (ConfigCenter)

多源加载、层级合并、类型安全访问、环境变量插值。
加载优先级（后加载覆盖先加载）:
  1. 默认配置 defaults      ← 代码内嵌，兜底值
  2. 文件配置 .yaml/.json  ← 可加载目录或单个文件
  3. 环境变量 DA_*          ← 最高优先级，双下划线表示嵌套路径

设计原则:
  - 三源合并（默认+文件+环境变量），不依赖外部 DI 框架
  - 类型安全的访问器（get_bool/get_int/get_float）减少上游的类型转换样板
  - 环境变量插值 `${VAR_NAME}` 在文件加载时完成，避免运行时重复替换
  - 热重载 + 订阅者模式，配置变更时通知已注册的回调

使用示例:
  cfg = ConfigCenter()
  cfg.load_defaults({"browser": {"headless": False}})
  cfg.load_dir(Path("config"))
  cfg.load_env("DA_")
  headless = cfg.get_bool("browser.headless", False)
"""

from __future__ import annotations

import json
import os
import re
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Optional

# 匹配 ${VAR_NAME} 格式的环境变量占位符，用于配置文件中字符串值的插值替换
# 例如 api_key: ${LLM_API_KEY} 会替换为环境变量 LLM_API_KEY 的实际值
_ENV_VAR_PATTERN = re.compile(r"\$\{([^}]+)\}")


class ConfigCenter:
    """
    统一配置中心 - 线程安全单例

    实现方案：使用双检锁（double-checked locking）确保线程安全的延迟初始化。
    _initialized 标志位防止 __init__ 被重复执行，因为 __new__ 每次都返回同一个实例。

    为什么是单例而不是依赖注入？
    - 配置中心本质上是全局状态，应用各层（日志、浏览器、脚本引擎）都需要读配置
    - 单例避免在每个模块构造函数里传递 ConfigCenter 实例
    - 测试时通过 _reset_singleton() 重置，测试间隔离
    """

    _instance: Optional["ConfigCenter"] = None
    _singleton_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        """双检锁单例模式"""
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self, config_dir: Optional[Path] = None):
        """
        Args:
            config_dir: 配置文件目录，默认为 cwd/config。load_dir() 的默认目标。
        """
        if self._initialized:
            return
        self._initialized = True

        self._defaults: dict = {}           # 原始默认值，reload() 时用于重置
        self._data: dict = {}               # 合并后的最终配置
        self._config_dir = Path(config_dir) if config_dir else Path.cwd() / "config"
        self._loaded_files: list[Path] = [] # 已加载的文件列表（用于重载和调试）
        self._on_reload: list[Callable[[dict], None]] = []  # 热重载回调
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 加载方法 - 调用顺序决定合并优先级
    # ------------------------------------------------------------------

    def load_defaults(self, defaults: dict) -> "ConfigCenter":
        """
        加载默认配置（优先级最低）。
        被 reload() 用作回退基准。always 深拷贝以防止外部修改影响内部状态。
        """
        with self._lock:
            self._defaults = self._deep_clone(defaults)
            self._data = self._deep_clone(self._defaults)
        return self

    def load_file(self, path: Path) -> "ConfigCenter":
        """
        加载单个配置文件并合并到当前配置。
        支持 .yaml, .yml, .json 三种格式。
        文件加载时自动执行 ${VAR_NAME} 环境变量插值。
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"配置文件不存在: {path}")

        ext = path.suffix.lower()
        if ext in (".yaml", ".yml"):
            data = self._load_yaml(path)
        elif ext == ".json":
            data = self._load_json(path)
        else:
            raise ValueError(f"不支持的格式: {ext}，需要 .yaml / .yml / .json")

        with self._lock:
            # 先插值再合并，确保环境变量在合并层生效
            merged = self._interpolate_env(data)
            self._deep_merge(self._data, merged)
            self._loaded_files.append(path)
        return self

    def load_dir(self, directory: Optional[Path] = None) -> "ConfigCenter":
        """
        加载目录下所有 *.yaml *.yml *.json 文件。
        文件名按字母序排序后逐个加载，确保跨环境的一致性。
        如果目录不存在则自动创建（不报错）。
        """
        directory = directory or self._config_dir
        directory = Path(directory)
        if not directory.exists():
            directory.mkdir(parents=True, exist_ok=True)
            return self

        for pattern in ("*.yaml", "*.yml", "*.json"):
            for f in sorted(directory.glob(pattern)):
                self.load_file(f)
        return self

    def load_env(self, prefix: str = "DA_") -> "ConfigCenter":
        """
        从环境变量加载配置（最高优先级）。

        命名规则:
          DA_BROWSER__HEADLESS=true → browser.headless = True
          DA_DEBUG=true → debug = True
          （双下划线 __ 表示嵌套层级分隔，单下划线保留为键名的一部分）

        类型自动推断:
          "true"/"false" → bool
          "null"/"none" → None
          纯数字字符串 → int/float
          其他 → str 原样保留
        """
        with self._lock:
            for key, value in os.environ.items():
                if key.startswith(prefix):
                    config_key = key[len(prefix) :].lower().replace("__", ".")
                    self._set_nested(self._data, config_key, self._coerce_value(value))
        return self

    # ------------------------------------------------------------------
    # 访问方法 - 类型安全的 getter 家族
    # 所有 getter 都使用点号路径语法，例如 "browser.viewport.width"
    # 线程安全：通过 self._lock 保护读取
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """
        获取原始配置值，支持点号路径: browser.viewport.width

        这是底层方法，所有 get_* 类型化访问器都委托给此方法。
        None 和"键不存在"无法区分——如果需要区分，先检查 key 是否存在。
        """
        with self._lock:
            val = self._get_nested(self._data, key)
            return val if val is not None else default

    def get_int(self, key: str, default: int = 0) -> int:
        """获取整型配置值。失败时返回 default 而非抛异常（防御性编程）"""
        try:
            return int(self.get(key, default))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        """获取浮点配置值"""
        try:
            return float(self.get(key, default))
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        """
        获取布尔配置值。
        字符串兼容: "true"/"1"/"yes"/"on"/"y" → True
        非 bool 值（如数字、列表）通过 Python 内置 bool() 转换。
        """
        val = self.get(key, default)
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.lower() in ("true", "1", "yes", "on", "y")
        return bool(val)

    def get_list(self, key: str, default: Optional[list] = None) -> list:
        """获取列表配置值。类型不匹配时返回 default 或空列表。"""
        val = self.get(key, default)
        return val if isinstance(val, list) else (default or [])

    def get_dict(self, key: str, default: Optional[dict] = None) -> dict:
        """获取字典配置值"""
        val = self.get(key, default)
        return val if isinstance(val, dict) else (default or {})

    def get_path(self, key: str, default: Optional[Path] = None) -> Path:
        """获取路径配置值，自动转换为 Path 对象"""
        val = self.get(key, default)
        if isinstance(val, Path):
            return val
        return Path(str(val)) if val else (default or Path.cwd())

    def require(self, key: str) -> Any:
        """
        获取必需配置项，缺失时抛 KeyError。
        用于启动时验证关键配置是否存在，避免运行时才发现缺失。
        """
        val = self.get(key)
        if val is None:
            raise KeyError(f"缺少必需的配置项: {key}")
        return val

    @property
    def all(self) -> dict:
        """获取完整配置的深拷贝（调用者修改不影响内部状态）"""
        with self._lock:
            return self._deep_clone(self._data)

    @property
    def loaded_files(self) -> list[Path]:
        """已加载的配置文件列表，用于调试和状态查询"""
        with self._lock:
            return self._loaded_files.copy()

    # ------------------------------------------------------------------
    # 重载 & 订阅
    # 支持运行时配置热更新，不需要重启进程
    # ------------------------------------------------------------------

    def reload(self) -> None:
        """
        重新加载所有配置文件（保留默认值和环境变量覆盖）。
        从默认值开始重建，然后按顺序合并已加载的文件，最后再次加载环境变量。
        所有 on_reload 回调会被调用，用于通知下游模块配置已变更。
        """
        with self._lock:
            self._data = self._deep_clone(self._defaults)
            for f in self._loaded_files:
                if f.exists():
                    data = self._load_file_safe(f)
                    self._deep_merge(self._data, self._interpolate_env(data))
            self.load_env()
            for cb in self._on_reload:
                try:
                    cb(self._data)
                except Exception:
                    pass

    def on_reload(self, callback: Callable[[dict], None]) -> None:
        """注册配置变更回调，reload() 触发时批量通知"""
        with self._lock:
            self._on_reload.append(callback)

    # ------------------------------------------------------------------
    # 内部方法 - 静态工具函数，独立于实例状态以便测试
    # ------------------------------------------------------------------

    @staticmethod
    def _load_yaml(path: Path) -> dict:
        """加载 YAML 文件。使用 try/except 由调用方处理"""
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _load_json(path: Path) -> dict:
        """加载 JSON 文件"""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}

    def _load_file_safe(self, path: Path) -> dict:
        """安全加载文件，解析失败时返回空字典而非抛异常。用于 reload() 中容错。"""
        try:
            return (self._load_yaml if path.suffix.lower() in (".yaml", ".yml") else self._load_json)(path)
        except Exception:
            return {}

    @staticmethod
    def _interpolate_env(data: dict) -> dict:
        """
        递归替换字典中所有字符串值的 ${VAR_NAME} 占位符。
        不可用或未设置的环境变量将保留原始 ${VAR_NAME} 不变。
        这种"替换失败保留原文"的策略避免静默丢失配置。
        """
        def _replacer(val: Any) -> Any:
            if isinstance(val, str):
                def _replace_match(m: re.Match) -> str:
                    return os.environ.get(m.group(1), m.group(0))
                return _ENV_VAR_PATTERN.sub(_replace_match, val)
            if isinstance(val, dict):
                return {k: _replacer(v) for k, v in val.items()}
            if isinstance(val, list):
                return [_replacer(v) for v in val]
            return val
        return _replacer(data)

    @staticmethod
    def _coerce_value(value: str) -> Any:
        """
        环境变量字符串 → Python 原生类型。
        字符串"true"/"false" → bool，数字字符串 → int/float，"null" → None。
        所有其他值保持为 str。
        """
        v = value.strip()
        if v.lower() in ("true", "yes", "on", "y"):
            return True
        if v.lower() in ("false", "no", "off", "n"):
            return False
        if v == "null" or v == "none":
            return None
        try:
            return int(v)
        except ValueError:
            pass
        try:
            return float(v)
        except ValueError:
            pass
        return v

    @staticmethod
    def _deep_merge(base: dict, overrides: dict) -> None:
        """
        原地深合并 overrides → base。
        dict 类型的值递归合并（而不是直接替换），非 dict 值直接覆盖。
        这使各配置源可以只覆盖部分字段，不需要提供全量配置。
        """
        for key, val in overrides.items():
            if key in base and isinstance(base[key], dict) and isinstance(val, dict):
                ConfigCenter._deep_merge(base[key], val)
            else:
                base[key] = deepcopy(val)

    @staticmethod
    def _deep_clone(data: dict) -> dict:
        """深拷贝。使用 deepcopy 确保嵌套 dict 也被完整复制。"""
        return deepcopy(data)

    @staticmethod
    def _get_nested(data: dict, path: str) -> Any:
        """
        点号路径读取: "browser.viewport.width" → data["browser"]["viewport"]["width"]
        路径中任一级不存在时返回 None（而非抛 KeyError）。
        """
        parts = path.split(".")
        current = data
        for part in parts:
            if not isinstance(current, dict):
                return None
            current = current.get(part)
            if current is None:
                return None
        return current

    @staticmethod
    def _set_nested(data: dict, path: str, value: Any) -> None:
        """
        点号路径写入。
        路径中的中间层级会自动创建 dict，不需要预初始化嵌套结构。
        """
        parts = path.split(".")
        current = data
        for part in parts[:-1]:
            if part not in current or not isinstance(current[part], dict):
                current[part] = {}
            current = current[part]
        current[parts[-1]] = value

    # ------------------------------------------------------------------
    # 测试工具
    # 只在测试中使用，生产环境不应调用
    # ------------------------------------------------------------------

    @classmethod
    def _reset_singleton(cls) -> None:
        """
        重置单例（仅用于测试）。
        清除所有内部状态 + 将 _instance 设为 None。
        下次构造时重新走完整初始化流程。
        """
        with cls._singleton_lock:
            # 完全清除旧实例的状态，确保下次 __init__ 重新执行
            if cls._instance is not None:
                cls._instance._data = {}
                cls._instance._defaults = {}
                cls._instance._loaded_files = []
                cls._instance._on_reload = []
            cls._instance = None

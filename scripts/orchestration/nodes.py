"""
编排节点定义 — 页面操作的基本原子单元

每个节点是一个可序列化的 dataclass，描述一个页面操作。
节点类型通过 NODE_REGISTRY 注册表管理，支持反序列化恢复。

节点类型层级:
  OrchNode (ABC)
    ├── NavigateNode    — 导航到 URL
    ├── ClickNode       — 点击元素
    ├── FillNode        — 填写输入框
    ├── SelectNode      — 选择下拉框选项
    ├── CheckNode       — 勾选复选框
    ├── UncheckNode     — 取消勾选复选框
    ├── UploadFileNode  — 上传文件
    ├── FocusNode       — 聚焦元素
    ├── HoverNode       — 悬停元素
    ├── PressKeyNode    — 按键操作
    ├── ScrollIntoViewNode — 滚动到元素可见
    ├── WaitNode        — 等待元素可见
    ├── WaitForLoadNode — 等待页面加载
    ├── ScreenshotNode  — 截图
    ├── SleepNode       — 等待指定秒数
    ├── GetTextNode     — 获取元素文本
    ├── GetAttributeNode — 获取元素属性
    ├── EvaluateNode    — 执行 JS
    ├── SwitchFrameNode — 切换到 iframe
    ├── SwitchToDefaultFrameNode — 切回主页面
    ├── LoopNode        — 循环（控制节点）
    ├── ConditionNode   — 条件分支（控制节点）
    └── ScriptRefNode   — 引用已有 BaseScript

控制节点 vs 操作节点:
  - 操作节点: 直接对应一个页面操作（click, fill, navigate 等）
  - 控制节点: 控制执行流程（loop, condition），引用其他节点 ID
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Type


# ======================================================================
# 基类
# ======================================================================

@dataclass
class OrchNode(ABC):
    """
    编排节点基类。

    所有节点类型继承自此基类。
    node_id 自动生成（UUID 前 12 位），也可以外部指定。

    Attributes:
        node_id: 全局唯一 ID（自动生成或外部指定）
        label: 人类可读标签（如 "登录按钮"）
        description: 详细描述（用于 AI 生成时的上下文和调试）
    """
    node_id: str = ""
    label: str = ""
    description: str = ""

    def __post_init__(self):
        if not self.node_id:
            self.node_id = uuid.uuid4().hex[:12]

    @property
    @abstractmethod
    def node_type(self) -> str:
        """
        节点类型标识（用于序列化/反序列化）。
        每个子类必须实现，返回唯一字符串。
        """
        ...

    def to_dict(self) -> dict:
        """序列化为字典（含 type 字段用于反序列化）"""
        d = asdict(self)
        d["type"] = self.node_type
        return d

    @classmethod
    def from_dict(cls, data: dict) -> OrchNode:
        """从字典反序列化（去掉 type 字段后传给构造函数）"""
        node_data = {k: v for k, v in data.items() if k != "type"}
        return cls(**node_data)


# ======================================================================
# 基本操作节点
# 每个节点封装一个具体的页面操作
# ======================================================================

@dataclass
class NavigateNode(OrchNode):
    """导航到 URL"""
    url: str = ""

    @property
    def node_type(self) -> str:
        return "navigate"


@dataclass
class ClickNode(OrchNode):
    """点击元素（通过 CSS 选择器定位）"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "click"


@dataclass
class FillNode(OrchNode):
    """填写输入框（输入文字到指定元素）"""
    selector: str = ""
    value: str = ""

    @property
    def node_type(self) -> str:
        return "fill"


@dataclass
class WaitNode(OrchNode):
    """等待元素可见（指定超时时间）"""
    selector: str = ""
    timeout: int = 30000

    @property
    def node_type(self) -> str:
        return "wait"


@dataclass
class WaitForLoadNode(OrchNode):
    """等待页面加载完毕（指定状态类型）"""
    state: str = "networkidle"

    @property
    def node_type(self) -> str:
        return "wait_for_load"


@dataclass
class ScreenshotNode(OrchNode):
    """截图（保存页面截图）"""
    name: str = ""

    @property
    def node_type(self) -> str:
        return "screenshot"


@dataclass
class SleepNode(OrchNode):
    """等待指定秒数（用于操作间隔、动画等待等）"""
    seconds: float = 1.0

    @property
    def node_type(self) -> str:
        return "sleep"


# ======================================================================
# 表单操作节点
# ======================================================================

@dataclass
class SelectNode(OrchNode):
    """选择下拉框选项"""
    selector: str = ""
    value: str = ""

    @property
    def node_type(self) -> str:
        return "select"


@dataclass
class CheckNode(OrchNode):
    """勾选复选框或单选框"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "check"


@dataclass
class UncheckNode(OrchNode):
    """取消勾选复选框"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "uncheck"


@dataclass
class UploadFileNode(OrchNode):
    """上传文件"""
    selector: str = ""
    file_path: str = ""

    @property
    def node_type(self) -> str:
        return "upload_file"


@dataclass
class FocusNode(OrchNode):
    """聚焦到元素"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "focus"


# ======================================================================
# 鼠标/键盘操作节点
# ======================================================================

@dataclass
class HoverNode(OrchNode):
    """悬停在元素上"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "hover"


@dataclass
class PressKeyNode(OrchNode):
    """在元素上按键（如 Enter, Tab, Escape）"""
    selector: str = ""
    key: str = ""

    @property
    def node_type(self) -> str:
        return "press_key"


@dataclass
class ScrollIntoViewNode(OrchNode):
    """滚动到元素可见位置"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "scroll_into_view"


# ======================================================================
# 数据提取节点
# ======================================================================

@dataclass
class GetTextNode(OrchNode):
    """获取元素文本内容"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "get_text"


@dataclass
class GetAttributeNode(OrchNode):
    """获取元素属性值"""
    selector: str = ""
    attribute: str = ""

    @property
    def node_type(self) -> str:
        return "get_attribute"


@dataclass
class EvaluateNode(OrchNode):
    """执行 JS 并返回结果"""
    expression: str = ""

    @property
    def node_type(self) -> str:
        return "evaluate"


# ======================================================================
# 页面/iframe 切换节点
# ======================================================================

@dataclass
class SwitchFrameNode(OrchNode):
    """切换到指定 iframe"""
    selector: str = ""

    @property
    def node_type(self) -> str:
        return "switch_frame"


@dataclass
class SwitchToDefaultFrameNode(OrchNode):
    """切回主页面（退出 iframe）"""
    @property
    def node_type(self) -> str:
        return "switch_to_default_frame"


# ======================================================================
# 复合控制节点
# 控制执行流程而非直接操作页面
# ======================================================================

@dataclass
class LoopNode(OrchNode):
    """
    循环节点 — 重复执行子节点列表。

    支持提前退出: break_selector 出现时立即退出循环。

    Attributes:
        max_times: 最大循环次数
        children: 子节点 ID 列表（引用 OrchGraph 中的节点）
        break_selector: 可选，此选择器出现时提前退出循环
    """
    max_times: int = 10
    children: List[str] = field(default_factory=list)
    break_selector: str = ""

    @property
    def node_type(self) -> str:
        return "loop"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = self.node_type
        return d


@dataclass
class ConditionNode(OrchNode):
    """
    条件分支节点 — 根据选择器是否存在选择不同路径。

    Attributes:
        selector: 检测的选择器
        then_branch: 选择器存在时执行的子节点 ID 列表
        else_branch: 选择器不存在时执行的子节点 ID 列表
    """
    selector: str = ""
    then_branch: List[str] = field(default_factory=list)
    else_branch: List[str] = field(default_factory=list)

    @property
    def node_type(self) -> str:
        return "condition"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = self.node_type
        return d


@dataclass
class ScriptRefNode(OrchNode):
    """
    脚本引用节点 — 引用已有的 BaseScript 子类。

    用于渐进式固化（progressive fixing）:
      AI 生成多次验证后，可将一组经过验证的节点合并为
      一个正式的 BaseScript，然后通过此节点引用。
    """
    script_name: str = ""
    script_kwargs: dict = field(default_factory=dict)

    @property
    def node_type(self) -> str:
        return "script_ref"


# ======================================================================
# 节点反序列化注册表
# 自动发现所有 OrchNode 的子类并注册到 NODE_REGISTRY
# ======================================================================

# 节点类型注册表: type_name → class
NODE_REGISTRY: Dict[str, Type[OrchNode]] = {}


def _register(cls: Type[OrchNode]):
    """注册节点类型到全局注册表"""
    # 创建临时实例获取 type 名称
    inst = cls.__new__(cls)
    if hasattr(cls, "node_type") and not isinstance(cls.node_type, property):
        type_name = cls.node_type
    else:
        try:
            type_name = cls().node_type
        except Exception:
            return
    NODE_REGISTRY[type_name] = cls


# 自动注册所有节点子类（当此模块被 import 时执行）
def _discover_nodes():
    for cls in OrchNode.__subclasses__():
        _register(cls)
        # 递归注册子类的子类
        stack = [cls]
        while stack:
            parent = stack.pop()
            for child in parent.__subclasses__():
                _register(child)
                stack.append(child)


_discover_nodes()


def node_from_dict(data: dict) -> OrchNode:
    """
    从字典恢复节点实例。
    根据 data["type"] 查找 NODE_REGISTRY，调用对应的 from_dict()。

    Raises:
        ValueError: 未知节点类型时
    """
    type_name = data.get("type", "")
    cls = NODE_REGISTRY.get(type_name)
    if cls is None:
        raise ValueError(f"未知节点类型: {type_name}，可用类型: {list(NODE_REGISTRY.keys())}")
    return cls.from_dict(data)

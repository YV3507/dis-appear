"""
编排图结构 — DAG 定义执行流程

设计:
  - 节点 (OrchNode) 存储在 nodes dict 中
  - 边 (edges) 定义执行顺序: parent → child
  - 支持拓扑排序、序列化/反序列化
  - 支持部分执行（从指定节点开始/恢复）
"""

from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from scripts.orchestration.nodes import (
    OrchNode,
    node_from_dict,
    NODE_REGISTRY,
)


@dataclass
class OrchGraph:
    """
    编排图

    Attributes:
        nodes: node_id → OrchNode
        edges: parent_id → [child_id, ...]
        root_ids: 入口节点 ID 列表（无父节点的节点）
        metadata: 图的元信息（任务名、创建时间等）
    """
    nodes: Dict[str, OrchNode] = field(default_factory=dict)
    edges: Dict[str, List[str]] = field(default_factory=dict)
    root_ids: List[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    # ------------------------------------------------------------------
    # 节点操作
    # ------------------------------------------------------------------

    def add_node(self, node: OrchNode) -> str:
        """添加节点，返回 node_id"""
        self.nodes[node.node_id] = node
        if node.node_id not in self.root_ids:
            self.root_ids.append(node.node_id)
        return node.node_id

    def add_edge(self, parent_id: str, child_id: str):
        """添加有向边 parent → child"""
        if parent_id not in self.nodes or child_id not in self.nodes:
            raise ValueError(f"节点不存在: {parent_id} 或 {child_id}")
        if parent_id not in self.edges:
            self.edges[parent_id] = []
        self.edges[parent_id].append(child_id)
        # child 不再是根节点
        if child_id in self.root_ids:
            self.root_ids.remove(child_id)

    def remove_node(self, node_id: str):
        """删除节点及其所有关联边"""
        # 收集该节点的子节点（后续可能提升为根节点）
        orphaned = list(self.edges.get(node_id, []))
        self.nodes.pop(node_id, None)
        self.edges.pop(node_id, None)
        # 删除其他节点指向该节点的边
        for parent, children in list(self.edges.items()):
            self.edges[parent] = [c for c in children if c != node_id]
        # 清理根列表
        if node_id in self.root_ids:
            self.root_ids.remove(node_id)
        # 孤儿子节点如果没有其他父节点，提升为根节点
        for orphan in orphaned:
            if orphan in self.nodes and not self.get_parents(orphan):
                if orphan not in self.root_ids:
                    self.root_ids.append(orphan)

    def get_node(self, node_id: str) -> Optional[OrchNode]:
        """获取节点"""
        return self.nodes.get(node_id)

    def get_children(self, node_id: str) -> List[OrchNode]:
        """获取节点的所有子节点"""
        child_ids = self.edges.get(node_id, [])
        return [self.nodes[cid] for cid in child_ids if cid in self.nodes]

    def get_parents(self, node_id: str) -> List[str]:
        """获取节点的所有父节点 ID"""
        parents = []
        for pid, children in self.edges.items():
            if node_id in children:
                parents.append(pid)
        return parents

    # ------------------------------------------------------------------
    # 图遍历
    # ------------------------------------------------------------------

    def topological_sort(self) -> List[str]:
        """
        拓扑排序，返回节点 ID 列表
        使用 Kahn 算法（BFS），非 DAG 时抛出 ValueError
        """
        in_degree: Dict[str, int] = {}
        for nid in self.nodes:
            in_degree[nid] = 0
        for pid, children in self.edges.items():
            for cid in children:
                if cid in in_degree:
                    in_degree[cid] += 1

        queue = [nid for nid, deg in in_degree.items() if deg == 0]
        result = []

        while queue:
            nid = queue.pop(0)
            result.append(nid)
            for cid in self.edges.get(nid, []):
                in_degree[cid] -= 1
                if in_degree[cid] == 0:
                    queue.append(cid)

        if len(result) != len(self.nodes):
            raise ValueError("图中存在环，无法拓扑排序")

        return result

    def get_execution_order(self) -> List[str]:
        """
        获取执行顺序（拓扑排序，根节点优先按添加顺序）
        如果没有边，按节点添加顺序执行
        """
        if not self.edges:
            # 纯线性执行
            return list(self.nodes.keys())
        return self.topological_sort()

    # ------------------------------------------------------------------
    # 子图操作
    # ------------------------------------------------------------------

    def subgraph_from(self, start_ids: List[str]) -> OrchGraph:
        """
        从指定节点开始提取子图（包含所有可达节点）
        """
        visited: Set[str] = set()
        queue = list(start_ids)
        while queue:
            nid = queue.pop(0)
            if nid in visited:
                continue
            visited.add(nid)
            for cid in self.edges.get(nid, []):
                queue.append(cid)

        sub = OrchGraph()
        for nid in visited:
            if nid in self.nodes:
                sub.nodes[nid] = self.nodes[nid]
        for pid, children in self.edges.items():
            if pid in visited:
                sub.edges[pid] = [c for c in children if c in visited]
        sub.root_ids = [nid for nid in start_ids if nid in sub.nodes]
        return sub

    def append(self, other: OrchGraph):
        """合并另一个图的所有节点和边到当前图"""
        for nid, node in other.nodes.items():
            self.nodes[nid] = node
        for pid, children in other.edges.items():
            if pid not in self.edges:
                self.edges[pid] = []
            self.edges[pid].extend(children)
        for rid in other.root_ids:
            if rid not in self.root_ids and rid in self.nodes:
                self.root_ids.append(rid)

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        """序列化为字典"""
        return {
            "nodes": {nid: node.to_dict() for nid, node in self.nodes.items()},
            "edges": {pid: list(children) for pid, children in self.edges.items()},
            "root_ids": list(self.root_ids),
            "metadata": dict(self.metadata),
        }

    def to_json(self, indent: int = 2) -> str:
        """序列化为 JSON"""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: dict) -> OrchGraph:
        """从字典反序列化"""
        graph = cls(metadata=data.get("metadata", {}))
        # 恢复节点
        for nid, node_data in data.get("nodes", {}).items():
            node = node_from_dict(node_data)
            graph.nodes[nid] = node
        # 恢复边
        for pid, children in data.get("edges", {}).items():
            graph.edges[pid] = list(children)
        # 恢复根节点
        graph.root_ids = list(data.get("root_ids", []))
        return graph

    @classmethod
    def from_json(cls, json_str: str) -> OrchGraph:
        """从 JSON 反序列化"""
        return cls.from_dict(json.loads(json_str))

    # ------------------------------------------------------------------
    # 内容寻址哈希
    # ------------------------------------------------------------------

    def content_hash(self) -> str:
        """基于图结构内容的哈希值（用于缓存键）"""
        d = self.to_dict()
        # 排除 node_id 和 metadata 中的时间戳
        for node_data in d.get("nodes", {}).values():
            node_data.pop("node_id", None)
        d.pop("metadata", None)
        raw = json.dumps(d, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def edge_count(self) -> int:
        return sum(len(v) for v in self.edges.values())

    def stats(self) -> dict:
        """图统计信息"""
        return {
            "nodes": self.node_count,
            "edges": self.edge_count,
            "roots": len(self.root_ids),
            "node_types": self._type_distribution(),
        }

    def _type_distribution(self) -> dict:
        dist = {}
        for node in self.nodes.values():
            t = node.node_type
            dist[t] = dist.get(t, 0) + 1
        return dist

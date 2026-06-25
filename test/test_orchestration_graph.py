"""
编排图结构测试

覆盖:
  - 基本图操作 (add_node, add_edge, remove_node)
  - 拓扑排序 (DAG)
  - 环检测
  - 序列化/反序列化 (JSON)
  - 子图提取
  - 图合并
  - 统计信息
"""

import json
import pytest

from scripts.orchestration.graph import OrchGraph
from scripts.orchestration.nodes import (
    ClickNode, NavigateNode, FillNode, WaitNode, SleepNode,
)


class TestGraphOperations:
    """基本图操作"""

    def test_empty_graph(self):
        g = OrchGraph()
        assert g.node_count == 0
        assert g.edge_count == 0

    def test_add_node(self):
        g = OrchGraph()
        nid = g.add_node(ClickNode(selector="#btn"))
        assert nid in g.nodes
        assert nid in g.root_ids

    def test_add_edge(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        g.add_edge(a, b)
        assert b in g.edges[a]
        assert b not in g.root_ids  # b 不再是根节点

    def test_add_edge_nonexistent_node(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        with pytest.raises(ValueError):
            g.add_edge(a, "nonexistent")

    def test_remove_node(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        g.add_edge(a, b)
        g.remove_node(a)
        assert a not in g.nodes
        assert a not in g.root_ids
        # b 提升为根节点
        assert b in g.root_ids

    def test_get_node(self):
        g = OrchGraph()
        node = ClickNode(selector="#btn")
        nid = g.add_node(node)
        assert g.get_node(nid) is node
        assert g.get_node("nonexistent") is None

    def test_get_children(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        g.add_edge(a, b)
        g.add_edge(a, c)
        children = g.get_children(a)
        assert len(children) == 2

    def test_get_parents(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        g.add_edge(a, b)
        parents = g.get_parents(b)
        assert parents == [a]


class TestTopologicalSort:
    """拓扑排序"""

    def test_linear_graph(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        g.add_edge(a, b)
        g.add_edge(b, c)
        order = g.topological_sort()
        assert order == [a, b, c]

    def test_diamond_graph(self):
        g = OrchGraph()
        a = g.add_node(NavigateNode(url="https://example.com"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        d = g.add_node(ClickNode(selector="#d"))
        g.add_edge(a, b)
        g.add_edge(a, c)
        g.add_edge(b, d)
        g.add_edge(c, d)
        order = g.topological_sort()
        assert order[0] == a
        assert order[-1] == d
        assert set(order[1:3]) == {b, c}

    def test_no_edges_follows_insertion_order(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        order = g.get_execution_order()
        assert order == [a, b, c]

    def test_cyclic_graph_raises(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        g.add_edge(a, b)
        g.add_edge(b, a)  # 创建环
        with pytest.raises(ValueError, match="存在环"):
            g.topological_sort()


class TestSubgraphAndMerge:
    """子图提取与合并"""

    def test_subgraph_from_root(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        g.add_edge(a, b)
        g.add_edge(b, c)
        sub = g.subgraph_from([a])
        assert sub.node_count == 3
        assert sub.root_ids == [a]

    def test_subgraph_from_mid(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        c = g.add_node(ClickNode(selector="#c"))
        g.add_edge(a, b)
        g.add_edge(b, c)
        sub = g.subgraph_from([b])
        assert sub.node_count == 2
        assert b in sub.nodes
        assert c in sub.nodes
        assert a not in sub.nodes

    def test_append_graph(self):
        g1 = OrchGraph()
        a = g1.add_node(ClickNode(selector="#a"))

        g2 = OrchGraph()
        b = g2.add_node(ClickNode(selector="#b"))
        c = g2.add_node(ClickNode(selector="#c"))
        g2.add_edge(b, c)

        g1.append(g2)
        assert g1.node_count == 3
        assert b in g1.nodes
        assert c in g1.nodes
        assert b in g1.edges and c in g1.edges[b]


class TestSerialization:
    """序列化/反序列化"""

    def test_to_dict_round_trip(self):
        g = OrchGraph(metadata={"task": "测试"})
        a = g.add_node(NavigateNode(url="https://example.com", label="打开页面"))
        b = g.add_node(ClickNode(selector="#btn", label="点击按钮"))
        c = g.add_node(SleepNode(seconds=1))
        g.add_edge(a, b)
        g.add_edge(b, c)

        d = g.to_dict()
        restored = OrchGraph.from_dict(d)

        assert restored.node_count == 3
        assert restored.edge_count == 2
        assert restored.root_ids == [a]
        assert restored.metadata["task"] == "测试"
        # 验证节点内容
        assert restored.get_node(a).url == "https://example.com"
        assert restored.get_node(b).selector == "#btn"

    def test_json_round_trip(self):
        g = OrchGraph()
        a = g.add_node(ClickNode(selector="#a"))
        b = g.add_node(ClickNode(selector="#b"))
        g.add_edge(a, b)

        json_str = g.to_json()
        restored = OrchGraph.from_json(json_str)

        assert restored.node_count == 2
        assert restored.edge_count == 1

    def test_content_hash_stable(self):
        """相同内容的图（不含 node_id）应有相同哈希值"""
        # 使用固定 ID 确保相同内容
        g = OrchGraph()
        a = g.add_node(ClickNode(node_id="fixed_a", selector="#a"))
        b = g.add_node(ClickNode(node_id="fixed_b", selector="#b"))
        g.add_edge(a, b)
        h1 = g.content_hash()

        g2 = OrchGraph()
        x = g2.add_node(ClickNode(node_id="fixed_a", selector="#a"))
        y = g2.add_node(ClickNode(node_id="fixed_b", selector="#b"))
        g2.add_edge(x, y)
        h2 = g2.content_hash()
        assert h1 == h2

    def test_content_hash_differs_for_different_graphs(self):
        g1 = OrchGraph()
        g1.add_node(ClickNode(node_id="n1", selector="#a"))

        g2 = OrchGraph()
        g2.add_node(ClickNode(node_id="n2", selector="#b"))

        assert g1.content_hash() != g2.content_hash()


class TestStats:
    """统计信息"""

    def test_stats(self):
        g = OrchGraph()
        g.add_node(ClickNode(selector="#a"))
        g.add_node(FillNode(selector="#b", value="v"))
        g.add_node(WaitNode(selector="#c"))
        stats = g.stats()
        assert stats["nodes"] == 3
        assert stats["roots"] == 3
        assert stats["node_types"]["click"] == 1
        assert stats["node_types"]["fill"] == 1
        assert stats["node_types"]["wait"] == 1

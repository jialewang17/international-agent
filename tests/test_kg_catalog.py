"""知识库总览统计测试（api/kg_catalog.py）。

覆盖：
- 总览统计真实来自仓库内已提交的图谱导出文件；
- 门类计数按 BELONGS_TO_CATEGORY 关系聚合，且十门类顺序规范；
- 来源站点按真实 CITES_SOURCE 引用计数（不使用被截断的 evidence_notes）；
- 资产缺失时 fail-closed，返回 ok=False 而不是伪造覆盖度。
"""

from __future__ import annotations

import json

import pytest

from api import kg_catalog


@pytest.fixture(autouse=True)
def _clear_cache():
    kg_catalog._CACHE["payload"] = None
    kg_catalog._CACHE["at"] = 0.0
    yield
    kg_catalog._CACHE["payload"] = None
    kg_catalog._CACHE["at"] = 0.0


def _write_assets(tmp_path, nodes, edges):
    (tmp_path / "sem_nodes.jsonl").write_text(
        "\n".join(json.dumps(n, ensure_ascii=False) for n in nodes) + "\n", encoding="utf-8"
    )
    (tmp_path / "sem_edges.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in edges) + "\n", encoding="utf-8"
    )


def test_overview_counts_from_assets(tmp_path, monkeypatch):
    nodes = [
        {"uri": "u-cat-1", "labels": ["Category"], "props": {"name": "传统技艺"}},
        {"uri": "u-cat-2", "labels": ["Category"], "props": {"name": "民俗"}},
        {"uri": "u-src-1", "labels": ["Source"], "props": {"name": "ihchina.cn"}},
        {"uri": "u-src-2", "labels": ["Source"], "props": {"name": "nlc.cn"}},
        {"uri": "u-reg-1", "labels": ["Region"], "props": {"name": "江苏省苏州市"}},
    ]
    edges = [
        {"type": "BELONGS_TO_CATEGORY", "dst": "u-cat-1"},
        {"type": "BELONGS_TO_CATEGORY", "dst": "u-cat-1"},
        {"type": "BELONGS_TO_CATEGORY", "dst": "u-cat-2"},
        {"type": "CITES_SOURCE", "dst": "u-src-1"},
        {"type": "CITES_SOURCE", "dst": "u-src-1"},
        {"type": "CITES_SOURCE", "dst": "u-src-2"},
    ]
    _write_assets(tmp_path, nodes, edges)
    monkeypatch.setattr(kg_catalog, "ONTOLOGY_DIR", tmp_path)

    payload = kg_catalog.overview_payload()
    assert payload["ok"] is True
    graph = payload["graph"]

    counts = {c["name"]: c["count"] for c in graph["categories"]}
    assert counts["传统技艺"] == 2
    assert counts["民俗"] == 1

    # 门类顺序遵循规范的十大门类排列
    names = [c["name"] for c in graph["categories"]]
    assert names.index("传统技艺") < names.index("民俗")

    # 来源站点按真实 CITES_SOURCE 引用计数
    sites = {s["name"]: s["count"] for s in graph["source_sites"]}
    assert sites["ihchina.cn"] == 2
    assert sites["nlc.cn"] == 1

    # 地区按省级归并
    provinces = {p["name"]: p["count"] for p in graph["provinces"]}
    assert provinces.get("江苏") == 1


def test_overview_fails_closed_without_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(kg_catalog, "ONTOLOGY_DIR", tmp_path / "missing")
    payload = kg_catalog.overview_payload()
    assert payload["ok"] is False
    assert "缺失" in payload["reason"]


def test_overview_is_cached(tmp_path, monkeypatch):
    nodes = [{"uri": "u-cat-1", "labels": ["Category"], "props": {"name": "民俗"}}]
    _write_assets(tmp_path, nodes, [])
    monkeypatch.setattr(kg_catalog, "ONTOLOGY_DIR", tmp_path)

    first = kg_catalog.overview_payload()
    second = kg_catalog.overview_payload()
    assert first is second
    assert second["ok"] is True

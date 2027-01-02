"""非遗知识库总览：从本地已入库的图谱资产统计真实覆盖范围。

与 ``api/kg_overview``（Neo4j 在线查询版）职责不同：此模块只读本地已随
仓库提交的图谱导出文件（ontology/sem_nodes.jsonl、ontology/sem_edges.jsonl、
ontology/extract_report.json），统计真实覆盖范围，全部为真实统计值，不做
任何推测或补写。若文件缺失则明确返回不可用，而不是伪造覆盖度。

同时汇总本地 ``knowledge/`` 下的外交证据库与长文语料规模，让前端能在一处
看清「证据从哪来、能覆盖什么」。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = ["overview_payload", "ONTOLOGY_DIR", "KNOWLEDGE_DIR"]

ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "knowledge"

_CACHE: Dict[str, Any] = {"payload": None, "at": 0.0}
_CACHE_TTL = 600.0

_PROVINCES = (
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
    "内蒙古", "广西", "西藏", "宁夏", "新疆",
)

# 国家级名录十门类的规范顺序（依据《国家级非物质文化遗产代表性项目名录》）
CATEGORY_ORDER = (
    "民间文学",
    "传统音乐",
    "传统舞蹈",
    "传统戏剧",
    "曲艺",
    "传统体育、游艺与杂技",
    "传统美术",
    "传统技艺",
    "传统医药",
    "民俗",
)


def _cached() -> Optional[Dict[str, Any]]:
    payload = _CACHE.get("payload")
    if payload and time.monotonic() - float(_CACHE.get("at") or 0.0) < _CACHE_TTL:
        return payload
    return None


def _store(payload: Dict[str, Any]) -> Dict[str, Any]:
    _CACHE["payload"] = payload
    _CACHE["at"] = time.monotonic()
    return payload


def _province_of(name: str) -> Optional[str]:
    for prov in _PROVINCES:
        if name.startswith(prov):
            return prov
    return None


def _graph_stats() -> Dict[str, Any]:
    """统计图谱实体、门类、地区、来源站点。"""
    nodes_path = ONTOLOGY_DIR / "sem_nodes.jsonl"
    edges_path = ONTOLOGY_DIR / "sem_edges.jsonl"
    if not nodes_path.exists() or not edges_path.exists():
        return {}

    cat_name: Dict[str, str] = {}
    source_names: Dict[str, str] = {}
    region_names: List[str] = []
    source_sites: Dict[str, int] = {}
    source_cites: Dict[str, int] = {}
    entity_counts: Dict[str, int] = {}
    unesco: List[Dict[str, str]] = []
    batch_names: List[str] = []

    with nodes_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                node = json.loads(line)
            except json.JSONDecodeError:
                continue
            labels = node.get("labels") or []
            props = node.get("props") or {}
            for label in labels:
                entity_counts[label] = entity_counts.get(label, 0) + 1
            if "Category" in labels:
                cat_name[node.get("uri") or ""] = str(props.get("name") or "")
            elif "Region" in labels:
                region_names.append(str(props.get("name") or ""))
            elif "Source" in labels:
                name = str(props.get("name") or "").strip()
                if name and not name.startswith("《"):
                    source_sites[name] = 0
                    source_names[node.get("uri") or ""] = name
            elif "UnescoListing" in labels:
                unesco.append(
                    {"name": str(props.get("name") or ""), "path": str(props.get("notePath") or "")}
                )
            elif "Batch" in labels:
                batch_names.append(str(props.get("name") or ""))

    category_counts: Dict[str, int] = {}
    predicate_counts: Dict[str, int] = {}
    with edges_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                edge = json.loads(line)
            except json.JSONDecodeError:
                continue
            ptype = str(edge.get("type") or "")
            predicate_counts[ptype] = predicate_counts.get(ptype, 0) + 1
            if ptype == "BELONGS_TO_CATEGORY":
                cname = cat_name.get(str(edge.get("dst") or ""))
                if cname:
                    category_counts[cname] = category_counts.get(cname, 0) + 1
            elif ptype == "CITES_SOURCE":
                sname = source_names.get(str(edge.get("dst") or ""))
                if sname:
                    source_cites[sname] = source_cites.get(sname, 0) + 1

    provinces: Dict[str, int] = {}
    for name in region_names:
        prov = _province_of(name)
        if prov:
            provinces[prov] = provinces.get(prov, 0) + 1

    ordered = [
        {"name": c, "count": category_counts.get(c, 0)} for c in CATEGORY_ORDER if category_counts.get(c)
    ]
    extra = [
        {"name": c, "count": n}
        for c, n in sorted(category_counts.items(), key=lambda kv: -kv[1])
        if c not in CATEGORY_ORDER
    ]

    return {
        "entities_total": sum(entity_counts.values()),
        "entity_counts": [
            {"label": k, "count": v} for k, v in sorted(entity_counts.items(), key=lambda kv: -kv[1])
        ],
        "facts_total": sum(predicate_counts.values()),
        "predicate_counts": [
            {"type": k, "count": v} for k, v in sorted(predicate_counts.items(), key=lambda kv: -kv[1])
        ],
        "categories": ordered + extra,
        "provinces": [
            {"name": k, "count": v} for k, v in sorted(provinces.items(), key=lambda kv: -kv[1])
        ],
        "region_total": len(region_names),
        "source_sites": [
            {"name": k, "count": source_cites.get(k, 0)}
            for k in sorted(source_sites, key=lambda n: -source_cites.get(n, 0))
            if source_cites.get(k, 0) > 0
        ][:12],
        "batches": sorted(set(batch_names)),
        "unesco": unesco[:20],
    }


def _knowledge_local() -> Dict[str, Any]:
    """统计本地 evidence.json 外交证据库与长文语料。"""
    out: Dict[str, Any] = {}
    evidence = KNOWLEDGE_DIR / "diplomacy" / "evidence.json"
    if evidence.exists():
        try:
            data = json.loads(evidence.read_text(encoding="utf-8"))
            by_cat = data.get("by_category") or {}
            out["diplomacy_topics"] = sorted(
                ({"name": k, "count": len(v)} for k, v in by_cat.items() if isinstance(v, list)),
                key=lambda item: -item["count"],
            )
            out["diplomacy_evidence_total"] = sum(
                len(v) for v in by_cat.values() if isinstance(v, list)
            )
        except (json.JSONDecodeError, OSError):
            out["diplomacy_topics"] = []
    catalog = KNOWLEDGE_DIR / "longform_corpus" / "catalog_100.json"
    if catalog.exists():
        try:
            data = json.loads(catalog.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out["longform"] = [
                    {"name": k, "count": len(v)} for k, v in data.items() if isinstance(v, list)
                ]
        except (json.JSONDecodeError, OSError):
            out["longform"] = []
    return out


def overview_payload() -> Dict[str, Any]:
    """返回知识库总览；数据不可用时 ok=False 并说明原因。"""
    cached = _cached()
    if cached:
        return cached

    graph = _graph_stats()
    if not graph:
        return {
            "ok": False,
            "reason": "本地图谱资产缺失（ontology/sem_nodes.jsonl），无法统计知识库覆盖范围。",
        }

    report: Dict[str, Any] = {}
    report_path = ONTOLOGY_DIR / "extract_report.json"
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            report = {}

    payload = {
        "ok": True,
        "source": "ontology-assets",
        "graph": graph,
        "local_knowledge": _knowledge_local(),
        "extraction": {
            "entities": report.get("entities"),
            "facts": report.get("facts"),
            "elapsed_sec": report.get("elapsed_sec"),
        },
        "notes": [
            "统计值直接来自仓库内已提交的图谱导出文件，未做任何推测。",
            "门类计数为国家级名录项目数（BELONGS_TO_CATEGORY 关系）。",
        ],
    }
    return _store(payload)

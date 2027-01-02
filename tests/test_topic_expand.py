"""复合主题拆词扩展检索的测试。

覆盖三件事：

1. :func:`api.topic_expand.segment_topic` —— 用图谱词表把复合主题切成真实存在
   的片段（核心回归：「敦煌壁画」必须拆成 ``['敦煌', '壁画']``）。
2. :func:`api.topic_expand.merge_by_coverage` —— 多片段结果合并去重 + 覆盖度排序。
3. :func:`api.kg_shared_fallback.shared_preview_expanded` —— 整串零命中时自动
   展开，整串命中时不展开（不破坏原有行为）。

这些测试全部离线运行，不联网、不调模型。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api import topic_expand  # noqa: E402


# --------------------------------------------------------------------------
# 词表
# --------------------------------------------------------------------------


def test_vocab_built_from_fact_edges_only():
    """词表必须只覆盖可被图谱检索命中的文本。

    Source 节点名（例如《…妇女出行头衣与敦煌壁画、唐俑》）只出现在溯源边上，
    不参与事实检索。若把它算进词表，「敦煌壁画」会被误判为"整串存在"而不再
    拆词，导致整串检索 0 命中的假阴性。
    """
    vocab = topic_expand.get_vocab()
    assert len(vocab) > 0
    assert vocab.total_docs > 0
    # 「敦煌」「壁画」都在事实边的可检索文本里
    assert vocab.has("敦煌")
    assert vocab.has("壁画")
    # 「敦煌壁画」整串不在事实检索可命中的文本里（只在 Source 名里）
    assert not vocab.has("敦煌壁画")


def test_vocab_cached_on_disk(tmp_path, monkeypatch):
    """第二次取词表应命中磁盘缓存（避免每次请求重扫 15 万条边）。"""
    monkeypatch.setenv("KG_VOCAB_CACHE", str(tmp_path / "vocab.pkl"))
    monkeypatch.setenv("KG_NODES_PATH", str(REPO_ROOT / "ontology" / "sem_nodes.jsonl"))
    monkeypatch.setenv("KG_EDGES_PATH", str(REPO_ROOT / "ontology" / "sem_edges.jsonl"))
    topic_expand.clear_vocab_cache()

    first = topic_expand.get_vocab()
    assert (tmp_path / "vocab.pkl").exists()
    assert len(first) > 0

    topic_expand.clear_vocab_cache()
    second = topic_expand.get_vocab()
    assert len(second) == len(first)
    topic_expand.clear_vocab_cache()


# --------------------------------------------------------------------------
# 拆词
# --------------------------------------------------------------------------


def test_segment_topic_splits_compound_theme():
    """核心回归：复合主题必须被拆成图谱里真实存在的片段。"""
    vocab = topic_expand.get_vocab()
    segments = topic_expand.segment_topic("敦煌壁画", vocab=vocab)
    assert segments == ["敦煌", "壁画"]
    for segment in segments:
        assert vocab.has(segment), f"片段 {segment!r} 不在图谱词表里"


def test_segment_topic_keeps_whole_when_exact_entry_exists():
    """图谱里有完整条目时不要拆——过度切分会把主题打散。"""
    vocab = topic_expand.get_vocab()
    for topic in ("年画", "木版年画", "剪纸", "蓝印花布", "龙泉青瓷"):
        segments = topic_expand.segment_topic(topic, vocab=vocab)
        assert segments == [topic], f"{topic} 被错误拆分为 {segments}"


def test_segment_topic_single_token_stays_intact():
    vocab = topic_expand.get_vocab()
    assert topic_expand.segment_topic("敦煌", vocab=vocab) == ["敦煌"]


def test_segment_topic_empty_returns_empty():
    vocab = topic_expand.get_vocab()
    assert topic_expand.segment_topic("", vocab=vocab) == []
    assert topic_expand.segment_topic("   ", vocab=vocab) == []


def test_segment_topic_respects_max_queries():
    vocab = topic_expand.get_vocab()
    segments = topic_expand.segment_topic("敦煌壁画", vocab=vocab, max_queries=1)
    assert len(segments) <= 1


# --------------------------------------------------------------------------
# 覆盖度合并
# --------------------------------------------------------------------------


def test_merge_by_coverage_ranks_multi_segment_hits_first():
    """同时命中多个片段的记录应排在只命中单个片段的记录前面。

    真实的「敦煌壁画」案例里，「石窟寺造像：敦煌、云冈、龙门、大足」这条在
    「敦煌」与「壁画」两次检索中都会命中（名字含敦煌、证据路径含造像·壁画），
    因此覆盖度为 2，应排在只命中「敦煌」的曲子戏之前。
    """
    vocab = topic_expand.get_vocab()
    both = {
        "claim_id": "c1",
        "statement": "石窟寺造像：敦煌、云冈、龙门、大足 — 关联地区：甘肃省",
        "excerpt": "造像·壁画专题",
        "source_title": "石窟寺造像",
    }
    only_one = {
        "claim_id": "c2",
        "statement": "曲子戏 — 申报地区或单位：甘肃省敦煌市",
        "excerpt": "",
        "source_title": "曲子戏",
    }
    merged = topic_expand.merge_by_coverage(
        [("敦煌", [both, only_one]), ("壁画", [both])], vocab=vocab
    )
    assert merged
    assert merged[0]["claim_id"] == "c1"
    assert merged[0]["coverage"] == 2
    assert set(merged[0]["matched_segments"]) == {"敦煌", "壁画"}
    assert merged[1]["claim_id"] == "c2"
    assert merged[1]["coverage"] == 1


def test_merge_by_coverage_dedupes_same_claim():
    vocab = topic_expand.get_vocab()
    record = {"claim_id": "x", "statement": "敦煌壁画相关", "excerpt": "", "source_title": "t"}
    merged = topic_expand.merge_by_coverage(
        [("敦煌", [record]), ("壁画", [dict(record)])], vocab=vocab
    )
    assert len(merged) == 1
    assert merged[0]["coverage"] == 2


def test_merge_by_coverage_respects_limit():
    vocab = topic_expand.get_vocab()
    records = [
        {"claim_id": f"c{i}", "statement": f"敦煌 记录 {i}", "excerpt": "", "source_title": "t"}
        for i in range(10)
    ]
    merged = topic_expand.merge_by_coverage([("敦煌", records)], vocab=vocab, limit=3)
    assert len(merged) == 3


def test_merge_by_coverage_empty_input():
    vocab = topic_expand.get_vocab()
    assert topic_expand.merge_by_coverage([], vocab=vocab) == []
    assert topic_expand.merge_by_coverage([("敦煌", [])], vocab=vocab) == []


def test_coverage_of_counts_matching_segments():
    record = {"statement": "敦煌壁画专题", "excerpt": "", "source_title": "x"}
    assert topic_expand.coverage_of(record, ["敦煌", "壁画"]) == 2
    assert topic_expand.coverage_of(record, ["敦煌", "木版年画"]) == 1
    assert topic_expand.coverage_of(record, []) == 0
    assert topic_expand.coverage_of("not-a-dict", ["敦煌"]) == 0


# --------------------------------------------------------------------------
# 共享图谱扩展检索（不打网络，用 monkeypatch 替换传输层）
# --------------------------------------------------------------------------


@pytest.fixture()
def fake_shared(monkeypatch):
    """替换 shared_preview，模拟共享图谱的整串 CONTAINS 语义。"""
    calls: list[str] = []

    def _fake(topic: str):
        calls.append(topic)
        if topic == "敦煌壁画":
            return {"ok": True, "records": []}          # 整串确实不存在
        if topic == "敦煌":
            return {
                "ok": True,
                "records": [
                    {
                        "claim_id": "c-dunhuang",
                        "statement": "曲子戏 — 申报地区或单位：甘肃省敦煌市",
                        "excerpt": "",
                        "source_url": "https://www.ihchina.cn/project_details/13303.html",
                        "source_title": "曲子戏",
                    }
                ],
            }
        if topic == "壁画":
            return {
                "ok": True,
                "records": [
                    {
                        "claim_id": "c-bihua",
                        "statement": "造像·壁画 — 关联门类：传统美术",
                        "excerpt": "",
                        "source_url": "https://www.ihchina.cn/project_details/1.html",
                        "source_title": "造像·壁画",
                    },
                    {
                        "claim_id": "c-dunhuang",
                        "statement": "曲子戏 — 申报地区或单位：甘肃省敦煌市",
                        "excerpt": "",
                        "source_url": "https://www.ihchina.cn/project_details/13303.html",
                        "source_title": "曲子戏",
                    },
                ],
            }
        return {"ok": True, "records": []}

    monkeypatch.setattr("api.kg_shared_fallback.shared_preview", _fake)
    return calls


def test_expanded_preview_expands_when_exact_misses(fake_shared):
    from api import kg_shared_fallback

    result = kg_shared_fallback.shared_preview_expanded("敦煌壁画")
    assert result is not None
    assert result["ok"] is True
    assert result["expanded"] is True
    assert result["segments"] == ["敦煌", "壁画"]
    assert result["count"] >= 1
    assert "敦煌" in fake_shared and "壁画" in fake_shared


def test_expanded_preview_does_not_expand_when_exact_hits(monkeypatch):
    """整串命中时不得额外发请求——保持原有行为与性能。"""
    from api import kg_shared_fallback

    calls: list[str] = []

    def _fake(topic: str):
        calls.append(topic)
        return {
            "ok": True,
            "records": [
                {
                    "claim_id": "c1",
                    "statement": "佛山木版年画 — 所属门类：传统美术",
                    "excerpt": "",
                    "source_url": "https://www.ihchina.cn/x.html",
                    "source_title": "佛山木版年画",
                }
            ],
        }

    monkeypatch.setattr("api.kg_shared_fallback.shared_preview", _fake)
    result = kg_shared_fallback.shared_preview_expanded("年画")
    assert result["expanded"] is False
    assert result["segments"] == ["年画"]
    assert calls == ["年画"]


def test_expanded_preview_empty_topic_returns_none(monkeypatch):
    from api import kg_shared_fallback

    monkeypatch.setattr(
        "api.kg_shared_fallback.shared_preview", lambda t: {"ok": True, "records": []}
    )
    assert kg_shared_fallback.shared_preview_expanded("") is None
    assert kg_shared_fallback.shared_preview_expanded("   ") is None


def test_shared_graph_rows_uses_expanded_preview(monkeypatch):
    """Ground 用的 shared_graph_rows 必须走扩展检索，否则复合主题仍会卡死。"""
    from api import kg_shared_fallback

    monkeypatch.setattr(
        "api.kg_shared_fallback.shared_preview",
        lambda t: {"ok": True, "records": []},
    )
    monkeypatch.setattr(
        "api.kg_shared_fallback.shared_preview_expanded",
        lambda topic, **kw: {
            "ok": True,
            "expanded": True,
            "segments": ["敦煌", "壁画"],
            "records": [
                {
                    "claim_id": "c1",
                    "statement": "造像·壁画 — 关联门类：传统美术",
                    "excerpt": "",
                    "source_url": "https://www.ihchina.cn/x.html",
                    "source_title": "造像·壁画",
                    "matched_segments": ["壁画"],
                    "coverage": 1,
                }
            ],
        },
    )
    rows, records = kg_shared_fallback.shared_graph_rows("敦煌壁画")
    assert len(rows) == 1
    assert rows[0]["source"] == "https://www.ihchina.cn/x.html"
    assert rows[0]["source_type"] == "本地库"
    assert records and records[0].get("coverage") == 1


def test_shared_graph_rows_skips_records_without_locator(monkeypatch):
    """没有可溯源定位的记录不得变成证据行（fail closed）。"""
    from api import kg_shared_fallback

    monkeypatch.setattr(
        "api.kg_shared_fallback.shared_preview_expanded",
        lambda topic, **kw: {
            "ok": True,
            "segments": ["敦煌"],
            "records": [
                {"claim_id": "c1", "statement": "无来源", "excerpt": "", "source_url": "", "source_title": ""},
                {"claim_id": "c2", "statement": "有来源", "excerpt": "", "source_url": "", "source_title": "曲子戏"},
            ],
        },
    )
    rows, _ = kg_shared_fallback.shared_graph_rows("敦煌壁画")
    assert len(rows) == 1
    assert rows[0]["source"] == "曲子戏"

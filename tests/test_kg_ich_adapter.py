"""Obsidian 非遗图谱 → 前端 KG 接口适配层测试（只读、fail-closed）。"""

from __future__ import annotations

import pytest

from api import kg_ich_adapter as adapter


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def single(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _QueryDriver:
    """按查询文本分派行数据。"""

    def __init__(self, detect=1, stats=None, rows=None, error=None):
        self.detect = detect
        self.stats = stats or {"entities": 10, "claims": 2, "spans": 1, "sources": 3}
        self.rows = rows or []
        self.error = error
        self.sessions = []

    def session(self, **kwargs):
        assert kwargs.get("default_access_mode") == adapter._READ_ACCESS
        sess = _QuerySession(self)
        self.sessions.append(sess)
        return sess


class _QuerySession:
    def __init__(self, owner):
        self.owner = owner
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, query, params=None):
        self.calls.append((query, params))
        if self.owner.error:
            raise self.owner.error
        if query == adapter._ICH_DETECT_QUERY:
            return _Result([{"c": self.owner.detect}])
        if query == adapter._ICH_STATS_QUERY:
            return _Result([self.owner.stats])
        if query in (adapter._ICH_ALL_QUERY, adapter._ICH_PREVIEW_QUERY):
            return _Result(self.owner.rows)
        raise AssertionError(f"unexpected query: {query[:80]}")


def _sample_row(**overrides):
    row = {
        "subject": "苏绣",
        "subject_uri": "https://ich-kb.local/data/project/suxiu",
        "subject_url": "https://www.ihchina.cn/project_details/12388.html",
        "predicate": "HAS_INHERITOR",
        "object": "姚建萍",
        "object_uri": "https://ich-kb.local/data/inheritor/yaojianping",
        "object_url": None,
        "evidence_note": "01 门类/06 传统美术/苏绣.md",
        "evidence_section": "传承人与手艺人",
        "evidence_excerpt": "| 姚建萍 | 女 | 汉族 | 江苏省苏州市 |",
        "note_title": "苏绣",
        "note_url": None,
    }
    row.update(overrides)
    return row


def test_is_ich_graph_detects_sem_entity():
    assert adapter.is_ich_graph(_QueryDriver(detect=1)) is True
    assert adapter.is_ich_graph(_QueryDriver(detect=0)) is False
    assert adapter.is_ich_graph(None) is False


def test_is_ich_graph_falls_back_on_error():
    assert adapter.is_ich_graph(_QueryDriver(error=RuntimeError("boom"))) is False


def test_overview_maps_to_frontend_stats_and_records():
    driver = _QueryDriver(stats={"entities": 24030, "claims": 48549, "spans": 45160, "sources": 6090},
                          rows=[_sample_row()])
    data = adapter.retrieve_ich_overview(driver, limit=1000)
    assert data["stats"] == {
        "Claim": 48549,
        "CulturalElement": 24030,
        "EvidenceSpan": 45160,
        "Source": 6090,
    }
    assert data["total"] == 1
    rec = data["records"][0]
    assert set(rec) == set(adapter._row_to_record(_sample_row()))
    assert rec["statement"] == "苏绣 — 代表性传承人：姚建萍"
    assert rec["excerpt"] == "| 姚建萍 | 女 | 汉族 | 江苏省苏州市 |"
    assert rec["source_title"] == "苏绣"
    assert rec["source_url"] == "https://www.ihchina.cn/project_details/12388.html"
    assert rec["claim_id"].startswith("ich:c:")
    assert rec["span_id"].startswith("ich:span:")
    assert rec["claim_case_id"] == adapter.KG_CASE_ID
    assert rec["hop_count"] == 0
    api_rows = adapter.ich_records_to_api_rows(data["records"])
    assert api_rows[0]["claim_id"] == rec["claim_id"]
    assert "claim_case_id" not in api_rows[0]


def test_internal_uri_is_never_exposed_as_source_url():
    rec = adapter._row_to_record(_sample_row(
        subject_url="https://ich-kb.local/data/project/suxiu",
        note_url=None,
        object_url=None,
    ))
    assert rec["source_url"] == ""


def test_preview_filters_by_topic_and_dedups():
    rows = [_sample_row(), _sample_row(), _sample_row(subject="京剧", predicate="BELONGS_TO_CATEGORY",
                                                     object="传统戏剧", evidence_excerpt="")]
    driver = _QueryDriver(rows=rows)
    result = adapter.retrieve_ich_preview(driver, topic="苏绣")
    assert len(result) == 2
    assert result[1]["statement"].startswith("京剧")
    assert result[1]["excerpt"] == ""
    assert driver.sessions[0].calls[0][1]["topic"] == "苏绣"


@pytest.mark.parametrize("limit", [0, -1, 2001, True, "10"])
def test_limit_validation(limit):
    with pytest.raises(ValueError):
        adapter.retrieve_ich_overview(_QueryDriver(), limit=limit)
    with pytest.raises(ValueError):
        adapter.retrieve_ich_preview(_QueryDriver(), topic="苏绣", limit=limit)

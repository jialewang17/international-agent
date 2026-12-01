"""KG-1A tests for :mod:`api.kg_suzhou_reader`.

All tests use an injected FakeDriver / FakeSession / FakeResult — no real
Neo4j (AuraDB) connection, no model call, no network access. Fixtures are
real public records from the reviewed suxiu-mini-v1 deliverables
(``KG0_SUXIU_ASSETS/suxiu_mini_facts_v1.json``, SHA-256 verified at KG-0):
``sx:c:004`` (沈寿创制仿真绣), ``sx:c:004b`` (仿真绣吸收西画明暗透视),
``sx:c:116`` (沈寿得夫余觉之助), ``sx:c:118`` (《耶稣像》获一等奖).
"""

from __future__ import annotations

import builtins
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

import api.kg_suzhou_reader as kg
from api.evidence_adapter import build_evidence_pack, evidence_id_for, source_id_for
from api.kg_suzhou_reader import (
    GRAPH_CASE_ID,
    GRAPH_RECORDS_QUERY,
    KgDataError,
    KgUsageError,
    enrich_pack_with_graph,
    graph_records_to_rows,
    retrieve_graph_records,
)
from api.schemas import EvidenceItem, EvidencePack, EvidenceSpan, Source


# ---------------------------------------------------------------------------
# Fixtures — verbatim public records from the KG-0 deliverable
# ---------------------------------------------------------------------------

_URL_ICH = "https://www.ihchina.cn/project_details/13978/"
_URL_DFZB = (
    "https://dfzb.suzhou.gov.cn/dfzb/szdq/201812/"
    "84bb1cd237544d82968713e9464bd3dd.shtml"
)
_TITLE_ICH = "中国非物质文化遗产网·苏绣"
_TITLE_DFZB = "苏州市地方志·苏州的文化艺术——苏绣"


def _fixture_rows() -> List[Dict[str, Any]]:
    """Real records with their real hop distances from sx:suxiu:
    sx:fangzhen=1 hop, sx:shen=2 hops, sx:work_yesu=3 hops."""
    return [
        {
            "claim_id": "sx:c:004b",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": "仿真绣吸收西方绘画的明暗与透视表现方法",
            "span_id": "sx:span:004b",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "吸收西画讲究明暗和透视的优点",
            "graph_source_id": "sx:src:sz2018",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_DFZB,
            "source_title": _TITLE_DFZB,
            "about_entity_id": "sx:fangzhen",
            "hop_count": 1,
        },
        {
            "claim_id": "sx:c:004",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": "沈寿创制仿真绣",
            "span_id": "sx:span:004",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "沈寿创\"仿真绣\"",
            "graph_source_id": "sx:src:ich",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_ICH,
            "source_title": _TITLE_ICH,
            "about_entity_id": "sx:shen",
            "hop_count": 2,
        },
        {
            "claim_id": "sx:c:116",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": "沈寿得夫余觉之助，吸收西洋画明暗透视优点创“仿真绣”",
            "span_id": "sx:span:116",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "得夫余觉之助，吸收西洋画讲究明暗和透视的优点，创“仿真绣”",
            "graph_source_id": "sx:src:sz2018",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_DFZB,
            "source_title": _TITLE_DFZB,
            "about_entity_id": "sx:shen",
            "hop_count": 2,
        },
        {
            "claim_id": "sx:c:118",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": "沈寿作品《耶稣像》获巴拿马太平洋万国博览会一等奖，"
            "是中国第一幅获万国博览会一等奖的刺绣作品",
            "span_id": "sx:span:118",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "沈寿刺绣作品《耶稣像》参加在美国旧金山举行的巴拿马——太平洋万国博览会，"
            "荣获一等奖，这是中国第一幅获万国博览会一等奖的刺绣作品",
            "graph_source_id": "sx:src:sz2018",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_DFZB,
            "source_title": _TITLE_DFZB,
            "about_entity_id": "sx:work_yesu",
            "hop_count": 3,
        },
    ]


# ---------------------------------------------------------------------------
# Fake Neo4j objects (in-memory, read-only)
# ---------------------------------------------------------------------------


class FakeResult:
    def __init__(self, driver: "FakeDriver", rows: List[Dict[str, Any]]) -> None:
        self._driver = driver
        self._rows = list(rows)
        self.iterated = False

    def __iter__(self):
        self.iterated = True
        return iter(self._rows)


class FakeSession:
    def __init__(self, driver: "FakeDriver", **session_kwargs: Any) -> None:
        self.driver = driver
        self.session_kwargs = dict(session_kwargs)
        self.run_calls: List[Tuple[str, Optional[Dict[str, Any]]]] = []
        self.results: List[FakeResult] = []
        self.closed = False

    def __enter__(self) -> "FakeSession":
        self.driver.opened_sessions.append(self)
        return self

    def __exit__(self, *exc: Any) -> bool:
        self.closed = True
        return False

    def run(self, query: str, params: Optional[Dict[str, Any]] = None) -> FakeResult:
        self.run_calls.append((query, params))
        rows = self.driver.rows_factory() if self.driver.rows_factory else []
        result = FakeResult(self.driver, rows)
        self.results.append(result)
        return result


class FakeDriver:
    def __init__(self, rows_factory=None) -> None:
        self.rows_factory = rows_factory
        self.sessions: List[FakeSession] = []
        self.opened_sessions: List[FakeSession] = []

    def session(self, **session_kwargs: Any) -> FakeSession:
        s = FakeSession(self, **session_kwargs)
        self.sessions.append(s)
        return s


@pytest.fixture
def driver() -> FakeDriver:
    return FakeDriver(rows_factory=_fixture_rows)


def _retrieve(driver: FakeDriver, **kwargs: Any) -> List[Dict[str, Any]]:
    kwargs.setdefault("topic", "苏绣")
    return retrieve_graph_records(driver, **kwargs)


# ---------------------------------------------------------------------------
# 1–3: session mechanics, read-only query, fixed parameters
# ---------------------------------------------------------------------------


def test_1_suzhou_topic_opens_read_session_and_consumes_result(driver):
    records = _retrieve(driver)

    assert len(records) == 4
    assert len(driver.opened_sessions) == 1
    session = driver.opened_sessions[0]
    assert session.session_kwargs["default_access_mode"] == "READ"
    assert session.session_kwargs["database"] == "neo4j"
    assert session.closed is True
    assert session.results and session.results[0].iterated is True


def test_2_query_is_read_only(driver):
    _retrieve(driver)
    query = driver.opened_sessions[0].run_calls[0][0]

    assert query == GRAPH_RECORDS_QUERY  # the fixed constant is what actually runs
    assert kg._WRITE_KEYWORD_RE.search(query) is None
    for forbidden in ("MERGE", "CREATE", "DELETE", "DETACH", "DROP", "SET ", "CALL"):
        assert forbidden not in query


def test_3_query_uses_parameters_only(driver):
    _retrieve(driver)
    query, params = driver.opened_sessions[0].run_calls[0]

    assert params == {"root_id": "sx:suxiu", "case_id": "suxiu-mini-v1", "limit": 40}
    # no literal ids / case ids / topic smuggled into the query text
    assert "sx:suxiu" not in query
    assert "suxiu-mini-v1" not in query
    assert "苏绣" not in query
    for param_name in ("$root_id", "$case_id", "$limit"):
        assert param_name in query


def test_3b_limit_bounds_are_enforced():
    for bad in (0, 41, -1, "40", 40.0, True, None):
        with pytest.raises(KgUsageError):
            retrieve_graph_records(FakeDriver(), topic="苏绣", limit=bad)
    with pytest.raises(KgUsageError):
        retrieve_graph_records(None, topic="苏绣")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 4: non-Suzhou topics never touch the graph
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("topic", ["敦煌壁画", "光伏产业扶贫", "刺绣通史", "敦煌刺绣纹样研究", ""])
def test_4_non_suzhou_topics_return_empty_without_session(topic):
    d = FakeDriver(rows_factory=_fixture_rows)
    assert retrieve_graph_records(d, topic=topic) == []
    assert d.sessions == [] and d.opened_sessions == []


def test_4b_suzhou_topic_variants_match(driver):
    for topic in ("苏绣", "苏州刺绣", "Suzhou Embroidery", "讲好苏绣故事"):
        d = FakeDriver(rows_factory=_fixture_rows)
        assert retrieve_graph_records(d, topic=topic), topic


# ---------------------------------------------------------------------------
# 5–6: traversal depth coverage and full field mapping
# ---------------------------------------------------------------------------


def test_5_multi_hop_claims_retrieved_in_order(driver):
    records = _retrieve(driver)

    by_claim = {r["claim_id"]: r for r in records}
    # 沈寿(2跳)、仿真绣(1跳)、作品《耶稣像》(3跳) claims all enter the result
    assert by_claim["sx:c:004b"]["hop_count"] == 1
    assert by_claim["sx:c:004"]["hop_count"] == 2
    assert by_claim["sx:c:116"]["hop_count"] == 2
    assert by_claim["sx:c:118"]["hop_count"] == 3
    assert [r["claim_id"] for r in records] == [
        "sx:c:004b", "sx:c:004", "sx:c:116", "sx:c:118",
    ]  # deterministic: hop_count ASC, claim_id ASC


def test_6_full_field_mapping(driver):
    records = _retrieve(driver)
    rec = {r["claim_id"]: r for r in records}["sx:c:004"]

    assert set(rec.keys()) == set(kg._RECORD_FIELDS)
    assert rec["statement"] == "沈寿创制仿真绣"
    assert rec["span_id"] == "sx:span:004"
    assert rec["excerpt"] == "沈寿创\"仿真绣\""
    assert rec["graph_source_id"] == "sx:src:ich"
    assert rec["source_url"] == _URL_ICH
    assert rec["source_title"] == _TITLE_ICH
    assert rec["about_entity_id"] == "sx:shen"
    assert rec["claim_case_id"] == rec["span_case_id"] == rec["source_case_id"] == GRAPH_CASE_ID


# ---------------------------------------------------------------------------
# 7–9: ID separation and determinism
# ---------------------------------------------------------------------------


def _pack_from_records(records):
    return build_evidence_pack(graph_records_to_rows(records))


def test_7_graph_claim_id_never_becomes_runtime_evidence_id(driver):
    records = _retrieve(driver)
    pack = enrich_pack_with_graph(_pack_from_records(records), records)

    graph_ids = {r["claim_id"] for r in records}
    for item in pack.items:
        assert item.evidence_id.startswith("ev_")
        assert item.evidence_id not in graph_ids
    for source in pack.sources:
        assert source.source_id.startswith("src_")
    assert pack.evidence_pack_id.startswith("ep_")
    # the computed evidence id for sx:c:004 is derived from content, not id
    rec = {r["claim_id"]: r for r in records}["sx:c:004"]
    expected = evidence_id_for(source_id_for(rec["source_url"]), rec["statement"])
    assert any(i.evidence_id == expected for i in pack.items)


def test_8_ids_stable_and_pack_id_order_independent(driver):
    records = _retrieve(driver)
    pack_a = _pack_from_records(records)
    pack_b = _pack_from_records(list(reversed(records)))
    pack_c = _pack_from_records(records)  # same input rebuilt

    assert pack_a.evidence_pack_id == pack_b.evidence_pack_id == pack_c.evidence_pack_id
    ids_a = [i.evidence_id for i in sorted(pack_a.items, key=lambda i: i.evidence_id)]
    ids_c = [i.evidence_id for i in sorted(pack_c.items, key=lambda i: i.evidence_id)]
    assert ids_a == ids_c


def test_9_same_graph_source_maps_to_one_canonical_source(driver):
    records = _retrieve(driver)
    pack = enrich_pack_with_graph(_pack_from_records(records), records)

    dfzb_records = [r for r in records if r["source_url"] == _URL_DFZB]
    assert len(dfzb_records) == 3  # 004b / 116 / 118
    canonical = source_id_for(_URL_DFZB)
    assert sum(1 for s in pack.sources if s.source_id == canonical) == 1
    assert sum(1 for i in pack.items if i.source_id == canonical) == 3
    assert len({r["graph_source_id"] for r in dfzb_records}) == 1  # one graph source


# ---------------------------------------------------------------------------
# 10–11: provenance retention
# ---------------------------------------------------------------------------


def test_10_same_statement_from_two_urls_keeps_both_sources():
    statement = "仿真绣吸收西方绘画的明暗与透视表现方法"
    records = [
        {
            "claim_id": "sx:c:004b",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": statement,
            "span_id": "sx:span:004b",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "吸收西画讲究明暗和透视的优点",
            "graph_source_id": "sx:src:sz2018",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_DFZB,
            "source_title": _TITLE_DFZB,
            "about_entity_id": "sx:fangzhen",
            "hop_count": 1,
        },
        {
            "claim_id": "sx:c:004b2",
            "claim_case_id": GRAPH_CASE_ID,
            "statement": statement,
            "span_id": "sx:span:004b2",
            "span_case_id": GRAPH_CASE_ID,
            "excerpt": "吸收西画讲究明暗和透视的优点",
            "graph_source_id": "sx:src:ich",
            "source_case_id": GRAPH_CASE_ID,
            "source_url": _URL_ICH,
            "source_title": _TITLE_ICH,
            "about_entity_id": "sx:fangzhen",
            "hop_count": 1,
        },
    ]
    pack = _pack_from_records(records)

    assert len(pack.items) == 2
    assert len(pack.sources) == 2
    assert len({i.evidence_id for i in pack.items}) == 2
    assert {s.source_id for s in pack.sources} == {
        source_id_for(_URL_DFZB),
        source_id_for(_URL_ICH),
    }


def test_11_excerpt_verbatim_as_span_text_no_offsets(driver):
    records = _retrieve(driver)
    pack = enrich_pack_with_graph(_pack_from_records(records), records)

    spans_by_id = {
        sp.span_id: sp
        for item in pack.items
        for sp in item.spans
    }
    assert {sp.span_id for sp in spans_by_id.values()} == {
        "sx:span:004b", "sx:span:004", "sx:span:116", "sx:span:118",
    }
    for rec in records:
        span = spans_by_id[rec["span_id"]]
        assert span.text == rec["excerpt"]  # verbatim, unmodified
        assert span.start is None and span.end is None
        assert span.source_id == source_id_for(rec["source_url"])


# ---------------------------------------------------------------------------
# 12: fact-verification boundary
# ---------------------------------------------------------------------------


def test_12_verified_flag_never_elevates_fact_verification(driver):
    records = _retrieve(driver)
    assert all("verified" not in r for r in records)  # graph audit fields stay in the graph

    pack = enrich_pack_with_graph(_pack_from_records(records), records)
    dumped = str(pack.model_dump(mode="json"))
    assert pack.status == "ready"
    assert "verified" not in dumped.lower()
    assert "FACT_VERIFIED" not in dumped
    # the reader's public API introduces no verification-status vocabulary
    assert not any("VERIF" in name.upper() for name in kg.__all__)


# ---------------------------------------------------------------------------
# 13: fail-closed data validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutate, reason",
    [
        (lambda r: r.pop("source_url"), "missing source_url"),
        (lambda r: r.update(claim_case_id="other-case"), "cross case claim"),
        (lambda r: r.update(span_case_id="suxiu-mini-v2"), "cross case span"),
        (lambda r: r.update(excerpt="   "), "blank excerpt"),
        (lambda r: r.update(statement=""), "blank statement"),
        (lambda r: r.update(source_title=None), "missing source_title"),
        (lambda r: r.update(source_url="http://dfzb.suzhou.gov.cn/x"), "not https"),
        (lambda r: r.update(source_url="https://evil.example.com/x"), "disallowed domain"),
        (
            lambda r: r.update(source_url="https://user:pw@dfzb.suzhou.gov.cn/x"),
            "url userinfo",
        ),
        (lambda r: r.update(claim_id="CLAIM:004"), "bad claim id"),
        (lambda r: r.update(span_id="sx:evidence:004b"), "bad span id"),
        (lambda r: r.update(graph_source_id="sx:doc:ich"), "bad source id"),
        (lambda r: r.update(about_entity_id="sx:c:004"), "entity id is a claim id"),
        (lambda r: r.update(about_entity_id="https://x"), "bad entity id"),
        (lambda r: r.update(hop_count=4), "hop beyond depth"),
        (lambda r: r.update(hop_count=-1), "negative hop"),
        (lambda r: r.update(hop_count="1"), "non-int hop"),
        (lambda r: r.update(hop_count=True), "bool hop"),
        (lambda r: r.pop("hop_count"), "missing hop_count"),
    ],
)
def test_13_invalid_records_fail_closed(mutate, reason):
    row = dict(_fixture_rows()[0])
    mutate(row)
    d = FakeDriver(rows_factory=lambda: [row])
    with pytest.raises(KgDataError):
        _retrieve(d)


def test_13b_duplicate_claim_id_dedup_and_conflict():
    rows = _fixture_rows()
    dup = dict(rows[0])
    dup["about_entity_id"] = "sx:suxiu"  # same claim reachable from the root too
    dup["hop_count"] = 0
    d = FakeDriver(rows_factory=lambda: rows + [dup])
    records = _retrieve(d)  # identity identical -> dedup, keep lowest hop
    assert len(records) == 4
    rec = [r for r in records if r["claim_id"] == "sx:c:004b"][0]
    assert rec["hop_count"] == 0  # merged to the shortest path

    conflict = dict(rows[0])
    conflict["excerpt"] = "不同来源的同 id 片段"  # same claim_id, different content
    d2 = FakeDriver(rows_factory=lambda: rows + [conflict])
    with pytest.raises(KgDataError, match="conflicting graph records"):
        _retrieve(d2)


def test_13c_enrich_fails_closed_without_matching_canonical_objects(driver):
    records = _retrieve(driver)
    pack = _pack_from_records(records)

    # unknown source URL -> canonical Source absent -> error (never ignored)
    orphan_source = dict(_fixture_rows()[0])
    orphan_source["source_url"] = "https://www.ihchina.cn/project_details/99999/"
    with pytest.raises(KgDataError, match="Source"):
        enrich_pack_with_graph(pack, [orphan_source])

    # known source, unknown statement -> canonical EvidenceItem absent -> error
    orphan_item = dict(_fixture_rows()[0])
    orphan_item["statement"] = "图谱里有一句而 pack 里没有的陈述"
    orphan_item["span_id"] = "sx:span:999"
    with pytest.raises(KgDataError, match="EvidenceItem"):
        enrich_pack_with_graph(pack, [orphan_item])


def test_13d_span_and_title_conflicts_fail_closed(driver):
    records = _retrieve(driver)
    pack = enrich_pack_with_graph(_pack_from_records(records), records)  # spans attached

    same_span_other_text = dict(records[0])
    same_span_other_text["excerpt"] = "另一个来源片段却用了同一个 span_id"
    with pytest.raises(KgDataError, match="conflicting span_id"):
        enrich_pack_with_graph(pack, [same_span_other_text])

    # same span + same content -> idempotent skip, no duplicate
    enriched_twice = enrich_pack_with_graph(pack, records)
    total_spans = sum(len(i.spans) for i in enriched_twice.items)
    assert total_spans == sum(len(i.spans) for i in pack.items)

    # conflicting source title on a fresh (untitled) pack -> error
    fresh = _pack_from_records(records)
    fresh = fresh.model_copy(
        update={
            "sources": [
                s.model_copy(update={"title": "手工填过的标题"}) if s.uri == _URL_DFZB else s
                for s in fresh.sources
            ]
        }
    )
    with pytest.raises(KgDataError, match="source_title conflict"):
        enrich_pack_with_graph(fresh, [r for r in records if r["source_url"] == _URL_DFZB])


# ---------------------------------------------------------------------------
# 14: no network at runtime / import-time laziness / missing-driver fallback
#
# S0-2A-R1: this test no longer mutates process-global module identity.
# Reloading the reader (or deleting it from sys.modules) rebinds its classes and
# functions to new objects, so the module-level `from ... import KgDataError`
# aliases in this file would stop matching the exceptions actually raised by
# later tests. Import-time laziness is verified in a fresh subprocess (14a),
# and the "driver missing" fallback by a scoped import blocker (14b).
# ---------------------------------------------------------------------------


def test_14_module_and_tests_never_touch_network(monkeypatch):
    def _no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network access attempted during offline test")

    monkeypatch.setattr(socket, "socket", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(socket, "getaddrinfo", _no_network)

    # Use the already-imported KG Reader module as-is; no reload, no sys.modules
    # deletion, no globals() re-binding. The network ban above still applies to
    # the entire call chain (reader -> adapter -> schema construction).
    d = FakeDriver(rows_factory=_fixture_rows)
    records = retrieve_graph_records(d, topic="苏绣")
    rows = graph_records_to_rows(records)
    pack = enrich_pack_with_graph(build_evidence_pack(rows), records)

    # FakeDriver / read-only query / result assertions (kept from the original
    # offline contract; no assertion is removed by this fix).
    assert len(records) == 4
    assert len(d.opened_sessions) == 1
    session = d.opened_sessions[0]
    assert session.run_calls and session.run_calls[0][0] == GRAPH_RECORDS_QUERY
    assert kg._WRITE_KEYWORD_RE.search(session.run_calls[0][0]) is None
    assert session.session_kwargs["default_access_mode"] == "READ"
    assert session.closed is True
    assert session.results and session.results[0].iterated is True
    assert len(pack.items) == 4
    # NOTE: no assertion about "neo4j" being absent from sys.modules here.
    # _read_access_mode() may import the installed driver on demand; that is a
    # module import, NOT a database connection. Import-time laziness is covered
    # by test_14a, and the fallback path by test_14b.


def test_14a_reader_import_does_not_eagerly_import_neo4j():
    """Fresh interpreter: importing the reader must not import the driver.

    Runs in a separate Python process so the result cannot be polluted by
    imports already performed by the parent pytest process. The child inherits
    the offline launcher's blanked credentials / GATE_B_ENABLE_LIVE=0 and adds
    an audit hook that forbids socket activity during import.
    """
    script = """
import sys

def forbid_network(event, args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.sendto",
    }:
        raise AssertionError("Network access is forbidden: " + event)

sys.addaudithook(forbid_network)

assert "neo4j" not in sys.modules
assert "api.kg_suzhou_reader" not in sys.modules

import api.kg_suzhou_reader

assert "neo4j" not in sys.modules
"""

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_14b_read_access_mode_without_neo4j_uses_read_fallback(monkeypatch):
    """Simulate a missing driver inside this test only (no real uninstall).

    This is a *simulated* dependency-absent fallback check, not a claim that
    the environment genuinely has no Neo4j driver installed.
    """
    import api.kg_suzhou_reader as kg_module

    original_import = builtins.__import__

    def blocked_import(
        name,
        globals=None,
        locals=None,
        fromlist=(),
        level=0,
    ):
        if name == "neo4j" or name.startswith("neo4j."):
            raise ModuleNotFoundError(
                "No module named 'neo4j'",
                name="neo4j",
            )

        return original_import(
            name, globals, locals, fromlist, level
        )

    with monkeypatch.context() as m:
        m.setattr(
            builtins, "__import__", blocked_import
        )
        assert kg_module._read_access_mode() == "READ"


# ---------------------------------------------------------------------------
# 15: canonical adapter behavior untouched
# ---------------------------------------------------------------------------


def test_15_build_evidence_pack_default_behavior_unaffected():
    legacy = [
        {"category": "culture", "statement": "沈寿创制仿真绣", "source": _URL_ICH},
        {
            "category": "culture",
            "statement": "仿真绣吸收西方绘画的明暗与透视表现方法",
            "source": _URL_DFZB,
            "source_type": "本地库",
            "retrieval": "任意检索通道描述",
        },
    ]
    pack = build_evidence_pack(legacy)

    assert pack.status == "ready"
    assert all(item.spans == [] for item in pack.items)  # legacy rows never get spans
    assert all(source.title == "" for source in pack.sources)
    assert all(source.source_type in ("", "本地库") for source in pack.sources)
    # unknown columns are still ignored, ids are still content-addressed
    assert pack.items[0].evidence_id == evidence_id_for(
        source_id_for(_URL_ICH), "沈寿创制仿真绣"
    )


# ---------------------------------------------------------------------------
# enrich: title fill / identity invariants / input immutability
# ---------------------------------------------------------------------------


def test_enrich_fills_source_title_and_keeps_all_ids_constant(driver):
    records = _retrieve(driver)
    base = _pack_from_records(records)
    before = base.model_dump(mode="json")

    enriched = enrich_pack_with_graph(base, records)

    assert enriched.evidence_pack_id == base.evidence_pack_id
    assert enriched.status == base.status == "ready"
    for item in enriched.items:
        assert item.evidence_id and item.statement
    titles = {s.source_id: s.title for s in enriched.sources}
    assert titles[source_id_for(_URL_ICH)] == _TITLE_ICH
    assert titles[source_id_for(_URL_DFZB)] == _TITLE_DFZB
    # input pack is never mutated in place
    assert base.model_dump(mode="json") == before
    assert all(item.spans == [] for item in base.items)
    assert all(source.title == "" for source in base.sources)


def test_retrieve_returns_fresh_copies_per_call(driver):
    first = _retrieve(driver)
    second = _retrieve(driver)
    assert first == second
    assert first[0] is not second[0]
    first[0]["statement"] = "篡改不影响下一次检索"
    assert second[0]["statement"] != "篡改不影响下一次检索"


# ---------------------------------------------------------------------------
# 16–18: KG-1A 收尾修复 —— provenance 一致性回归
#
# 以下三个测试各自复现一个旧实现的缺陷场景（旧行为均已在收尾报告里以
# 修复前代码实测取证），再断言修复后的 fail-closed / 无损行为。
# ---------------------------------------------------------------------------


def test_16_same_canonical_source_with_two_titles_fails_closed():
    """回归 1：同一 canonical Source 的两个不同 source_title。

    旧实现：``title_updates[source_id] = record["source_title"]`` 逐条覆盖，
    同一 URL 的两条记录给出不同标题时**静默取最后一条**（实测
    ``resulting_title == "另一个完全不同的标题"``，无异常）。
    修复后：必须在第二条记录处抛 :class:`KgDataError`，绝不替调用方选标题。
    """
    rows = _fixture_rows()
    first = dict(rows[0])  # sx:c:004b -> DFZB
    second = dict(rows[2])  # sx:c:116  -> 同一 DFZB URL
    assert first["source_url"] == second["source_url"]
    second["source_title"] = "苏州市地方志·另一个标题"

    pack = build_evidence_pack(graph_records_to_rows([first, second]))
    with pytest.raises(KgDataError) as excinfo:
        enrich_pack_with_graph(pack, [first, second])

    message = str(excinfo.value)
    assert "source_title" in message
    # 两个冲突值都被报出来，证明没有静默选中其中之一
    assert first["source_title"] in message
    assert second["source_title"] in message
    assert source_id_for(first["source_url"]) in message

    # 正向对照：同一 URL、标题一致时正常写入，说明上面拦的是“冲突”而非“多记录”
    same_title = dict(second)
    same_title["source_title"] = first["source_title"]
    ok = enrich_pack_with_graph(
        build_evidence_pack(graph_records_to_rows([first, same_title])),
        [first, same_title],
    )
    titles = {s.source_id: s.title for s in ok.sources}
    assert titles[source_id_for(first["source_url"])] == first["source_title"]


def test_17_shared_span_id_across_two_items_is_not_silently_dropped():
    """回归 2：两个不同 EvidenceItem 共用同一 span_id（source/excerpt 相同）。

    旧实现：``span_index`` 的键只有 ``span_id``，值是 ``(source_id, text)``；
    第二条记录命中相同值后直接 ``continue``，第二个 EvidenceItem **永远拿不到
    span**（实测 ``total_spans == 1``，其中一个 item 的 ``spans == []``）。
    修复后：span 身份包含 ``evidence_id``，两个 item 都要挂上该 span。
    """
    rows = _fixture_rows()
    first = dict(rows[1])  # sx:c:004  沈寿创制仿真绣
    second = dict(rows[2])  # sx:c:116  沈寿得夫余觉之助
    # 不同 statement -> 不同 evidence_id；共享同一 DFZB span（同源同片段）
    second["span_id"] = first["span_id"]
    second["excerpt"] = first["excerpt"]
    second["source_url"] = first["source_url"]
    second["source_title"] = first["source_title"]
    second["graph_source_id"] = first["graph_source_id"]

    records = [first, second]
    pack = enrich_pack_with_graph(_pack_from_records(records), records)

    assert len(pack.items) == 2
    assert len({i.evidence_id for i in pack.items}) == 2
    assert all(item.spans for item in pack.items)  # 旧实现这里有一个空列表
    assert sum(len(i.spans) for i in pack.items) == 2
    for item in pack.items:
        span = item.spans[0]
        assert span.span_id == first["span_id"]
        assert span.source_id == item.source_id == source_id_for(first["source_url"])
        assert span.text == first["excerpt"]

    # 幂等：同一批记录再跑一次不会重复挂载
    again = enrich_pack_with_graph(pack, records)
    assert sum(len(i.spans) for i in again.items) == 2

    # 同一 span_id 但 excerpt 不同 -> 仍是冲突（身份包含 excerpt）
    other_text = dict(second)
    other_text["excerpt"] = "同 id 却换了片段文本"
    with pytest.raises(KgDataError, match="conflicting span_id"):
        enrich_pack_with_graph(pack, [other_text])


def test_18_existing_span_source_must_match_owning_item():
    """回归 3：已有 EvidenceSpan.source_id 与所属 EvidenceItem.source_id 不一致。

    旧实现：索引已有 span 时只记录 ``(span.source_id, span.text)``，从不与
    ``item.source_id`` 比对，跨来源 span 被原样接受（实测 ``NO_ERROR``）。
    修复后：无论本次是否传入记录，pack 级 provenance 不变式先被校验。
    """
    item_source = source_id_for(_URL_ICH)
    foreign_source = source_id_for(_URL_DFZB)
    assert item_source != foreign_source

    bad_item = EvidenceItem(
        evidence_id="ev_manual",
        source_id=item_source,
        statement="手工构造的条目",
        spans=[
            EvidenceSpan(
                span_id="sx:span:bad",
                source_id=foreign_source,  # 与所属 item 不一致
                text="跨来源片段",
            )
        ],
    )
    bad_pack = EvidencePack(
        evidence_pack_id="ep_manual",
        items=[bad_item],
        sources=[
            Source(source_id=item_source, uri=_URL_ICH),
            Source(source_id=foreign_source, uri=_URL_DFZB),
        ],
    )

    # records 为空也必须拒绝：这是 pack 自身的一致性，不是记录驱动
    with pytest.raises(KgDataError, match="inconsistent provenance"):
        enrich_pack_with_graph(bad_pack, [])

    # 正向对照：span 与 item 同源时正常通过且不被改写
    good_pack = bad_pack.model_copy(
        update={
            "items": [
                bad_item.model_copy(
                    update={
                        "spans": [
                            bad_item.spans[0].model_copy(update={"source_id": item_source})
                        ]
                    }
                )
            ]
        }
    )
    out = enrich_pack_with_graph(good_pack, [])
    assert out.evidence_pack_id == "ep_manual"
    assert out.items[0].spans[0].source_id == item_source


# ---------------------------------------------------------------------------
# 19: KG-1A 最终收尾 —— 输入 pack 自带的 span_id provenance 冲突
#
# 规则（ChatGPT 最终确定，不再变更）：
#   1. 同 span_id + 同来源 + 同 excerpt -> 可支持多个不同 EvidenceItem；
#   2. 同 span_id + 不同来源或不同 excerpt -> KgDataError；
#   3. 冲突来自输入 pack 还是本次 records，一律拒绝；
#   4. 同一 EvidenceItem 重复 enrich 同一片段，不产生重复 span。
# 本测试覆盖规则 3 的「来自输入 pack」这一支（records 恒为 []）。
# ---------------------------------------------------------------------------


def test_19_preexisting_span_id_conflicting_provenance_fails_closed():
    """回归 4：输入 EvidencePack 已存在同 span_id、不同 provenance。

    旧实现：扫描已有 span 时只做 ``setdefault(...).add(...)``，把
    ``(source_id, text)`` 当成"多个并列值"直接塞进字典，从不检查同一
    ``span_id`` 是否已被别的 provenance 占用；因此下面两种 pack 都被
    静默接受（实测均为 ``NO_ERROR``，且两条 span 原样返回）。
    修复后：扫描阶段即抛 ``KgDataError("pack already contains conflicting
    span_id ...")``，且不依赖本次是否传入 records（此处 ``records=[]``）。
    """
    item_source_a = source_id_for(_URL_ICH)
    item_source_b = source_id_for(_URL_DFZB)
    assert item_source_a != item_source_b

    def build(items):
        return EvidencePack(
            evidence_pack_id="ep_dup_span",
            items=items,
            sources=[
                Source(source_id=item_source_a, uri=_URL_ICH),
                Source(source_id=item_source_b, uri=_URL_DFZB),
            ],
        )

    # 情况 A：同一来源、不同 excerpt、同一 span_id
    pack_a = build(
        [
            EvidenceItem(
                evidence_id="ev_dup_a1",
                source_id=item_source_a,
                statement="条目甲",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:duplicate",
                        source_id=item_source_a,
                        text="原文片段甲",
                    )
                ],
            ),
            EvidenceItem(
                evidence_id="ev_dup_a2",
                source_id=item_source_a,
                statement="条目乙",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:duplicate",
                        source_id=item_source_a,
                        text="原文片段乙",
                    )
                ],
            ),
        ]
    )
    with pytest.raises(kg.KgDataError, match="conflicting span_id") as exc_a:
        enrich_pack_with_graph(pack_a, [])
    assert "sx:span:duplicate" in str(exc_a.value)
    assert "原文片段甲" in str(exc_a.value) and "原文片段乙" in str(exc_a.value)

    # 情况 B：不同来源、相同 excerpt、同一 span_id
    # （各自的 span.source_id 与所属 item.source_id 一致，只违反 span_id 唯一性）
    pack_b = build(
        [
            EvidenceItem(
                evidence_id="ev_dup_b1",
                source_id=item_source_a,
                statement="条目丙",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:duplicate",
                        source_id=item_source_a,
                        text="同一段原文",
                    )
                ],
            ),
            EvidenceItem(
                evidence_id="ev_dup_b2",
                source_id=item_source_b,
                statement="条目丁",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:duplicate",
                        source_id=item_source_b,
                        text="同一段原文",
                    )
                ],
            ),
        ]
    )
    with pytest.raises(kg.KgDataError, match="conflicting span_id") as exc_b:
        enrich_pack_with_graph(pack_b, [])
    assert "sx:span:duplicate" in str(exc_b.value)
    assert item_source_a in str(exc_b.value) and item_source_b in str(exc_b.value)

    # 规则 1 正向对照：同 span_id + 同来源 + 同 excerpt 允许跨 item 共享
    shared = build(
        [
            EvidenceItem(
                evidence_id="ev_dup_c1",
                source_id=item_source_a,
                statement="条目戊",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:shared",
                        source_id=item_source_a,
                        text="共享原文片段",
                    )
                ],
            ),
            EvidenceItem(
                evidence_id="ev_dup_c2",
                source_id=item_source_a,
                statement="条目己",
                spans=[
                    EvidenceSpan(
                        span_id="sx:span:shared",
                        source_id=item_source_a,
                        text="共享原文片段",
                    )
                ],
            ),
        ]
    )
    out = enrich_pack_with_graph(shared, [])
    assert sum(len(i.spans) for i in out.items) == 2
    assert all(i.spans[0].span_id == "sx:span:shared" for i in out.items)

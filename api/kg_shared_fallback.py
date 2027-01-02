"""队友已部署非遗知识图谱的只读共享接入层。

仅当本地未配置可用 Neo4j 凭据时启用；从队友线上只读 API 读取真实图谱，
返回与 ``/api/kg/all`` / ``/api/kg/preview`` 完全一致的结构，不写入任何 Store，
不伪造数据。设置 ``KG_SHARED_FALLBACK=0`` 可关闭该回退。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

__all__ = [
    "SHARED_BASE_URL",
    "SHARECODE",
    "is_enabled",
    "ground_enabled",
    "shared_graph_rows",
    "shared_status",
    "shared_all",
    "shared_preview",
]

SHARED_BASE_URL = os.environ.get(
    "KG_SHARED_BASE_URL", "https://ich-kg-agent.app.workbuddy.host"
).rstrip("/")
SHARECODE = os.environ.get("KG_SHARED_CODE", "4UHRQV3YG6")
STATUS_TIMEOUT = 15.0
ALL_TIMEOUT = 60.0
PREVIEW_TIMEOUT = 45.0


def is_enabled() -> bool:
    return os.environ.get("KG_SHARED_FALLBACK", "1").strip() != "0"


def _url(path: str, **params: Any) -> str:
    query = {"sharecode": SHARECODE}
    query.update({k: v for k, v in params.items() if v is not None})
    return f"{SHARED_BASE_URL}{path}?{urllib.parse.urlencode(query)}"


def ground_enabled() -> bool:
    """Whether Ground may retrieve evidence from the shared graph."""
    return is_enabled() and os.environ.get("KG_SHARED_GROUND", "1").strip() != "0"


def shared_graph_rows(topic: str):
    """Return (evidence_rows, raw_records) from the shared ICH graph.

    Only records with a real statement and a real provenance locator become
    evidence rows. Never fabricates a URL: a missing ``source_url`` falls back
    to the verbatim ``source_title``, otherwise the record is skipped.
    """
    result = shared_preview(topic)
    if not result:
        return [], []
    rows: list[Dict[str, Any]] = []
    for rec in result.get("records") or []:
        if not isinstance(rec, dict):
            continue
        statement = str(rec.get("statement") or "").strip()
        url = str(rec.get("source_url") or "").strip()
        title = str(rec.get("source_title") or "").strip()
        locator = url if url.startswith(("http://", "https://")) else title
        if not statement or not locator:
            continue
        rows.append({
            "category": "culture",
            "statement": statement,
            "source": locator,
            "source_type": "本地库",
            "retrieval": "ich_obsidian",
        })
    return rows, list(result.get("records") or [])


def _request(url: str, payload: Optional[Dict[str, Any]] = None, timeout: float = ALL_TIMEOUT):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def shared_status(probe: bool = False) -> Optional[Dict[str, Any]]:
    try:
        result = _request(_url("/api/kg/status", probe="true" if probe else None), timeout=STATUS_TIMEOUT)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if not isinstance(result, dict) or not result.get("connected"):
        return None
    result["backend"] = "ich_obsidian"
    result["source"] = "shared"
    return result


def shared_all(limit: int = 500) -> Optional[Dict[str, Any]]:
    limit = max(1, min(int(limit), 2000))
    try:
        result = _request(_url("/api/kg/all", limit=limit), timeout=ALL_TIMEOUT)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if not isinstance(result, dict) or not result.get("ok"):
        return None
    result["source"] = "shared"
    return result


def shared_preview(topic: str) -> Optional[Dict[str, Any]]:
    try:
        result = _request(_url("/api/kg/preview"), payload={"topic": topic}, timeout=PREVIEW_TIMEOUT)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if not isinstance(result, dict) or not result.get("ok"):
        return None
    result["source"] = "shared"
    return result

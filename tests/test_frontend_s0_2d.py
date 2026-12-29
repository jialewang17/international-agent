"""S0-2D — frontend truthfulness contract (2026-12-29 cleanup edition).

The legacy single-shot page and the user prototype were removed: the
six-stage workbench is the only frontend, LIVE is the only mode.

* the workbench capability legend shows LIVE only (no DEMO / NOT_CONNECTED);
* backend errors are mapped to human guidance without inventing state.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from api import main as api_main

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def read(rel: str) -> str:
    return (FRONTEND / rel).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# legacy page: no client-side Gate C, explicit legacy labels
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# workbench: capability legend + Create not connected
# ---------------------------------------------------------------------------

def test_workbench_states_capability_vocabulary():
    html = read("workbench.html")

    assert 'class="wb-envbar"' in html
    assert "LIVE" in html
    assert "DEMO" not in html
    # NOT_CONNECTED only appears in truthful Part 2 capability notes.
    nc = [line for line in html.splitlines() if "NOT_CONNECTED" in line]
    assert len(nc) == 2 and all("Part 2" in line for line in nc)
    assert "阶段与门禁状态以服务器返回为准" in html

    # S1-5D: LIVE Create is wired to the trigger-only formal endpoint; the
    # banner now states the capability boundary without claiming unwired.
    assert 'id="createNotConnected"' in html
    assert "正式生成能力说明" in html
    assert "绝不用独立草稿或演示数据替代" in html
    assert "Part 2 仍为 NOT_CONNECTED" in html


def test_workbench_maps_backend_errors_without_inventing_state():
    utils = read("js/workbench/utils.js")

    assert "function errorGuidance" in utils
    assert "TASK_NOT_FOUND" in utils
    assert "GENERATION_NOT_WIRED" in utils
    assert "GATE_NOT_READY" in utils
    assert "MODEL_UNAVAILABLE" in utils
    assert "MODEL_CALL_FAILED" in utils
    assert "你的输入仍保留在页面上" in utils

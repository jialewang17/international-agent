from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]

def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")

def test_api_meta_six_stages_and_three_gates():
    s = read("api/main.py")
    for token in ["DEFINE", "GROUND", "PLAN", "CREATE", "REVISE_AUDIT", "APPROVE"]:
        assert token in s
    for token in ["Evidence Sufficiency", "Joint Task + Plan Confirmation", "Final Approval"]:
        assert token in s
    assert '@app.post("/api/posts/approve")' in s

def test_runtime_files_have_no_legacy_g_stage_ids():
    for rel in ["api/main.py", "frontend/js/app.js", "frontend/index.html", "tools/story_post_gen.py"]:
        s = read(rel)
        assert not re.search(r'["\\\']G[1-7]["\\\']', s), (rel, "legacy G-stage id")

def test_frontend_never_fakes_gate_c():
    """Gate C is a server-side decision; the legacy page must not claim it.

    This replaces an older assertion that required ``app.js`` to POST
    ``/api/posts/approve`` with a bare ``approved=true``. That call can no
    longer pass (Gate C needs a persisted review binding) and the client-side
    "已人工批准" mutation was exactly the false-success path S0-2D removed.
    """
    s = read("frontend/js/app.js")
    assert 'api("/api/posts/approve"' not in s
    assert 'g.id === "C"' not in s
    assert 'step.id === "APPROVE"' not in s
    assert "不写入正式审核状态" in s
    assert "正式批准需在六阶段工作台完成" in s

def test_required_tools_exist_and_are_enabled():
    cfg = read("config/tools.yaml")
    for name in ["load_story_knowledge", "detect_content_genre", "intl_comm_reply"]:
        assert (ROOT / ("tools/" + name + ".py")).exists() or name == "detect_content_genre"
        assert f"- {name}" in cfg

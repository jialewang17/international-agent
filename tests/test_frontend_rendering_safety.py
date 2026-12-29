"""S0-4 — safe rendering, URL validation and error-text contracts.

Legacy single-shot page (``app.js``) was removed on 2026-12-29: the workbench
is the only frontend. Remaining assertions are static source contracts on the
workbench bundle (URL protocol validation, font hygiene, attribution).
"""
from pathlib import Path

from api import main as api_main

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def test_ground_source_links_validate_protocol():
    js = (FRONTEND / "js" / "workbench/workbench.js").read_text(encoding="utf-8")
    utils = (FRONTEND / "js" / "workbench/utils.js").read_text(encoding="utf-8")
    assert "function safeHttpUrl" in utils
    assert "U.safeHttpUrl(rawRef)" in js
    # All href interpolation goes through U.esc; direct raw-URL interpolation stays gone.
    assert "href=\"' + U.esc(src.url" not in js


def test_no_remote_font_requests():
    html = (FRONTEND / "workbench.html").read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html
    css = (FRONTEND / "css" / "workbench.css").read_text(encoding="utf-8")
    assert "PingFang SC" in css and "Microsoft YaHei" in css


def test_swagger_title_and_attribution():
    assert api_main.app.title == "ChinaStory Agent"
    assert "AnyClaw" in api_main.app.description
    assert "LICENSE.txt" in api_main.app.description

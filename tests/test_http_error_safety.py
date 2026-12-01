"""S0-2B/S0-2C — client-facing error safety and explicit CORS validation.

Guarantees asserted here:

* an unexpected exception never reaches the client as ``str(exc)``;
* the server log carries the operation, exception type and call chain, but
  never the exception message (provider SDK messages embed URLs/headers);
* ``redact_secrets`` masks ``key=value``, JSON and Python-dict forms;
* a deliberate 4xx is not re-wrapped into a 500;
* CORS is an explicit, validated allow-list — wildcards, paths, bare hosts
  and empty configuration are rejected instead of silently widening access.

The fake credential below is fabricated for the test only.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from api import main as api_main
from api.http_errors import INTERNAL_ERROR_MESSAGE, log_exception, redact_secrets
from tools import story_post_gen

#: Fabricated credential — not a real key, never used against a provider.
FAKE_KEY = "sk-live-FAKE-9f8e7d6c5b4a3210"


def test_internal_error_hides_exception_text_and_logs_callsite_only(monkeypatch, caplog):
    def explode(**_kwargs):
        raise RuntimeError(f"upstream rejected request (api_key={FAKE_KEY})")

    monkeypatch.setattr(story_post_gen, "run_story_post_generation", explode)
    client = TestClient(api_main.app)

    with caplog.at_level(logging.ERROR, logger="chinastory.api"):
        resp = client.post("/api/posts/generate", json={"theme": "苏绣", "genre": "post"})

    assert resp.status_code == 500
    assert resp.json()["detail"] == INTERNAL_ERROR_MESSAGE
    assert FAKE_KEY not in resp.text
    assert "upstream rejected request" not in resp.text

    # Operators get the seam, the type and the call chain — not the message.
    assert "RuntimeError" in caplog.text
    assert "POST /api/posts/generate" in caplog.text
    assert "test_http_error_safety.py" in caplog.text
    assert FAKE_KEY not in caplog.text
    assert "api_key" not in caplog.text
    assert "upstream rejected request" not in caplog.text


def test_log_exception_omits_message_but_keeps_type_and_chain(caplog):
    def boom():
        raise ValueError("dsn=postgres://admin:hunter2@db.internal:5432/app")

    try:
        boom()
    except ValueError as exc:
        with caplog.at_level(logging.ERROR, logger="chinastory.test"):
            log_exception(logging.getLogger("chinastory.test"), "unit-op", exc)

    assert "unit-op" in caplog.text
    assert "ValueError" in caplog.text
    assert "boom" in caplog.text  # function name from the call chain
    assert "postgres" not in caplog.text
    assert "hunter2" not in caplog.text


def test_deliberate_404_is_not_re_wrapped_as_500():
    client = TestClient(api_main.app)

    resp = client.post(
        "/api/posts/generate",
        json={"task_id": "no-such-task", "theme": "苏绣", "genre": "post"},
    )

    assert resp.status_code == 404
    assert resp.status_code != 500
    assert resp.json()["detail"]["code"] == "TASK_NOT_FOUND"


def test_redact_secrets_masks_common_credential_shapes():
    raw = (
        "client(api_key=AAAA1111BBBB2222) "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9payload "
        "dsn=postgres://admin:hunter2@db.internal:5432/app "
        "graph=neo4j+s://deadbeef.databases.neo4j.io "
        "openai=sk-proj-ZZZZ9999YYYY8888"
    )

    cleaned = redact_secrets(raw)

    for secret in (
        "AAAA1111BBBB2222",
        "eyJhbGciOiJIUzI1NiJ9payload",
        "hunter2",
        "deadbeef.databases.neo4j.io",
        "sk-proj-ZZZZ9999YYYY8888",
    ):
        assert secret not in cleaned

    # Field names survive so the log still says what was stripped.
    assert "api_key=***" in cleaned


def test_redact_secrets_masks_json_and_python_dict_forms():
    raw = (
        '{"api_key": "sk-live-JSONSECRET0001", '
        '"access_token": "tok_json_access_0001"} '
        "{'password': 'dict-hunter2', 'client_secret': 'dict-secret-0001'}"
    )

    cleaned = redact_secrets(raw)

    for secret in (
        "sk-live-JSONSECRET0001",
        "tok_json_access_0001",
        "dict-hunter2",
        "dict-secret-0001",
    ):
        assert secret not in cleaned
    # Both quote styles are preserved; only the value is masked.
    assert '"api_key": "***"' in cleaned
    assert "'password': '***'" in cleaned


def test_redact_secrets_leaves_ordinary_text_untouched():
    text = "MODEL_OUTPUT_INVALID: 模型输出缺少必填字段：title"
    assert redact_secrets(text) == text
    # "Basic authentication" is prose, not a credential; it must survive.
    prose = "Basic authentication is required for this endpoint"
    assert redact_secrets(prose) == prose
    assert redact_secrets("") == ""


# ---------------------------------------------------------------------------
# CORS configuration
# ---------------------------------------------------------------------------

def test_cors_defaults_to_explicit_local_origins(monkeypatch):
    monkeypatch.delenv(api_main.CORS_ORIGINS_ENV, raising=False)

    assert api_main._cors_allow_origins() == list(api_main.DEFAULT_DEV_CORS_ORIGINS)
    assert "*" not in api_main._cors_allow_origins()


def test_cors_valid_override_is_normalised_and_deduplicated(monkeypatch):
    monkeypatch.setenv(
        api_main.CORS_ORIGINS_ENV,
        "https://story.example.com, http://127.0.0.1:3000/, https://story.example.com",
    )

    assert api_main._cors_allow_origins() == [
        "https://story.example.com",
        "http://127.0.0.1:3000",
    ]


def test_cors_drops_default_ports_like_browser_origin_header(monkeypatch):
    monkeypatch.setenv(
        api_main.CORS_ORIGINS_ENV,
        "https://story.example.com:443, http://story.example.com:80, "
        "https://story.example.com:8443",
    )

    assert api_main._cors_allow_origins() == [
        "https://story.example.com",
        "http://story.example.com",
        "https://story.example.com:8443",
    ]


@pytest.mark.parametrize(
    "raw",
    [
        "*",
        "https://story.example.com/*",
        "https://*.example.com",
        "https://story.example.com/path",
        "story.example.com",
        "ftp://story.example.com",
        "https://user:pw@story.example.com",
        "http://",
        "",
        # hostname / port hardening (S0-2D)
        "http://exa mple.com",
        "http://exam_ple.com",
        "http://-bad.example.com",
        "http://bad-.example.com",
        "http://story.example.com:0",
        "http://story.example.com:70000",
    ],
)
def test_cors_invalid_configuration_raises(monkeypatch, raw):
    monkeypatch.setenv(api_main.CORS_ORIGINS_ENV, raw)

    with pytest.raises(ValueError) as exc:
        api_main._cors_allow_origins()

    assert api_main.CORS_ORIGINS_ENV in str(exc.value)


def test_cors_error_never_echoes_the_configured_value(monkeypatch):
    """A bad value may contain credentials/query tokens; errors name a position."""
    secret = "https://admin:S3cr3t-Token@story.example.com/callback?token=abc123"
    monkeypatch.setenv(api_main.CORS_ORIGINS_ENV, secret)

    with pytest.raises(ValueError) as exc:
        api_main._cors_allow_origins()

    text = str(exc.value)
    for fragment in ("S3cr3t-Token", "admin", "abc123", "story.example.com"):
        assert fragment not in text
    assert "第 1 项" in text


def test_cors_accepts_ipv6_literal(monkeypatch):
    monkeypatch.setenv(api_main.CORS_ORIGINS_ENV, "http://[::1]:8000")
    assert api_main._cors_allow_origins() == ["http://[::1]:8000"]


def test_foreign_origin_gets_no_cors_allow_header():
    client = TestClient(api_main.app)

    resp = client.get("/api/health", headers={"Origin": "https://evil.example"})

    assert resp.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in resp.headers}


def test_local_dev_origin_is_allowed_explicitly():
    client = TestClient(api_main.app)

    resp = client.get("/api/health", headers={"Origin": "http://localhost:5173"})

    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
    # Credentials stay off: the wildcard+credentials combination is gone.
    assert "access-control-allow-credentials" not in {
        k.lower() for k in resp.headers
    }


def test_preflight_from_foreign_origin_is_rejected():
    client = TestClient(api_main.app)

    resp = client.options(
        "/api/posts/generate",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert resp.status_code == 400
    assert "access-control-allow-origin" not in {k.lower() for k in resp.headers}


# ---------------------------------------------------------------------------
# deliberate HTTPException must survive broad ``except Exception`` branches
# ---------------------------------------------------------------------------

def test_coverage_inspect_preserves_deliberate_http_exception(monkeypatch):
    from fastapi import HTTPException

    def _raise(**_kwargs):
        raise HTTPException(status_code=418, detail="deliberate coverage stop")

    monkeypatch.setattr(api_main, "inspect_canonical_coverage", _raise)
    client = TestClient(api_main.app)

    resp = client.post(
        "/api/coverage/inspect", json={"content_version_id": "cv-test"}
    )

    assert resp.status_code == 418
    assert resp.json()["detail"] == "deliberate coverage stop"


def test_polish_preserves_deliberate_http_exception(monkeypatch):
    from fastapi import HTTPException
    import model.factory as model_factory

    def _raise():
        raise HTTPException(status_code=418, detail="deliberate polish stop")

    monkeypatch.setattr(model_factory, "get_text_generation_model", _raise)
    client = TestClient(api_main.app)

    resp = client.post(
        "/api/posts/polish", json={"post": "测试正文", "instruction": "更短"}
    )

    assert resp.status_code == 418
    assert resp.json()["detail"] == "deliberate polish stop"

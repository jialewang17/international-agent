"""S0-2D — offline runner boundary review.

The runner guarantees "no credential-driven external call", not "no network".
These tests pin the actual mechanism and the scope of the claim:

* every API-key env name referenced by ``config/model.yaml`` / the Token Plan
  client is blanked in-process (so a new provider cannot be silently missed);
* blanking survives ``load_dotenv(override=False)``, i.e. ``.env`` cannot refill
  the key;
* a real subprocess run ends with the keys empty and ``GATE_B_ENABLE_LIVE=0``.

They do **not** claim socket-level isolation; tests rely on local doubles.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run_offline_tests.py"


def _load_runner():
    spec = importlib.util.spec_from_file_location("offline_runner_probe", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_blank_env_covers_every_configured_model_key():
    runner = _load_runner()
    config = yaml.safe_load((ROOT / "config" / "model.yaml").read_text(encoding="utf-8"))
    configured = {
        str(profile.get("api_key_env")).strip()
        for profile in config.values()
        if isinstance(profile, dict) and profile.get("api_key_env")
    }

    from api.token_plan_client import _API_KEY_ENV

    assert configured <= set(runner._BLANK_ENV)
    assert _API_KEY_ENV in runner._BLANK_ENV
    assert "GATE_B_ENABLE_LIVE" not in runner._BLANK_ENV  # handled separately


def test_blank_value_blocks_dotenv_backfill(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("QWEN_APIKEY=from-dotenv-must-not-win\n", encoding="utf-8")
    monkeypatch.setenv("QWEN_APIKEY", "")

    load_dotenv(env_file, override=False)

    assert os.environ["QWEN_APIKEY"] == ""
    assert (os.environ.get("QWEN_APIKEY") or None) is None


def test_runner_subprocess_ends_with_blank_keys_and_live_off():
    code = (
        "import importlib.util, os\n"
        "spec = importlib.util.spec_from_file_location('probe', %r)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "rc = mod.main(['--collect-only', '-q', 'tests/test_backend_schemas.py'])\n"
        "assert rc == 0, rc\n"
        "print('LIVE=' + os.environ['GATE_B_ENABLE_LIVE'])\n"
        "print('QWEN=' + repr(os.environ['QWEN_APIKEY']))\n"
        "print('ZHIPU=' + repr(os.environ['ZHIPU_APIKEY']))\n"
    ) % str(RUNNER)

    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env={**os.environ, "QWEN_APIKEY": "real-looking-value"},
    )

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "LIVE=0" in proc.stdout
    assert "QWEN=''" in proc.stdout
    assert "ZHIPU=''" in proc.stdout
    assert "real-looking-value" not in proc.stdout
"""导入 Neo4j AuraDB 凭据到 .env（2026-12-29 KG-1B 配套工具）。

用法：
    python scripts/import_aura_credentials.py

行为：
- 扫描 ~/Downloads 下最新的 Aura 凭据 txt（AuraDB 控制台 "Download and
  decrypt" 下载的文件，内容含 NEO4J_URI=...）；
- 解析 NEO4J_URI / NEO4J_USERNAME（或 NEO4J_USER）/ NEO4J_PASSWORD；
- 原地更新仓库 .env：已有 NEO4J_* 行就替换，没有就追加；
- 不打印密码明文，只打印掩码摘要。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
DOWNLOAD_DIRS = [
    Path.home() / "Downloads",
    Path(os.environ.get("USERPROFILE", "")) / "Downloads" if os.environ.get("USERPROFILE") else None,
]


def find_credential_file() -> Path:
    candidates: list[tuple[float, Path]] = []
    for d in DOWNLOAD_DIRS:
        if not d or not d.is_dir():
            continue
        for f in d.glob("*.txt"):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "NEO4J_URI" in text:
                candidates.append((f.stat().st_mtime, f))
    if not candidates:
        raise SystemExit("未找到凭据文件：请先在 Aura 控制台点 Download and decrypt，把 txt 下载到 Downloads 后重试。")
    return max(candidates)[1]


def parse_credentials(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip().upper()
        val = val.strip().strip('"').strip("'")
        if key in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_USER", "NEO4J_PASSWORD", "NEO4J_DATABASE"):
            values[key] = val
    if not values.get("NEO4J_URI") or not values.get("NEO4J_PASSWORD"):
        raise SystemExit("凭据文件缺 NEO4J_URI 或 NEO4J_PASSWORD，无法导入。")
    values.setdefault("NEO4J_USER", values.get("NEO4J_USERNAME", "neo4j"))
    return values


def upsert_env(values: dict[str, str]) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    order = ["NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD", "NEO4J_DATABASE"]
    existing_keys = {ln.split("=", 1)[0].strip().upper() for ln in lines if "=" in ln}
    for key in order:
        if key not in values:
            continue
        line = f"{key}={values[key]}"
        if key in existing_keys:
            lines = [
                line if ln.split("=", 1)[0].strip().upper() == key else ln
                for ln in lines
            ]
        else:
            lines.append(line)
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")


def mask(v: str) -> str:
    return v[:14] + "…(" + str(len(v)) + " chars)" if len(v) > 18 else "***"


def main() -> None:
    src = find_credential_file()
    print(f"凭据文件：{src}")
    values = parse_credentials(src.read_text(encoding="utf-8", errors="replace"))
    upsert_env(values)
    print("已写入 .env：")
    for key in ("NEO4J_URI", "NEO4J_USER", "NEO4J_DATABASE"):
        if values.get(key):
            print(f"  {key}={values[key]}")
    print(f"  NEO4J_PASSWORD={mask(values['NEO4J_PASSWORD'])}")
    print("完成。重启服务后访问 /api/kg/status?probe=true 验证连通。")


if __name__ == "__main__":
    sys.exit(main())

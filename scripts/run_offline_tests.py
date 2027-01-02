"""离线回归测试入口（仓库内可复用）。

用途：一条命令跑完整离线回归，且**不因 ``.env`` 回填而启用真实模型调用**。

为什么不能用 PowerShell 直接 ``$env:QWEN_APIKEY=""``：
Windows PowerShell 5.1 会把变量删除而不是保留空值，python-dotenv 随后又会
从 ``.env`` 读回真实 Key。这里在 **当前进程** 内把相关变量设为空字符串：
对 ``os.environ.get(name) or None`` 为假值，同时阻止 ``load_dotenv``
（override=False）用 ``.env`` 里的真实值回填。

安全边界（不要夸大）：
* 本脚本只关闭「凭据驱动的外部调用」，**不是网络隔离**。如果被测代码自己
  向某个固定地址发请求，本脚本不会拦截；真正阻止联网的是测试里的替身
  （FakeDriver / 模型桩）和个别测试自带的 socket 阻断。
* 它也不修改 ``.env``，不改变任何文件，只影响当前进程的环境变量。

用法（在仓库任意目录均可）：

    python scripts/run_offline_tests.py                # 全量离线回归
    python scripts/run_offline_tests.py tests/test_kg_suzhou_reader.py
    python scripts/run_offline_tests.py -q -k gate_b

参数会原样传给 pytest；固定的排除项始终追加在最后。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: 所有可能被模型客户端 / 评估器读取的 Key 变量。新增 provider 时必须同步。
_BLANK_ENV = (
    "ZHIPU_APIKEY",
    "QWEN_APIKEY",
    "MINIMAX_APIKEY",
    "OPENAI_APIKEY",
    "DASHSCOPE_APIKEY",
    "DEEPSEEK_APIKEY",
    "KIMI_APIKEY",
    "GEMINI_APIKEY",
    "TOKEN_PLAN_API_KEY",
)

#: 固定排除项及原因（不得随意增加）。``pyproject.toml`` 的 ``testpaths``
#: 已把默认收集范围固定为 ``tests/``，这里保留排除项以防有人显式从仓库根
#: 目录收集，或将来调整 testpaths：
#: * ``_ai_handoff``：整仓的评审副本（gitignored），重复收集会报 collection error；
#: * ``scripts/test_chroma_retrieve.py``：需要本地已构建的 Chroma 索引，属手动脚本；
#: * ``docs/chinastory_v6.1``：规范文档目录内的样例，不是可执行测试；
#: * ``-p no:cacheprovider``：不写 .pytest_cache，避免污染工作区。
DEFAULT_EXCLUDES = (
    "--ignore=_ai_handoff",
    "--ignore=scripts/test_chroma_retrieve.py",
    "--ignore=docs/chinastory_v6.1",
    "-p",
    "no:cacheprovider",
)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    for name in _BLANK_ENV:
        os.environ[name] = ""
    os.environ["GATE_B_ENABLE_LIVE"] = "0"
    os.environ["EVALUATION_ENABLE_LIVE"] = "0"
    os.environ["REVISION_ENABLE_LIVE"] = "0"
    # 共享图谱只读回退默认开启（服务运行态），离线回归必须关闭以保持确定性。
    os.environ["KG_SHARED_FALLBACK"] = "0"
    os.environ["KG_SHARED_GROUND"] = "0"

    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    import pytest  # noqa: E402  (import after env is sanitised)

    if not args:
        args = ["-q"]
    print(
        "[offline] model keys blanked: "
        + ", ".join(_BLANK_ENV)
        + " | GATE_B_ENABLE_LIVE=0 | EVALUATION_ENABLE_LIVE=0 | REVISION_ENABLE_LIVE=0",
        flush=True,
    )
    return int(pytest.main([*args, *DEFAULT_EXCLUDES]))


if __name__ == "__main__":
    raise SystemExit(main())

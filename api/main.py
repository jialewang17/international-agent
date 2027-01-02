"""FastAPI entry: ChinaStory Agent REST surface + static frontend.

Two generation surfaces coexist during the transition:

* ``/api/story-tasks`` — the formal six-stage flow (Define → Ground → Plan →
  Gate A/B → Create). The server validates both gates for the current revision.
* ``/api/posts/generate`` — the legacy single-shot composer. It does NOT consume
  the confirmed NarrativePlan or the Ground EvidencePack, so its output is an
  independent draft, never Gate-A/B-approved content.

The remaining endpoints expose Evaluation Part 1, Coverage inspection, Gate C
verification and the older tool helpers. Error responses are shaped in
``api/http_errors.py``: unexpected exceptions never echo their message.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from dataclasses import asdict
from hashlib import sha256
from threading import RLock, Lock
from contextlib import contextmanager
from weakref import WeakValueDictionary
from uuid import uuid4
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

# 直接启动 uvicorn 时也要读取项目根目录 .env（含 Neo4j 连接配置）
try:
    from dotenv import load_dotenv as _load_dotenv

    _load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
except Exception:  # noqa: BLE001 - 无 .env 或 dotenv 不可用时按环境变量运行
    pass
from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.gate_contract import APPROVAL_GATE, EVIDENCE_GATE, GATE_SCHEMA_VERSION, JOINT_GATE
from api.schemas import (  # noqa: E402
    ApprovalRequest,
    EvidenceRequest,
    KgPreviewRequest,
    PolishRequest,
    PostGenerateRequest,
    ReplyGenerateRequest,
    SupplementRequest,
    TopicsRequest,
    GateDecision,
    EvidencePack,
)
from api.story_session import GroundDigest, story_session_store  # noqa: E402
from api.gate_c import verify_gate_c  # noqa: E402
from api.human_review import HumanReviewStore  # noqa: E402
from api.evidence_store import EvidencePackStore, EvidenceStoreError  # noqa: E402
from api.claim_extraction import DeterministicClaimExtractor
from api.claim_store import ClaimStore, ClaimStoreError
from api.generation_audit_store import GenerationAuditStore
from api.evaluation import evaluate_content_version
from api.evaluation_store import (
    EvaluationAuditStore,
    EvaluationResultStore,
    EvaluationStoreError,
)
from api.revision_store import RevisionRecordStore
from api.formal_evaluation import (
    FormalEvaluationError,
    default_evaluation_judges,
    evaluate_formal_content_version,
)
from api.fact_lock import FactLockStore, FactLockError
from api.fact_lock_binding import try_build_initial_lock, build_fact_lock
from api.coverage_service import (
    CoverageIntegrityError,
    inspect_canonical_coverage,
)
from api.formal_claim_association import (
    FormalClaimAssociationError,
    is_formal_content_version,
    prepare_formal_evaluation_input,
    read_formal_claim_association,
    resolve_formal_evaluation_context,
)
from api.versioning import ContentVersionStore, VersioningError  # noqa: E402
from api.workflow import workflow_state_machine, WorkflowError  # noqa: E402
from api.story_router import router as story_router  # noqa: E402
import api.story_router as story_router_module  # noqa: E402, F401  (P0-1 store binding)
from api.http_errors import (  # noqa: E402
    dependency_unavailable,
    fail_internal,
    log_exception,
)

FRONTEND_DIR = ROOT / "frontend"

logger = logging.getLogger("chinastory.api")

# --- Application-level shared stores (P0.8-B) ------------------------------
# These are the *single* shared instances for the Human Review -> Gate C
# integration path. Human Review persists decisions into ``human_review_store``;
# Gate C (the /approve endpoint) verifies from the *same* instance. Gate C never
# instantiates its own review store, and never trusts ReviewOutcome fields.
content_version_store = ContentVersionStore()
human_review_store = HumanReviewStore()
evidence_pack_store = EvidencePackStore()
claim_store = ClaimStore()
claim_extractor = DeterministicClaimExtractor()
generation_audit_store = GenerationAuditStore()
evaluation_result_store = EvaluationResultStore()
evaluation_audit_store = EvaluationAuditStore()
revision_record_store = RevisionRecordStore()
# S1-5B: immutable per-evaluation fact locks. Written only inside the existing
# evaluation commit / revision commit boundaries, never by a request body.
fact_lock_store = FactLockStore()
# Injectable judge provider: returns (part1_semantic_judge, part3_content_judge).
# Default only enables real model judges when EVALUATION_ENABLE_LIVE=1.
evaluation_judge_provider = default_evaluation_judges


def default_revision_generator():
    """S1-4A live gate: no revision model is created unless explicitly enabled."""
    if os.environ.get("REVISION_ENABLE_LIVE") != "1":
        return None
    from model.factory import get_text_generation_model

    return get_text_generation_model()


# Injectable revision generator provider (tests replace with Mock/Fake models).
revision_generator_provider = default_revision_generator

# --- P0-1 Ground wiring -----------------------------------------------------
# The Story Task flow and the generation path must see the SAME canonical
# EvidencePack store. Binding is done here (after the stores exist) so the
# story router can persist Ground packs and StorySessionStore can verify
# evidence_pack_id existence instead of trusting bare strings.
story_router_module.bind_evidence_pack_store(evidence_pack_store)
story_session_store.bind_evidence_pack_store(evidence_pack_store)
story_router_module.bind_formal_create_dependencies(
    content_version_store, claim_store, claim_extractor, generation_audit_store)

PRESET_CHIPS = [
    {"label": "光伏羊通稿", "theme": "新闻通稿：青海塔拉滩光伏羊——牧光互补与治沙增收", "scene": "post"},
    {"label": "张铁机车+资料", "theme": "张铁机车海外社媒短帖——车间烟火气与匠人日常", "scene": "post"},
    {"label": "新疆美食", "theme": "新疆美食的多样与烟火气（大盘鸡、拉面、馕）", "scene": "post"},
    {"label": "春节非遗", "theme": "春节作为联合国教科文组织人类非物质文化遗产的当代生活意义", "scene": "post"},
    {"label": "街头美食博主", "theme": "外国YouTuber视角下的中国街头美食（如Food Ranger等）", "scene": "post"},
    {"label": "茶文化", "theme": "中国茶文化（UNESCO非遗）在当代社交与日常生活中的分享方式", "scene": "post"},
    {"label": "冬奥遗产", "theme": "北京冬奥会赛后体育文化旅游带（崇礼等场馆遗产与大众参与）", "scene": "post"},
    {"label": "Instagram选题", "seed": "讲好中国故事 Instagram账号 目标受众America", "scene": "topics"},
    {
        "label": "回复洋网红质疑",
        "comment": (
            "Foreign YouTubers who film Chinese street food are just paid propaganda. "
            "You can't trust anything they show about China."
        ),
        "scene": "reply",
    },
]

META = {
    "platforms": ["twitter", "instagram", "facebook", "tiktok", "youtube", "weibo"],
    "identities": [
        "online_influencer",
        "political_commentator",
        "comedian",
        "scientist",
        "rapper",
    ],
    "tones": ["optimistic", "humorous", "serious", "sarcastic", "cold"],
    "countries": ["America", "UK", "Japan"],
    "languages": ["English", "Chinese"],
    "preset_chips": PRESET_CHIPS,
    "pipeline_steps": [
        {"id": "DEFINE", "label": "Define", "hard": False},
        {"id": "GROUND", "label": "Ground", "hard": False},
        {"id": "PLAN", "label": "Plan", "hard": False},
        {"id": "CREATE", "label": "Create", "hard": False},
        {"id": "REVISE_AUDIT", "label": "Revise & Audit", "hard": False},
        {"id": "APPROVE", "label": "Approve", "hard": False},
    ],
    "gate_schema_version": GATE_SCHEMA_VERSION,
    "gates": [
        {"id": EVIDENCE_GATE, "role": "evidence_sufficiency", "label": "Evidence Sufficiency",
         "stage": "PLAN", "phase": "before_candidate_display", "hard": True},
        {"id": JOINT_GATE, "role": "joint_confirmation", "label": "Joint Task + Plan Confirmation",
         "stage": "PLAN", "after": "PLAN", "phase": "after_selection", "hard": True},
        {"id": APPROVAL_GATE, "role": "final_approval", "label": "Final Approval", "after": "APPROVE", "hard": True},
    ],
    "genres": [
        {"id": "", "label": "自动识别"},
        {"id": "post", "label": "社交帖文"},
        {"id": "news", "label": "新闻通稿"},
        {"id": "feature", "label": "新闻特稿"},
        {"id": "indepth", "label": "深度报道"},
        {"id": "script", "label": "短视频脚本"},
    ],
    "version": "0.7.0-v6.1-six-genre",
    "skills_note": "china-story-generation(v6.1 六体裁) + china-story-evaluation(v6.1) + intl-comm + evidence-user-materials",
    "spec_doc": "SPEC-国际传播智能体_v2.1_现阶段统一规范.md",
    "lit_map_doc": "docs/PIPELINE_LIT_MAP.md",
}

#: Dev-only CORS allow-list. The workbench and the legacy tools page are both
#: served same-origin by this app, so cross-origin access is a convenience for
#: a separate dev server, never a public deployment concern. Wildcard origins
#: plus ``allow_credentials`` is deliberately not offered: that combination is
#: rejected by browsers and would advertise every site as trusted.
DEFAULT_DEV_CORS_ORIGINS = (
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)

CORS_ORIGINS_ENV = "CHINASTORY_CORS_ORIGINS"


def parse_cors_origins(raw: str, *, source: str = CORS_ORIGINS_ENV) -> list[str]:
    """Parse and validate an explicit comma-separated origin allow-list.

    Only ``scheme://host[:port]`` is accepted: ``http``/``https`` schemes, a
    well-formed host, no userinfo, no path, query or fragment. Wildcards,
    spaces, bare hostnames and relative paths are rejected rather than
    silently widened, because a typo here would either break the workbench or
    expose it.

    Error messages deliberately identify the entry by its **position only**.
    A mistyped value may contain credentials or query tokens, and echoing it
    into a startup traceback / log would publish exactly what we refuse.

    Raises:
        ValueError: so a bad configuration fails at import/startup instead of
            turning into an open CORS policy.
    """
    entries = [item.strip() for item in raw.split(",") if item.strip()]
    if not entries:
        raise ValueError(
            f"{source} 已设置但没有可用的 origin；请填写明确的 http/https 地址，"
            "例如 http://127.0.0.1:8000"
        )
    origins: list[str] = []
    for index, entry in enumerate(entries, start=1):
        normalized = _validate_cors_origin(entry, source, index)
        if normalized not in origins:
            origins.append(normalized)
    return origins


#: One DNS label: letters/digits/hyphen, no leading/trailing hyphen.
_HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_IPV6_PART = re.compile(r"^[0-9A-Fa-f]{1,4}$")


def _is_valid_host(host: str) -> bool:
    """Reject spaces, wildcards, empty labels and malformed IPv6 literals."""
    if not host or len(host) > 253:
        return False
    if any(ch.isspace() for ch in host) or "*" in host:
        return False
    if ":" in host:  # IPv6 literal (urlsplit already stripped the brackets)
        return host.count("::") <= 1 and all(
            part == "" or _IPV6_PART.match(part) for part in host.split(":")
        )
    return all(_HOST_LABEL.match(label) for label in host.split("."))


def _validate_cors_origin(entry: str, source: str, index: int) -> str:
    label = f"{source} 第 {index} 项"
    value = entry.strip()
    if value == "*" or "*" in value:
        raise ValueError(
            f"{label} 是通配符 origin；请逐条列出明确的 http/https 地址"
        )
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"}:
        raise ValueError(f"{label} 不是合法 origin：必须以 http:// 或 https:// 开头")
    if not parts.hostname:
        raise ValueError(f"{label} 缺少主机名")
    if not _is_valid_host(parts.hostname):
        raise ValueError(
            f"{label} 的主机名不合法（不允许空格、通配符、空标签或非法字符）"
        )
    if parts.username or parts.password:
        raise ValueError(f"{label} 包含用户名或密码；origin 不允许携带凭据")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(
            f"{label} 包含路径、查询串或片段；只填写 scheme://host[:port]"
        )
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"{label} 的端口不合法") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"{label} 的端口超出 1-65535")
    # Browsers omit the default port from the Origin header; keep the
    # normalised list in the same shape so an explicit :443/:80 still matches.
    if (parts.scheme == "http" and port == 80) or (
        parts.scheme == "https" and port == 443
    ):
        port = None
    host = parts.hostname
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    return f"{parts.scheme.lower()}://{netloc.lower()}"


def _cors_allow_origins() -> list[str]:
    """Explicit origins only; ``CHINASTORY_CORS_ORIGINS`` overrides the list."""
    raw = os.environ.get(CORS_ORIGINS_ENV)
    if raw is None:
        return list(DEFAULT_DEV_CORS_ORIGINS)
    return parse_cors_origins(raw)


app = FastAPI(
    title="ChinaStory Agent",
    description=(
        "讲好中国故事 · 国际传播智能体 API：选题 / 证据 / 六阶段工作流 / 门控可视化。"
        "基于 AnyClaw Agent 框架改造（见 LICENSE.txt 与 README）。"
    ),
    version="0.7.0-v6.1-six-genre",
)

app.include_router(story_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allow_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _warm_kg_vocab() -> None:
    """后台预热图谱词表。

    词表是复合主题拆词检索的前提，首次构建需要扫描语义层资产（数秒）。这里放到
    启动后的后台线程里跑，不阻塞服务就绪，也不让第一个用户请求等待。
    """
    import threading

    def _run() -> None:
        try:
            from api.topic_expand import warm_vocab

            warm_vocab()
        except Exception:  # noqa: BLE001 - 预热失败不应影响服务启动
            logger.warning("kg vocab warmup failed", exc_info=True)

    threading.Thread(target=_run, name="kg-vocab-warmup", daemon=True).start()


@app.get("/api/health")
def health():
    return {"ok": True, "service": "anyclaw-api"}


@app.get("/api/meta")
def meta():
    return META


def _workflow_blocked(exc: BaseException, default_gate: str) -> HTTPException:
    """409 for a gate/stage refusal, preserving the existing ``blocked`` shape."""
    return HTTPException(
        status_code=409,
        detail={
            "gate": getattr(exc, "gate", default_gate),
            "status": "blocked",
            "reason": str(exc),
        },
    )


@app.post("/api/workflow/{task_id}/start")
def start_workflow(task_id: str):
    return {"ok": True, "data": workflow_state_machine.start(task_id).__dict__}


@app.post("/api/workflow/{task_id}/gate")
def decide_workflow_gate(task_id: str, decision: GateDecision, gate_schema_version: str = ""):
    try:
        gate = decision.gate.strip().upper()
        if story_session_store.exists(task_id) and gate in {EVIDENCE_GATE, JOINT_GATE, APPROVAL_GATE}:
            raise WorkflowError(decision.gate, "Use story task joint confirmation / trusted evaluation / canonical approval")
        # An unversioned B from a v1 client must never become a confirmation.
        if gate in {EVIDENCE_GATE, JOINT_GATE} and gate_schema_version != str(GATE_SCHEMA_VERSION):
            raise WorkflowError("schema", "A/B writes require gate_schema_version=2")
        state = workflow_state_machine.decide_gate(task_id, decision)
        return {"ok": True, "data": state.__dict__}
    except (KeyError, WorkflowError) as exc:
        raise _workflow_blocked(exc, "task") from exc


@app.post("/api/workflow/{task_id}/advance/{target}")
def advance_workflow(task_id: str, target: str):
    try:
        state = workflow_state_machine.advance(task_id, target.upper())
        return {"ok": True, "data": state.__dict__}
    except (KeyError, WorkflowError) as exc:
        raise _workflow_blocked(exc, "stage") from exc


def _task_binding_error(
    status_code: int, gate: str, reason: str, code: str
) -> HTTPException:
    """Structured 4xx for an unusable ``task_id`` (same shape as gate errors)."""
    return HTTPException(
        status_code=status_code,
        detail={"gate": gate, "code": code, "reason": reason},
    )


def _is_known_task(task_id: str) -> bool:
    """True when ``task_id`` names a task this API may bind a version to.

    Three legitimate sources, all supported before this change:

    * a Story Task session (``/api/story-tasks``),
    * a legacy workflow task (``/api/workflow/{id}/start``),
    * a task that already owns ContentVersions created by this endpoint
      (the server-assigned id returned from an earlier blank-``task_id`` call).

    Anything else is a client-invented id: it must not create a version.
    """
    return (
        story_session_store.exists(task_id)
        or workflow_state_machine.has(task_id)
        or bool(content_version_store.get_history(task_id))
    )


def _assert_confirmed_task_matches(payload: dict, confirmed) -> None:
    """Reject a request that contradicts the confirmed Story Task context."""
    if str(payload.get("genre") or "") != confirmed.genre:
        raise WorkflowError(JOINT_GATE, "genre conflicts with the confirmed task")
    if str(payload.get("language") or "") != confirmed.language:
        raise WorkflowError(JOINT_GATE, "language conflicts with the confirmed task")
    if str(payload.get("theme") or "").strip() != confirmed.topic.strip():
        raise WorkflowError(JOINT_GATE, "theme conflicts with the confirmed task")
    if confirmed.platform and str(payload.get("platform") or "") != confirmed.platform:
        raise WorkflowError(JOINT_GATE, "platform conflicts with the confirmed task")
    user_materials = str(payload.get("user_materials") or "")
    if user_materials and user_materials != confirmed.user_materials:
        raise WorkflowError(JOINT_GATE, "user materials differ from the submitted materials")


def _bind_generation_task(payload: dict, task_id: str) -> bool:
    """Validate an explicit task_id; return True for a formal Story Task.

    Legacy tasks keep the historical independent-generation path. A real
    Story Task is routed to formal Create only after confirmed-parameter and
    Gate checks; the legacy composer is never invoked for it.
    """
    if not task_id:
        return False
    if not _is_known_task(task_id):
        raise _task_binding_error(
            404,
            "task",
            "未找到该 task_id 对应的任务；留空 task_id 可新建独立任务。",
            "TASK_NOT_FOUND",
        )
    if not story_session_store.exists(task_id):
        return False
    workflow_state_machine.assert_create_ready(task_id)
    _assert_confirmed_task_matches(payload, story_session_store.get(task_id).task)
    return True


def _build_generation_payload(body: PostGenerateRequest) -> tuple[dict, str]:
    """Map the Define inputs (SPEC §5.1) onto composer kwargs.

    Returns ``(payload, requested_task_id)``. Legacy theme-only clients keep
    the exact kwargs they had before: ``topic``/``goal``/``audience`` are
    folded into ``theme`` + ``user_brief`` and never reach the tool signature.
    Raises 400 before any model call when both topic and theme are blank.
    """
    topic = (body.topic or "").strip()
    theme = (body.theme or "").strip()
    goal = (body.goal or "").strip()
    audience = (body.audience or "").strip()
    effective_theme = topic or theme
    if not effective_theme:
        raise HTTPException(status_code=400, detail="topic 不能为空（theme 亦可）")

    payload = body.model_dump()
    requested_task_id = str(payload.pop("task_id", "") or "").strip()
    payload.pop("topic", None)
    payload.pop("goal", None)
    payload.pop("audience", None)
    payload["theme"] = effective_theme

    brief_parts = [effective_theme]
    if goal:
        brief_parts.append(f"传播目标：{goal}")
    if audience:
        brief_parts.append(f"目标受众：{audience}")
    payload["user_brief"] = "\n".join(brief_parts) if (goal or audience) else None
    return payload, requested_task_id


@app.post("/api/posts/generate")
def generate_post(body: PostGenerateRequest):
    """Legacy single-shot generation with an optional task binding.

    This is **not** the Story Task Create stage: the composer consumes neither
    the confirmed NarrativePlan nor the Ground EvidencePack, so a successful
    call is a Draft independent post — never Gate-A/B/C-approved content.
    The ``task_id`` contract lives in :func:`_bind_generation_task`.
    """
    payload, requested_task_id = _build_generation_payload(body)
    try:
        from tools.story_post_gen import run_story_post_generation

        # Fail closed before the model call and before any store write.
        is_formal = _bind_generation_task(payload, requested_task_id)
        if is_formal:
            from api.create_service import ContentMasterError, CreateContextError, create_formal_task

            try:
                data = create_formal_task(
                    requested_task_id,
                    session_store=story_session_store,
                    version_store=content_version_store,
                    claim_store=claim_store,
                    claim_extractor=claim_extractor,
                    audit_store=generation_audit_store,
                )
                return {"ok": True, "data": data}
            except (ContentMasterError, CreateContextError) as exc:
                detail = {"gate": "create", "code": exc.code, "reason": exc.reason}
                if getattr(exc, "diagnostic_id", None):
                    detail["diagnostic_id"] = exc.diagnostic_id
                raise HTTPException(
                    status_code=story_router_module._formal_http_status(exc.code),
                    detail=detail,
                ) from exc

        result = run_story_post_generation(**payload)

        # Blocked/error paths never persist evidence and never create a version.
        if result.get("error"):
            result.pop("_evidence_pack", None)
            return {"ok": False, "data": result}

        canonical_content = str(result.get("post") or "").strip()
        pack_payload = result.pop("_evidence_pack", None)
        if not canonical_content:
            result["error"] = "生成结果为空，未创建 ContentVersion。"
            return {"ok": False, "data": result}
        if pack_payload is None:
            raise RuntimeError("successful generation missing canonical EvidencePack")

        # I2-B-003: a canonical pack is required before Claim snapshots.
        pack = EvidencePack.model_validate(pack_payload)

        if not pack.evidence_pack_id.strip():
            raise RuntimeError(
                "canonical EvidencePack has empty evidence_pack_id"
            )

        # Extract candidates only from the actual generated content.
        # This is sentence-level extraction, NOT fact verification.
        claim_candidates = claim_extractor.extract(canonical_content)
        claim_ids = [
            claim.claim_id
            for claim in claim_candidates
        ]

        # I2-B-003 does NOT infer semantic evidence support.
        # Extracted candidates retain evidence_ids=[].
        for candidate in claim_candidates:
            if candidate.evidence_ids:
                raise RuntimeError(
                    "candidate extraction must not auto-bind evidence_ids"
                )

        # Reject known immutable Claim collisions before the first write.
        # This reduces common partial-write failures, but is not a transaction.
        for candidate in claim_candidates:
            existing_claim = claim_store.get(
                pack.evidence_pack_id,
                candidate.claim_id,
            )

            if (
                existing_claim is not None
                and existing_claim != candidate
            ):
                raise ClaimStoreError(
                    "claim collision: "
                    f"evidence_pack_id={pack.evidence_pack_id}, "
                    f"claim_id={candidate.claim_id}"
                )

        # IMPORTANT: stores are currently independent in-memory stores.
        # Write snapshots before creating a visible ContentVersion.
        evidence_pack_store.put(pack)
        claim_store.put_many(
            pack.evidence_pack_id,
            claim_candidates,
        )

        task_id = requested_task_id or str(uuid4())

        version = content_version_store.create_initial_version(
            task_id,
            canonical_content,
            evidence_pack_id=pack.evidence_pack_id,
            claim_ids=claim_ids,
        )

        # Additive response fields; preserve all existing response fields.
        result["task_id"] = task_id
        result["evidence_pack_id"] = pack.evidence_pack_id
        result["content_version_id"] = version.content_version_id
        result["claim_ids"] = list(version.claim_ids)
        return {"ok": True, "data": result}
    except HTTPException:
        # A deliberate 4xx (unknown task_id, unwired Story Task generation)
        # must reach the client unchanged instead of becoming a 500.
        raise
    except WorkflowError as e:
        raise HTTPException(
            status_code=409,
            detail={"gate": e.gate, "reason": e.reason, "code": "GATE_NOT_READY"},
        ) from e
    except ModuleNotFoundError as e:
        raise dependency_unavailable(e) from e
    except Exception as e:
        fail_internal(e, logger=logger, context="POST /api/posts/generate")


class EvaluationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_version_id: str
    task_id: str = ""
    expected_content_sha256: str = ""


# --- S1-5A: explicit evaluation entry consistency + atomic evaluation writes --
# A formal revision child version is evaluated exactly once by the revision
# pipeline, which supplies the plan-derived protected-fact list (S1-4A/S1-4B).
# The ordinary explicit endpoint does not pass that list, so re-running
# it on the same child can only produce a second, protection-less result. The
# child is therefore reported as already bound instead of being re-evaluated.
#
# ``EVALUATION_WRITE_LOCK`` makes "result + audit" one observable unit for the
# in-process stores. It is never held while a model judge runs.
EVALUATION_WRITE_LOCK = RLock()

# Pending revision evaluations are internal to that operation until its
# final record succeeds or the operation has finished rolling back.
_pending_revision_evaluations = set()


def _require_committed_evaluation(evaluation_id):
    # Caller holds EVALUATION_WRITE_LOCK while checking and reading.
    if evaluation_id in _pending_revision_evaluations:
        raise HTTPException(status_code=404, detail="evaluation not found")


@contextmanager
def _revision_write_scope():
    owned = set()

    def register(key):
        with EVALUATION_WRITE_LOCK:
            if (key in _pending_revision_evaluations
                    or evaluation_result_store.get(key) is not None
                    or evaluation_audit_store.get(key) is not None):
                raise EvaluationStoreError("revision evaluation identity collision")
            owned.add(key)
            _pending_revision_evaluations.add(key)

    try:
        yield register
    finally:
        with EVALUATION_WRITE_LOCK:
            _pending_revision_evaluations.difference_update(owned)



class RevisionEvaluationBindingError(Exception):
    """Bound revision provenance is present but incomplete or contradictory."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def bound_revision_evaluation_id(version):
    """Classify a formal target without deriving lineage from master_ref."""
    if version.content_role != "target":
        return None
    parent_id = version.parent_version_id
    source_id = version.revision_of_evaluation_id
    meta = version.revision_metadata
    if parent_id is None and source_id is None and meta is None:
        return None

    def incomplete(reason):
        raise RevisionEvaluationBindingError("REVISION_SOURCE_INCOMPLETE", reason)

    if not isinstance(meta, dict):
        incomplete("revision metadata is missing")
    revision_id = meta.get("revision_id")
    bound_id = meta.get("new_evaluation_id")
    ids = (parent_id, source_id, revision_id, bound_id)
    if not all(isinstance(key, str) and key.strip() and key == key.strip() for key in ids):
        incomplete("revision references are incomplete")
    if (source_id != meta.get("source_evaluation_id") or source_id == bound_id
            or parent_id == version.content_version_id):
        incomplete("revision references disagree")
    try:
        parent = content_version_store.get_version(parent_id)
    except VersioningError:
        incomplete("revision parent is missing")
    if parent.task_id != version.task_id or parent.content_role != "target":
        incomplete("invalid revision parent")

    # A multi-round record's top-level evaluation may belong to a later child.
    record = revision_record_store.get(revision_id)
    if (not record or record.get("revision_id") != revision_id
            or record.get("task_id") != version.task_id
            or not isinstance(record.get("iterations"), list)):
        incomplete("revision record is unavailable")
    rows = [row for row in record["iterations"] if isinstance(row, dict)
            and row.get("new_version_id") == version.content_version_id]
    if len(rows) != 1:
        incomplete("revision child has no unique iteration")
    row = rows[0]
    if (type(meta.get("iteration")) is not int or meta["iteration"] < 1
            or row.get("iteration") != meta["iteration"]
            or row.get("base_version_id") != parent_id
            or row.get("source_evaluation_id") != source_id
            or row.get("new_evaluation_id") != bound_id):
        incomplete("revision iteration disagrees with version")

    with EVALUATION_WRITE_LOCK:
        source = evaluation_result_store.get(source_id)
        bound = evaluation_result_store.get(bound_id)
        audit = evaluation_audit_store.get(bound_id)
    for result, key, item in ((source, source_id, parent), (bound, bound_id, version)):
        if (result is None or result.evaluation_id != key or result.task_id != item.task_id
                or result.content_version_id != item.content_version_id
                or result.content_sha256 != sha256(item.content.encode("utf-8")).hexdigest()):
            incomplete("evaluation does not match its version")
    part1 = audit.get("part1") if isinstance(audit, dict) else None
    if (not isinstance(part1, dict)
            or part1.get("content_version_id") != version.content_version_id
            or part1.get("task_id") != version.task_id
            or part1.get("content_sha256") != bound.content_sha256
            or part1.get("status") not in {"BLOCKED", "PASS"}
            or part1.get("status") != row.get("part1_status")
            or part1.get("protected_fact_status") != row.get("protected_fact_status")
            or bound.status != row.get("new_evaluation_status")):
        incomplete("revision evaluation and audit disagree")
    return bound_id, revision_id


def commit_formal_evaluation(evaluation_id: str, outcome, fact_lock=None):
    """Persist one evaluation result and its audit as a single unit.

    Failure removes only the objects created by this call, so a failed write can
    never leave a result without its audit (or the reverse). S1-5B adds the fact
    lock to the same unit: a result, its audit and its lock are written and
    rolled back together.
    """
    undo = []

    def _rollback() -> None:
        for rollback in reversed(undo):
            try:
                rollback()
            except Exception as rollback_exc:  # noqa: BLE001
                log_exception(logger, "evaluation write rollback", rollback_exc)

    try:
        with EVALUATION_WRITE_LOCK:
            try:
                if evaluation_id in _pending_revision_evaluations:
                    raise EvaluationStoreError("evaluation identity collision")
                if outcome.result.evaluation_id != evaluation_id:
                    raise EvaluationStoreError("evaluation identity mismatch")
                undo.append(evaluation_result_store.put_new_tracked(outcome.result))
                undo.append(
                    evaluation_audit_store.put_new_tracked(
                        evaluation_id,
                        {
                            "part1": asdict(outcome.part1),
                            "step_audit": outcome.step_audit,
                            "judge_execution": outcome.judge_execution,
                            "trusted_context": outcome.trusted_context,
                        },
                    )
                )
                if fact_lock is not None:
                    fact_lock_store.register_write(fact_lock, undo)
            except Exception:
                # Keep GET outside the entire rollback, including undo callbacks.
                _rollback()
                raise
    except FactLockError as exc:
        log_exception(logger, "POST /api/evaluations/run fact lock", exc)
        raise HTTPException(status_code=409, detail={
            "gate": "evaluation", "code": exc.code,
            "reason": "the version cannot accept another fact lock",
        }) from exc
    except EvaluationStoreError as exc:
        log_exception(logger, "POST /api/evaluations/run persistence", exc)
        raise HTTPException(
            status_code=409,
            detail={
                "gate": "evaluation",
                "code": "EVALUATION_WRITE_CONFLICT",
                "reason": "evaluation result or audit was rejected by the store",
            },
        ) from exc
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "POST /api/evaluations/run persistence", exc)
        raise HTTPException(
            status_code=500,
            detail={
                "gate": "evaluation",
                "code": "EVALUATION_WRITE_FAILED",
                "reason": "evaluation result or audit could not be persisted",
            },
        ) from exc


# One in-process lane per version, independent of the short commit lock.
# Waiting callers re-resolve trusted inputs after acquiring their lane.
_draft_lanes = WeakValueDictionary()
_draft_lane_guard = Lock()


@contextmanager
def _draft_lane(version_id):
    with _draft_lane_guard:
        lane = _draft_lanes.get(version_id)
        if lane is None:
            lane = Lock()
            _draft_lanes[version_id] = lane
    with lane:
        yield


def _reuse_initial_evaluation(version, prepared, formal_pack):
    """Reuse a successful initial evaluation only with its complete, matching audit."""
    if version.content_role != "target":
        return None
    with EVALUATION_WRITE_LOCK:
        lock = fact_lock_store.for_version(version.content_version_id)
        if lock is None:
            return None
        eid = lock.identity.evaluation_id
        result = evaluation_result_store.get(eid)
        audit = evaluation_audit_store.get(eid)
    try:
        if not isinstance(audit, dict) or audit.get("part1") is None:
            raise FactLockError("missing audit")
        checked = build_fact_lock(
            version=version, evaluation=result, part1=audit["part1"],
            evidence_pack=formal_pack,
        )
        if checked != lock:
            raise FactLockError("stale version, evidence or audit")
    except FactLockError as exc:
        raise HTTPException(status_code=409, detail={
            "gate": "evaluation", "code": "FACT_LOCK_REVALIDATION_REQUIRED",
            "reason": "the saved evaluation cannot be reused in the current context",
        }) from exc
    return {
        "ok": True, "data": result.model_dump(mode="json"),
        "evaluation_input": asdict(prepared),
        "part1": audit["part1"], "step_audit": audit.get("step_audit"),
        "judge_execution": audit.get("judge_execution"),
        "trusted_context": audit.get("trusted_context"),
        "fact_lock": lock.to_snapshot(),
    }


@app.post("/api/evaluations/run")
def run_evaluation(body: EvaluationRunRequest):
    """Resolve same-version concurrent POSTs in order, with no global model lock."""
    with _draft_lane(body.content_version_id.strip()):
        return _run_evaluation_once(body)


def _run_evaluation_once(body: EvaluationRunRequest):
    """Explicit evaluation using canonical in-memory store snapshots."""

    version_id = body.content_version_id.strip()
    if not version_id:
        raise HTTPException(
            status_code=400,
            detail="content_version_id is required",
        )

    try:
        version = content_version_store.get_version(version_id)
    except VersioningError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    if not version.task_id.strip():
        raise HTTPException(
            status_code=409,
            detail="content version has no canonical task_id",
        )

    requested_task_id = body.task_id.strip()

    if (
        requested_task_id
        and requested_task_id != version.task_id
    ):
        raise HTTPException(
            status_code=409,
            detail="task_id does not match canonical content version",
        )

    # S1-2: formal master/target versions resolve a trusted evaluation input
    # (version + master/target link + Claim snapshots + canonical pack +
    # candidate association) before any deterministic Part 1 adapter runs.
    # No Judge, no fabricated scores, no Store mutation here.
    if is_formal_content_version(version):
        try:
            prepared, formal_claims, formal_pack = (
                resolve_formal_evaluation_context(
                    version_id,
                    version_store=content_version_store,
                    claim_store=claim_store,
                    evidence_pack_store=evidence_pack_store,
                    task_id=requested_task_id,
                    expected_content_sha256=body.expected_content_sha256,
                )
            )
        except FormalClaimAssociationError as exc:
            raise HTTPException(
                status_code=404 if exc.code == "VERSION_NOT_FOUND" else 409,
                detail=f"{exc.code}: {exc.reason}",
            ) from exc
        # S1-5A: a formal revision child already owns the evaluation produced by
        # the revision pipeline, which is the only place the plan-derived
        # protected-fact list exists. Re-running the explicit endpoint would
        # judge the same version again without that protection, so refuse before
        # any judge provider is called and before anything is written.
        try:
            bound = bound_revision_evaluation_id(version)
        except RevisionEvaluationBindingError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "gate": "evaluation",
                    "code": exc.code,
                    "reason": exc.reason,
                },
            ) from exc
        if bound is not None:
            bound_evaluation_id, bound_revision_id = bound
            raise HTTPException(
                status_code=409,
                detail={
                    "gate": "evaluation",
                    "code": "REVISION_EVALUATION_BOUND",
                    "reason": (
                        "this revision version already has its bound formal "
                        "evaluation; re-running the explicit endpoint would "
                        "drop the protected-fact context"
                    ),
                    "evaluation_id": bound_evaluation_id,
                    "revision_id": bound_revision_id,
                    "hint": (
                        "read the bound result with "
                        "GET /api/evaluations/{evaluation_id}"
                    ),
                },
            )
        saved = _reuse_initial_evaluation(version, prepared, formal_pack)
        if saved is not None:
            return saved
        evaluation_id = str(uuid4())
        try:
            semantic_judge, content_judge = evaluation_judge_provider()
        except Exception as exc:
            log_exception(logger, "POST /api/evaluations/run judges", exc)
            raise HTTPException(
                status_code=503,
                detail={"gate": "evaluation", "code": "EVALUATION_JUDGE_UNAVAILABLE",
                        "reason": "evaluation judge provider failed"},
            ) from exc
        try:
            outcome = evaluate_formal_content_version(
                formal_input=prepared,
                claims=formal_claims,
                evidence_pack=formal_pack,
                version_store=content_version_store,
                session_store=story_session_store,
                evaluation_id=evaluation_id,
                semantic_judge=semantic_judge,
                judge=content_judge,
            )
        except FormalEvaluationError as exc:
            status_code = (
                503
                if exc.code in {
                    "MODEL_UNAVAILABLE",
                    "EVALUATION_MODEL_FAILED",
                }
                else 409
            )
            detail = {
                "gate": "evaluation",
                "code": exc.code,
                "reason": exc.reason,
            }
            if exc.diagnostic_id:
                detail["diagnostic_id"] = exc.diagnostic_id
            if exc.step_audit is not None:
                detail["step_audit"] = exc.step_audit
            judge_exec = getattr(exc, "judge_execution", None)
            if judge_exec is not None:
                detail["judge_execution"] = judge_exec
            raise HTTPException(status_code=status_code, detail=detail) from exc

        # S1-5B: an initial draft that really passed Part 1 owns a fact lock.
        # The lock is derived from the same trusted artifacts that are about to
        # be committed (version + evaluation + Part 1 + canonical pack). A
        # target PASS lacking a verifiable lock cannot be committed as a
        # successful formal evaluation. Blocked outcomes retain their audit.
        fact_lock, fact_lock_reason = try_build_initial_lock(
            version=version,
            evaluation=outcome.result,
            part1=outcome.part1,
            evidence_pack=formal_pack,
        )
        if (version.content_role == "target" and outcome.part1.status == "PASS"
                and fact_lock is None):
            raise HTTPException(
                status_code=409,
                detail={
                    "gate": "evaluation",
                    "code": "FACT_LOCK_REQUIRED",
                    "reason": "cannot commit a passing target evaluation without its fact lock",
                    "cause": fact_lock_reason.partition(":")[0],
                },
            )
        commit_formal_evaluation(evaluation_id, outcome, fact_lock=fact_lock)
        return {
            "ok": True,
            "data": outcome.result.model_dump(mode="json"),
            "evaluation_input": asdict(prepared),
            "part1": asdict(outcome.part1),
            "step_audit": outcome.step_audit,
            "judge_execution": outcome.judge_execution,
            "trusted_context": outcome.trusted_context,
            "fact_lock": (
                fact_lock.to_snapshot()
                if fact_lock is not None
                else {"created": False, "reason": fact_lock_reason}
            ),
        }

    pack_id = (version.evidence_pack_id or "").strip()

    if not pack_id:
        raise HTTPException(
            status_code=409,
            detail="content version missing evidence_pack_id",
        )

    # The caller cannot supply Claims. Resolve exact snapshots from Store.
    # Missing Claim snapshots fail closed before EvaluationResult creation.
    if version.claim_ids:
        try:
            stored_claims = claim_store.get_many(
                pack_id,
                version.claim_ids,
            )
        except ClaimStoreError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"claim snapshots unavailable: {exc}",
            ) from exc
    else:
        stored_claims = []

    claims_by_id = {
        claim.claim_id: claim
        for claim in stored_claims
    }

    # Missing EvidencePack is not a PASS and not a fabricated pack.
    # Existing Part 1 handles None as a blocking condition.
    try:
        pack = evidence_pack_store.get(pack_id)
    except EvidenceStoreError:
        pack = None

    # No judge has been implemented or configured in this milestone.
    # Never provide fabricated dimension scores.
    result = evaluate_content_version(
        version.content_version_id,
        content_version_store,
        claims_by_id,
        pack,
        judge=None,
    )

    evaluation_result_store.put(result)

    # ok=True means the evaluation operation produced a result.
    # It does not imply PASS, SUPPORTED, ACCEPT or APPROVED.
    return {
        "ok": True,
        "data": result.model_dump(mode="json"),
    }


class RevisionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_version_id: str
    evaluation_id: str
    task_id: str = ""
    expected_content_sha256: str = ""
    max_iterations: int = 1


@app.post("/api/revisions/run")
def run_revision(body: RevisionRunRequest):
    """Run one bounded formal directed revision + re-evaluation cycle."""
    if not body.content_version_id.strip() or not body.evaluation_id.strip():
        raise HTTPException(
            status_code=400,
            detail="content_version_id and evaluation_id are required",
        )
    try:
        generator = revision_generator_provider()
    except Exception as exc:
        log_exception(logger, "POST /api/revisions/run generator", exc)
        raise HTTPException(
            status_code=503,
            detail={
                "gate": "revision",
                "code": "REVISION_GENERATOR_UNAVAILABLE",
                "reason": "revision generator provider failed",
            },
        ) from exc
    if generator is None:
        raise HTTPException(
            status_code=503,
            detail={
                "gate": "revision",
                "code": "REVISION_GENERATOR_UNAVAILABLE",
                "reason": "revision model is disabled; set REVISION_ENABLE_LIVE=1 or inject a generator",
            },
        )
    try:
        semantic_judge, content_judge = evaluation_judge_provider()
    except Exception as exc:
        log_exception(logger, "POST /api/revisions/run judges", exc)
        raise HTTPException(
            status_code=503,
            detail={
                "gate": "revision",
                "code": "EVALUATION_JUDGE_UNAVAILABLE",
                "reason": "evaluation judge provider failed",
            },
        ) from exc
    from api.formal_revision import FormalRevisionError, run_formal_revision

    with EVALUATION_WRITE_LOCK:
        _require_committed_evaluation(body.evaluation_id.strip())
        base_evaluation = evaluation_result_store.get(body.evaluation_id.strip())
    try:
        with _revision_write_scope() as register_pending:
            outcome = run_formal_revision(
                base_version_id=body.content_version_id.strip(),
                evaluation_id=body.evaluation_id.strip(),
                version_store=content_version_store,
                claim_store=claim_store,
                evidence_pack_store=evidence_pack_store,
                evaluation_result_store=evaluation_result_store,
                evaluation_audit_store=evaluation_audit_store,
                session_store=story_session_store,
                revision_store=revision_record_store,
                generator=generator,
                semantic_judge=semantic_judge,
                content_judge=content_judge,
                claim_extractor=claim_extractor,
                task_id=body.task_id.strip(),
                expected_content_sha256=body.expected_content_sha256.strip(),
                max_iterations=body.max_iterations,
                require_untagged=True,
                fact_lock_store=fact_lock_store,
                before_evaluation_write=register_pending,
            )
    except FormalRevisionError as exc:
        if exc.code in {
            "VERSION_NOT_FOUND",
            "EVALUATION_NOT_FOUND",
            "TASK_SESSION_MISSING",
        }:
            status_code = 404
        elif exc.code in {
            "MODEL_UNAVAILABLE",
            "MODEL_EXECUTION_FAILED",
            "REVISION_GENERATOR_UNAVAILABLE",
        }:
            status_code = 503
        elif exc.code in {"REVISION_PERSISTENCE_FAILED", "REVISION_RECORD_FAILED", "REVISION_FAILED"}:
            status_code = 500
        else:
            status_code = 409
        detail = {
            "gate": "revision",
            "code": exc.code,
            "reason": exc.reason,
        }
        if exc.diagnostic_id:
            detail["diagnostic_id"] = exc.diagnostic_id
        if exc.revision_id:
            detail["revision_id"] = exc.revision_id
        if exc.revision_record is not None:
            detail["revision_record"] = exc.revision_record
        raise HTTPException(status_code=status_code, detail=detail) from exc
    new_version = None
    try:
        v = content_version_store.get_version(outcome.new_version_id).model_copy(deep=True)
        new_version = v.model_dump(mode="json")
    except VersioningError:
        new_version = None
    return {
        "ok": True,
        "data": {
            "revision_id": outcome.revision_id,
            "status": outcome.status,
            "task_id": outcome.task_id,
            "base_version_id": outcome.base_version_id,
            "new_version_id": outcome.new_version_id,
            "source_evaluation_id": outcome.source_evaluation_id,
            "new_evaluation_id": outcome.new_evaluation.evaluation_id,
            "base_evaluation": (
                base_evaluation.model_dump(mode="json") if base_evaluation is not None else None
            ),
            "new_evaluation": outcome.new_evaluation.model_dump(mode="json"),
            "comparison": outcome.comparison,
            "revision_plan": outcome.revision_plan,
            "generator_execution": outcome.generator_execution,
            "new_version": new_version,
            "iterations": outcome.iterations,
            "revision_record": outcome.revision_record,
            "fact_lock": outcome.fact_lock,
        },
    }


@app.get("/api/revisions/{revision_id}")
def get_revision(revision_id: str):
    record = revision_record_store.get(revision_id.strip()) if revision_id.strip() else None
    if record is None:
        raise HTTPException(status_code=404, detail="revision not found")
    return {"ok": True, "data": record}


@app.get("/api/evaluations/{evaluation_id}")
def get_evaluation(
    evaluation_id: str,
    task_id: str = "",
):
    """Read a stored evaluation result without reevaluating content."""

    # S1-5A: read the result/audit pair under the same lock the writer uses, so
    # a reader never observes the result of an in-flight write that has no audit.
    with EVALUATION_WRITE_LOCK:
        _require_committed_evaluation(evaluation_id)
        result = evaluation_result_store.get(evaluation_id)
        sidecar = evaluation_audit_store.get(evaluation_id)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="evaluation not found",
        )

    if task_id.strip() and task_id.strip() != result.task_id:
        raise HTTPException(
            status_code=409,
            detail="task_id does not match evaluation",
        )

    payload = {
        "ok": True,
        "data": result.model_dump(mode="json"),
    }
    if sidecar is not None:
        payload.update(
            {
                "part1": sidecar.get("part1"),
                "step_audit": sidecar.get("step_audit"),
                "judge_execution": sidecar.get("judge_execution"),
                "trusted_context": sidecar.get("trusted_context"),
            }
        )
    return payload


@app.get("/api/fact-locks/{version_id}/{evaluation_id}")
def get_fact_lock(version_id: str, evaluation_id: str, task_id: str = ""):
    """Read one stored fact lock. Read-only: locks are never accepted here."""
    version_key = version_id.strip()
    evaluation_key = evaluation_id.strip()
    if not version_key or not evaluation_key:
        raise HTTPException(
            status_code=400, detail="version_id and evaluation_id are required"
        )
    with EVALUATION_WRITE_LOCK:
        _require_committed_evaluation(evaluation_key)
        snapshot = fact_lock_store.get_snapshot(version_key, evaluation_key)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="fact lock not found")
    if task_id.strip() and task_id.strip() != snapshot.get("task_id"):
        raise HTTPException(status_code=409, detail="task_id does not match fact lock")
    return {"ok": True, "data": snapshot}


# --- S1-5D: read-only canonical views for the formal workbench -------------
# These endpoints never mutate a Store, never write an evaluation or a review,
# and never accept client-supplied gate/evidence/claim state. All data is read
# from the current in-memory canonical Stores of this service session.

@app.get("/api/content-versions")
def list_content_versions(task_id: str = ""):
    """List canonical content versions for one task in this service session."""
    key = task_id.strip()
    if not key:
        raise HTTPException(status_code=400, detail="task_id is required")
    versions = content_version_store.get_history(key)
    return {
        "ok": True,
        "data": [version.model_dump(mode="json") for version in versions],
        "persistence": "session_memory",
    }


@app.get("/api/content-versions/{version_id}")
def get_content_version(version_id: str):
    """Read one canonical content version without modifying it."""
    try:
        version = content_version_store.get_version(version_id.strip())
    except VersioningError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "data": version.model_dump(mode="json")}


@app.get("/api/evidence-packs/{pack_id}")
def get_evidence_pack(pack_id: str):
    """Read one canonical EvidencePack and its stored Claim snapshots."""
    try:
        pack = evidence_pack_store.get(pack_id.strip())
    except EvidenceStoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    claims = claim_store.all(pack_id.strip())
    return {
        "ok": True,
        "data": pack.model_dump(mode="json"),
        "claims": [claim.model_dump(mode="json") for claim in claims],
    }


@app.get("/api/evaluations")
def list_evaluations(content_version_id: str = "", task_id: str = ""):
    """Read already committed evaluations so callers do not re-run models."""
    version_key = content_version_id.strip()
    task_key = task_id.strip()
    if not version_key and not task_key:
        raise HTTPException(
            status_code=400, detail="content_version_id or task_id is required"
        )
    with EVALUATION_WRITE_LOCK:
        committed = [
            result for result in evaluation_result_store.all()
            if (not version_key or result.content_version_id == version_key)
            and (not task_key or result.task_id == task_key)
        ]
        rows = []
        for result in committed:
            sidecar = evaluation_audit_store.get(result.evaluation_id)
            lock = fact_lock_store.get_snapshot(
                result.content_version_id, result.evaluation_id
            )
            rows.append({
                "data": result.model_dump(mode="json"),
                "part1": sidecar.get("part1") if sidecar else None,
                "step_audit": sidecar.get("step_audit") if sidecar else None,
                "judge_execution": sidecar.get("judge_execution") if sidecar else None,
                "trusted_context": sidecar.get("trusted_context") if sidecar else None,
                "fact_lock": lock,
            })
    return {"ok": True, "data": rows}


@app.get("/api/human-reviews/{task_id}/{version_id}/{evaluation_id}")
def get_human_review(task_id: str, version_id: str, evaluation_id: str):
    """Read the latest persisted human review decision, if any. Read-only."""
    decision = human_review_store.latest_review_for(
        task_id.strip(), version_id.strip(), evaluation_id.strip()
    )
    if decision is None:
        raise HTTPException(status_code=404, detail="human review not found")
    return {"ok": True, "data": decision.model_dump(mode="json")}


class CoverageInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_version_id: str
    task_id: str = ""
    expected_content_sha256: str = ""


# 最新版 Obsidian 非遗图谱只读浏览结果缓存（AuraDB 拉取 1000 条较慢，避免前端重复等待）
_KG_OVERVIEW_CACHE = {}
_KG_OVERVIEW_CACHE_TTL = 300.0


@app.get("/api/kg/status")
def kg_status_endpoint(probe: bool = False):
    """Neo4j 图谱连接状态（无副作用；probe=True 时做真实连接验证）。"""
    from api.neo4j_client import kg_status as _kg_status

    status = _kg_status(probe=probe)
    if status.get("connected"):
        status["backend"] = "ich_obsidian"
        return status
    from api import kg_shared_fallback as _shared

    if _shared.is_enabled():
        shared = _shared.shared_status(probe=probe)
        if shared:
            return shared
    return status


@app.get("/api/kg/all")
def kg_all(limit: int = 500):
    """全量只读浏览：最新版 Obsidian 非遗图谱全部 Claim 证据链 + label 统计。"""
    from api.kg_ich_adapter import (
        MAX_LIMIT as ICH_MAX_LIMIT,
        ich_records_to_api_rows,
        retrieve_ich_overview,
    )
    from api.neo4j_client import Neo4jConfigError, Neo4jConnectionError, is_configured

    if not 1 <= limit <= ICH_MAX_LIMIT:
        raise HTTPException(status_code=400, detail=f"limit 必须在 1..{ICH_MAX_LIMIT}")
    if not is_configured():
        from api import kg_shared_fallback as _shared

        if _shared.is_enabled():
            cache_key = f"shared:{limit}"
            cached = _KG_OVERVIEW_CACHE.get(cache_key)
            if cached and time.monotonic() - cached[0] < _KG_OVERVIEW_CACHE_TTL:
                return cached[1]
            shared = _shared.shared_all(limit)
            if shared:
                _KG_OVERVIEW_CACHE[cache_key] = (time.monotonic(), shared)
                return shared
        return {"ok": False, "reason": "Neo4j 未配置：请在 .env 配置 NEO4J_URI / NEO4J_PASSWORD。"}
    try:
        from api.neo4j_client import get_driver, read_settings

        database = read_settings().database
        cache_key = f"{database}:{limit}"
        cached = _KG_OVERVIEW_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < _KG_OVERVIEW_CACHE_TTL:
            return cached[1]
        data = retrieve_ich_overview(get_driver(), database=database, limit=limit)
        result = {
            "ok": True,
            "stats": data["stats"],
            "total": data["total"],
            "records": ich_records_to_api_rows(data["records"]),
        }
        _KG_OVERVIEW_CACHE[cache_key] = (time.monotonic(), result)
        if len(_KG_OVERVIEW_CACHE) > 8:
            oldest = min(_KG_OVERVIEW_CACHE, key=lambda k: _KG_OVERVIEW_CACHE[k][0])
            del _KG_OVERVIEW_CACHE[oldest]
        return result
    except (Neo4jConfigError, Neo4jConnectionError) as exc:
        return {"ok": False, "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "GET /api/kg/all", exc)
        return {"ok": False, "reason": f"图谱检索异常：{exc.__class__.__name__}"}


@app.get("/api/kg/overview")
def kg_overview():
    """知识库总览：从已入库的图谱资产统计真实覆盖范围（门类/地区/来源/实体）。"""
    from api.kg_catalog import overview_payload

    try:
        return overview_payload()
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "GET /api/kg/overview", exc)
        return {"ok": False, "reason": f"知识库总览统计异常：{exc.__class__.__name__}"}


@app.post("/api/kg/preview")
def kg_preview(body: KgPreviewRequest):
    """只读预览图谱检索结果（不进入任何 Store，不产生 EvidencePack）。"""
    from api.kg_ich_adapter import ich_records_to_api_rows, retrieve_ich_preview
    from api.neo4j_client import Neo4jConfigError, Neo4jConnectionError

    topic = (body.topic or "").strip()
    if not topic:
        raise HTTPException(status_code=400, detail="topic 不能为空")
    try:
        from api.neo4j_client import get_driver, is_configured, read_settings

        if not is_configured():
            from api import kg_shared_fallback as _shared

            if _shared.is_enabled():
                shared = _shared.shared_preview_expanded(topic)
                if shared:
                    return shared
            return {
                "ok": False,
                "topic": topic,
                "reason": "Neo4j 未配置：请在 .env 配置 NEO4J_URI / NEO4J_PASSWORD。",
            }
        records = retrieve_ich_preview(
            get_driver(), topic=topic, database=read_settings().database
        )
        return {
            "ok": True,
            "topic": topic,
            "count": len(records),
            "records": ich_records_to_api_rows(records),
        }
    except (Neo4jConfigError, Neo4jConnectionError) as exc:
        return {"ok": False, "topic": topic, "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001
        log_exception(logger, "POST /api/kg/preview", exc)
        return {"ok": False, "topic": topic, "reason": f"图谱检索异常：{exc.__class__.__name__}"}


@app.post("/api/workflow/{task_id}/supplement")
def supplement_task_evidence(task_id: str, body: SupplementRequest):
    """S1-5C 主动补证：检索新材料，构建子证据包（保留父包，fail-closed）。"""
    from api.supplement_service import run_supplement

    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空（主题 + 具体问题）")
    try:
        session = story_session_store.get(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="task 不存在")
    if session.ground is None or not (session.ground.evidence_pack_id or "").strip():
        raise HTTPException(
            status_code=409,
            detail="该任务还没有证据包：请先完成 Ground，再进行补证检索。",
        )
    try:
        base_pack = evidence_pack_store.get(session.ground.evidence_pack_id)
    except EvidenceStoreError:
        raise HTTPException(status_code=404, detail="基础证据包不存在")

    outcome = run_supplement(base_pack, question)
    payload = {
        "ok": outcome.ok,
        "task_id": task_id,
        "base_pack_id": outcome.base_pack_id,
        "added_count": outcome.added_count,
        "duplicates_skipped": outcome.duplicates_skipped,
        "local_row_count": outcome.local_row_count,
        "kg_row_count": outcome.kg_row_count,
        "note": outcome.note,
        "reason": outcome.reason,
        "applied": False,
    }
    if not outcome.ok or outcome.child_pack is None:
        return payload

    try:
        evidence_pack_store.put(outcome.child_pack)
    except EvidenceStoreError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"子证据包写入失败（fail-closed，父包未受影响）：{exc}",
        )
    payload["child_pack_id"] = outcome.child_pack.evidence_pack_id
    payload["child_item_count"] = outcome.child_item_count
    payload["new_evidence_ids"] = outcome.new_evidence_ids

    state = workflow_state_machine.get(task_id)
    if body.apply and state.stage == "PLAN" and not session.joint_confirmed:
        # 仅在「已挂 Ground、尚未确认方案」阶段允许把 Ground 绑定升级为子包；
        # 确认后的换包按规范必须显式返回 Ground/Plan，绝不静默替换。
        digest = GroundDigest(
            evidence_pack_id=outcome.child_pack.evidence_pack_id,
            source_ids=[s.source_id for s in outcome.child_pack.sources],
            evidence_ids=[i.evidence_id for i in outcome.child_pack.items],
            retrieval_note=outcome.note,
            sources=list(outcome.child_pack.sources),
        )
        session.ground = digest
        payload["applied"] = True
        payload["apply_note"] = "已把任务当前证据包升级为子证据包（方案确认前）。"
    elif body.apply:
        payload["apply_note"] = (
            "任务已进入确认/生成阶段：子证据包已入 Store 但未自动换绑；"
            "按规范需显式返回 Ground/Plan 才能使用新包。"
        )
    return payload


@app.post("/api/coverage/inspect")
def inspect_content_coverage(body: CoverageInspectRequest):
    """Compute a read-only Coverage view from canonical stores."""

    version_id = body.content_version_id.strip()

    if not version_id:
        raise HTTPException(
            status_code=400,
            detail="content_version_id is required",
        )

    try:
        index = inspect_canonical_coverage(
            content_version_id=version_id,
            version_store=content_version_store,
            claim_store=claim_store,
            evidence_pack_store=evidence_pack_store,
            task_id=body.task_id,
            expected_content_sha256=body.expected_content_sha256,
        )

    except VersioningError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc

    except CoverageIntegrityError as exc:
        # Deliberate first-party refusal: every message is a controlled
        # explanation (ids / revision mismatches), never upstream SDK text.
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc

    except (ClaimStoreError, EvidenceStoreError) as exc:
        # Bounded store errors (missing / colliding canonical ids).
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc

    except HTTPException:
        # A deliberate HTTP error raised deeper must keep its status/reason;
        # the generic branch below only exists for unexpected failures.
        raise

    except Exception as exc:
        # Anything else is unexpected: log type + call chain only, and give
        # the client a stable message instead of arbitrary exception text.
        log_exception(logger, "POST /api/coverage/inspect", exc)
        raise HTTPException(
            status_code=409,
            detail="Coverage 检查输入不一致或已过期，请刷新后重试。",
        ) from exc

    # S1-2: formal versions also expose the read-only candidate-reference ->
    # formal-Claim association computed from the same canonical stores.
    # Legacy versions keep the original response behaviour (None).
    try:
        claim_association = read_formal_claim_association(
            content_version_id=version_id,
            version_store=content_version_store,
            claim_store=claim_store,
            evidence_pack_store=evidence_pack_store,
            task_id=body.task_id,
            expected_content_sha256=index.content_sha256,
        )
    except FormalClaimAssociationError as exc:
        raise HTTPException(
            status_code=404 if exc.code == "VERSION_NOT_FOUND" else 409,
            detail=f"{exc.code}: {exc.reason}",
        ) from exc

    # ok=True means the inspection completed, NOT audit PASS.
    return {
        "ok": True,
        "data": {
            "coverage_review_status": "NOT_EVALUATED",
            "review_required": True,
            "index": asdict(index),
            "claim_association": (
                asdict(claim_association)
                if claim_association is not None
                else None
            ),
        },
    }


@app.post("/api/posts/topics")
def generate_topics(body: TopicsRequest):
    try:
        from tools.story_post_gen import plan_china_story_topics
        raw = plan_china_story_topics.invoke(body.model_dump())
        data = json.loads(raw)
        return {"ok": True, "data": data}
    except ModuleNotFoundError as e:
        raise dependency_unavailable(e) from e
    except HTTPException:
        raise
    except Exception as e:
        fail_internal(e, logger=logger, context="POST /api/posts/topics")


@app.post("/api/replies/generate")
def generate_reply(body: ReplyGenerateRequest):
    comment = (body.comment or "").strip()
    if not comment:
        raise HTTPException(status_code=400, detail="comment 不能为空")
    try:
        from tools.intl_comm_reply import intl_comm_reply
        raw = intl_comm_reply.invoke(body.model_dump())
        data = json.loads(raw)
        blocked = bool(data.get("error")) or not (data.get("reply") or "").strip()
        return {"ok": not blocked, "data": data}
    except ModuleNotFoundError as e:
        raise dependency_unavailable(e) from e
    except HTTPException:
        raise
    except Exception as e:
        fail_internal(e, logger=logger, context="POST /api/replies/generate")


@app.post("/api/evidence")
def query_evidence(body: EvidenceRequest):
    try:
        from tools.kb_local import retrieve_evidence
        raw = retrieve_evidence.invoke(
            {
                "categories": body.categories,
                "limit_per_category": body.limit_per_category,
                "query": body.query,
            }
        )
        data = json.loads(raw)
        return {"ok": True, "data": data}
    except ModuleNotFoundError as e:
        raise dependency_unavailable(e) from e
    except HTTPException:
        raise
    except Exception as e:
        fail_internal(e, logger=logger, context="POST /api/evidence")


@app.post("/api/posts/polish")
def polish_post(body: PolishRequest):
    post = (body.post or "").strip()
    if not post:
        raise HTTPException(status_code=400, detail="post 不能为空")
    instruction = (body.instruction or "").strip() or "Make it clearer and more engaging."
    prompt = (
        f"You are polishing a social-media draft about China stories for international audiences.\n"
        f"Language: {body.language}\n"
        f"Max words: about {body.max_words}\n"
        f"Edit instruction: {instruction}\n"
        f"Rules: do NOT invent new facts, stats, or URLs; keep the same factual claims.\n"
        f"Return ONLY the rewritten post text, no JSON.\n\n"
        f"Original post:\n{post}"
    )
    try:
        from langchain_core.messages import HumanMessage
        from model.factory import get_text_generation_model
        model = get_text_generation_model()
        result = model.invoke([HumanMessage(content=prompt)])
        text = getattr(result, "content", "") or str(result)
        if isinstance(text, list):
            text = "".join((x.get("text", "") if isinstance(x, dict) else str(x)) for x in text)
        return {"ok": True, "data": {"post": str(text).strip(), "instruction": instruction}}
    except ModuleNotFoundError as e:
        raise dependency_unavailable(e) from e
    except HTTPException:
        raise
    except Exception as e:
        fail_internal(e, logger=logger, context="POST /api/posts/polish")



@app.post("/api/posts/approve")
def approve_post(body: ApprovalRequest):
    """Gate C: verify a persisted, exact-binding human ACCEPT and record approval metadata.

    Authorization no longer comes from ``approved=True``. Gate C verifies the
    latest persisted ``HumanReviewDecision`` for the exact
    ``(task, content_version, evaluation)`` binding from the application-level
    shared ``HumanReviewStore``. ``content_sha256`` is computed from the
    canonical ``ContentVersion.content`` — never from the request body.

    Fail-closed: missing binding fields, unknown versions, no persisted review,
    a superseded review, a non-ACCEPT latest decision, or a task conflict all
    return an error and never APPROVED. This endpoint does not publish content.
    """
    if not body.approved:
        raise HTTPException(status_code=400, detail="Gate C 需要显式人工批准")

    # Legacy `approved=True` alone is not authorization: binding is required.
    if not (body.content_version_id or "").strip():
        raise HTTPException(
            status_code=400,
            detail="Gate C 需要 content_version_id 绑定（legacy approved=True 不再构成批准）",
        )
    if not (body.evaluation_id or "").strip():
        raise HTTPException(
            status_code=400,
            detail="Gate C 需要 evaluation_id 绑定（legacy approved=True 不再构成批准）",
        )

    try:
        _candidate_version = content_version_store.get_version(body.content_version_id.strip())
        if _candidate_version.content_role == "master":
            raise HTTPException(
                status_code=409,
                detail={"gate": "C", "code": "MASTER_NOT_APPROVABLE",
                        "reason": "中文母稿不能作为最终目标稿批准"},
            )
    except VersioningError:
        pass  # Gate C fail-closed below handles unknown versions

    result = verify_gate_c(
        body.content_version_id.strip(),
        body.evaluation_id.strip(),
        version_store=content_version_store,
        review_store=human_review_store,
        task_id=(body.task_id or "").strip(),
        review_id=(body.review_id or "").strip(),
    )

    if not result.passed:
        # Fail closed: no persisted exact-binding ACCEPT -> no APPROVED.
        raise HTTPException(
            status_code=403,
            detail={
                "gate": "C",
                "gate_label": "Final Approval",
                "status": result.status,
                "approved": False,
                "published": False,
                "reason": result.reason,
            },
        )

    return {
        "ok": True,
        "data": {
            "approved": True,
            "gate": "C",
            "gate_label": "Final Approval",
            # The authoritative reviewer comes from the persisted record, not
            # from the client request.
            "approver": result.reviewer or "human",
            "approved_at": (
                result.reviewed_at.isoformat()
                if result.reviewed_at is not None else None
            ),
            "content_sha256": result.content_sha256,
            "note": (body.note or "").strip(),
            "status": "APPROVED",
            "published": False,
            # P0.8-B additive audit fields.
            "review_id": result.review_id,
            "task_id": result.task_id,
            "content_version_id": result.content_version_id,
            "evaluation_id": result.evaluation_id,
        },
    }


@app.get("/")
def index():
    """Primary entry: the six-stage workbench (Define -> ... -> Approve).

    The legacy single-page tools (post / topics / replies) stay reachable at
    /tools; nothing about their behaviour changes.
    """
    workbench_path = FRONTEND_DIR / "workbench.html"
    if workbench_path.exists():
        return FileResponse(workbench_path)
    index_path = FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return {"message": "frontend not found; build frontend/index.html"}


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Explicit no-content favicon.

    Both pages declare ``<link rel="icon" href="data:,">``, but browsers may
    still probe the root path; answering 204 keeps logs free of spurious 404s
    without shipping a binary asset.
    """
    return Response(status_code=204)


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

"""Neo4j (AuraDB) 只读客户端工厂 — KG-1B 接线。

职责单一：
- 从环境变量读取 ``NEO4J_URI`` / ``NEO4J_USER`` / ``NEO4J_PASSWORD`` / ``NEO4J_DATABASE``
  （.env 由 utils.env_loader 统一加载）；
- 构建并缓存**只读用途**的 Neo4j Driver（真实连接仅在显式调用时建立）；
- 提供连接状态自检（不产生任何写操作）。

硬性约束（与 KG-1A 任务书一致）：
- **导入本模块绝不发起网络连接**；
- 缺凭据时 fail-closed：抛 :class:`Neo4jConfigError`，绝不编造连接或降级伪造数据；
- 所有业务查询一律走 ``api.kg_suzhou_reader`` 的参数化只读 Cypher，
  本模块不提供任何写路径（无 session.run 裸查询入口）；
- Driver 进程级缓存，测试可用 ``reset_driver_cache()`` 清空。
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger("chinastory.neo4j")

NEO4J_URI_ENV = "NEO4J_URI"
NEO4J_USER_ENV = "NEO4J_USER"
NEO4J_PASSWORD_ENV = "NEO4J_PASSWORD"
NEO4J_DATABASE_ENV = "NEO4J_DATABASE"

DEFAULT_USER = "neo4j"
DEFAULT_DATABASE = "neo4j"

_DRIVER_CACHE_LOCK = threading.Lock()
_DRIVER_CACHE: Optional[Any] = None


class Neo4jConfigError(RuntimeError):
    """Neo4j 连接配置缺失或非法（fail-closed，不静默降级）。"""


class Neo4jConnectionError(RuntimeError):
    """Neo4j 连接建立失败（网络/凭据错误，不做重试风暴）。"""


@dataclass(frozen=True)
class Neo4jSettings:
    uri: str
    user: str
    password: str
    database: str

    @property
    def uri_host(self) -> str:
        try:
            from urllib.parse import urlsplit

            return urlsplit(self.uri).hostname or ""
        except Exception:  # noqa: BLE001
            return ""

    def public_masked(self) -> Dict[str, str]:
        """可安全对外展示的配置摘要（绝不含密码）。"""
        return {
            "uri_host": self.uri_host,
            "user": self.user,
            "database": self.database,
        }


def read_settings() -> Neo4jSettings:
    """从环境读取 Neo4j 配置；缺任一项即抛 :class:`Neo4jConfigError`。"""
    uri = (os.environ.get(NEO4J_URI_ENV) or "").strip()
    user = (os.environ.get(NEO4J_USER_ENV) or DEFAULT_USER).strip() or DEFAULT_USER
    password = (os.environ.get(NEO4J_PASSWORD_ENV) or "").strip()
    database = (os.environ.get(NEO4J_DATABASE_ENV) or DEFAULT_DATABASE).strip() or DEFAULT_DATABASE
    if not uri or not password:
        raise Neo4jConfigError(
            f"缺少 Neo4j 连接配置：需要 {NEO4J_URI_ENV} 与 {NEO4J_PASSWORD_ENV}"
            "（可在 .env 中配置；AuraDB 形如 neo4j+s://xxxx.databases.neo4j.io）"
        )
    if not uri.startswith(("neo4j+s://", "neo4j://", "bolt+s://", "bolt://")):
        raise Neo4jConfigError(f"{NEO4J_URI_ENV} 协议不受支持：{uri.split('://')[0] if '://' in uri else uri!r}")
    return Neo4jSettings(uri=uri, user=user, password=password, database=database)


def is_configured() -> bool:
    try:
        read_settings()
        return True
    except Neo4jConfigError:
        return False


def build_driver(settings: Optional[Neo4jSettings] = None) -> Any:
    """构建真实 Neo4j Driver（显式调用才会连接）。"""
    try:
        from neo4j import GraphDatabase  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise Neo4jConnectionError("neo4j 驱动未安装（pip install neo4j）") from exc

    cfg = settings or read_settings()
    try:
        driver = GraphDatabase.driver(cfg.uri, auth=(cfg.user, cfg.password))
        driver.verify_connectivity()
        return driver
    except Neo4jConfigError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise Neo4jConnectionError(f"Neo4j 连接失败：{exc.__class__.__name__}: {exc}") from exc


def get_driver() -> Any:
    """获取缓存的进程级 Driver；首次调用时建立连接。"""
    global _DRIVER_CACHE
    with _DRIVER_CACHE_LOCK:
        if _DRIVER_CACHE is None:
            _DRIVER_CACHE = build_driver()
        return _DRIVER_CACHE


def reset_driver_cache() -> None:
    """清空 Driver 缓存并关闭旧连接（测试与配置热更新用）。"""
    global _DRIVER_CACHE
    with _DRIVER_CACHE_LOCK:
        if _DRIVER_CACHE is not None:
            try:
                _DRIVER_CACHE.close()
            except Exception:  # noqa: BLE001
                logger.warning("closing stale Neo4j driver failed", exc_info=True)
        _DRIVER_CACHE = None


def kg_status(*, probe: bool = False) -> Dict[str, Any]:
    """连接状态摘要（无副作用；probe=True 时做一次真实连接验证）。"""
    try:
        cfg = read_settings()
    except Neo4jConfigError as exc:
        return {"configured": False, "connected": False, "reason": str(exc)}
    result: Dict[str, Any] = {
        "configured": True,
        "connected": False,
        **cfg.public_masked(),
    }
    if not probe:
        return result
    try:
        get_driver()
        result["connected"] = True
    except (Neo4jConnectionError, Neo4jConfigError) as exc:
        result["reason"] = str(exc)
    return result

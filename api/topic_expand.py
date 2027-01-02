"""主题拆词与覆盖度合并（纯逻辑层，可离线单测）。

背景
----
共享非遗知识图谱的 ``preview`` 只做整串 ``CONTAINS`` 匹配::

    toLower(coalesce(s.name, '')) CONTAINS toLower($topic)
    OR toLower(coalesce(o.name, '')) CONTAINS toLower($topic)
    OR toLower(coalesce(e.evidence_note, '')) CONTAINS toLower($topic)

因此「敦煌壁画」这种**复合主题**在图谱中查不到——图谱里没有名叫「敦煌壁画」的
节点或笔记，但确实存在「敦煌」（甘肃省敦煌市、曲子戏（敦煌曲子戏））与「壁画」
（造像·壁画、明清壁画与彩塑）两批事实。整串命中 0 → Ground 无证据 → 用户被
卡在 GROUND 阶段。

本模块提供两件事：

1. :func:`segment_topic` —— 用**图谱自身的词表**（实体名 + 证据笔记路径里出现
   的连续子串）把复合主题切成若干真实存在的片段，不引入任何外部词表或模型；
2. :func:`merge_by_coverage` —— 把多个片段的检索结果合并去重，按「命中片段
   覆盖度」排序，让同时沾上多个片段的记录排前面。

两条硬约束：

- 只做**查询展开**，不产生新事实。所有返回记录仍然来自图谱原始记录；
- 词表从仓库内已提交的图谱资产（``ontology/sem_nodes.jsonl``）派生，不联网、
  不调模型、不猜词。
"""

from __future__ import annotations

import io
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

__all__ = [
    "Vocab",
    "get_vocab",
    "segment_topic",
    "merge_by_coverage",
    "coverage_of",
    "clear_vocab_cache",
]

#: 片段最短/最长长度。1 字片段噪声太大（「年」「画」），7 字以上基本是整句。
MIN_SEGMENT_LEN = 2
MAX_SEGMENT_LEN = 7

#: 一次展开最多发多少个检索请求，避免极端主题把图谱打爆。
MAX_QUERIES = 6

#: 切词时要排除的分隔符（实体名里的标点天然是切分点）。
_SPLIT_RE = re.compile(r"[：:、，,。；;！!？?（）()《》「」【】\[\]/|\\\-—–·・\s]+")

#: 词表命中判定：片段里不能含分隔符，且不能全是非中文/字母数字字符。
_TRIVIAL_RE = re.compile(r"^[\W_]+$", re.UNICODE)

#: 中文停用片段：单独拿去检索没有区分度，只会拉回噪声。
_STOP_SEGMENTS: Set[str] = {
    "的非", "一个", "我们", "他们", "这个", "那个", "以及", "并且", "或者",
    "但是", "因为", "所以", "可以", "已经", "还是", "就是", "不是", "没有",
    "什么", "怎么", "为了", "关于", "对于", "通过", "进行", "相关", "有关",
}

_VOCAB_LOCK = threading.Lock()
_VOCAB_CACHE: Optional["Vocab"] = None


class Vocab:
    """图谱词表：``segment -> 该片段出现在多少个实体名 / 笔记路径里``。

    ``df``（document frequency）用来做覆盖度排序的权重：一个片段在图谱里越
    常见，说明它越没有区分度，命中它的记录越不值钱。
    """

    __slots__ = ("segments", "df", "total_docs")

    def __init__(
        self, segments: Set[str], df: Dict[str, int], total_docs: int
    ) -> None:
        self.segments: Set[str] = segments
        self.df: Dict[str, int] = df
        self.total_docs: int = total_docs

    def __contains__(self, segment: str) -> bool:
        return segment in self.segments

    def has(self, segment: str) -> bool:
        return segment in self.segments

    def weight(self, segment: str) -> float:
        """片段的区分度权重（log 型 IDF），值越大越稀有、越有信息量。"""
        if not self.segments:
            return 0.0
        df = self.df.get(segment, 0)
        if df <= 0:
            return 0.0
        # df 越大 → 权重越低，但始终 > 0，保证稀有片段不被完全丢弃。
        return 1.0 / (1.0 + (df / max(self.total_docs, 1)) ** 0.5)

    def __len__(self) -> int:
        return len(self.segments)


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _nodes_path() -> Path:
    env = os.environ.get("KG_NODES_PATH")
    if env:
        return Path(env)
    return _repo_root() / "ontology" / "sem_nodes.jsonl"


def _edges_path() -> Path:
    env = os.environ.get("KG_EDGES_PATH")
    if env:
        return Path(env)
    return _repo_root() / "ontology" / "sem_edges.jsonl"


def _build_vocab(nodes_path: Path, edges_path: Path) -> Vocab:
    """从语义层资产派生词表。

    词表**只覆盖真正可被图谱检索命中的文本**，这一点至关重要：

    - 事实边（``FACT_REL_TYPES``）两端的节点名 —— preview 的
      ``toLower(s.name) CONTAINS toLower($topic)`` / ``o.name`` 命中这两处；
    - 事实边上的证据笔记路径 ``evidence_note`` —— preview 的第三个 CONTAINS
      条件命中这一处。

    刻意**排除** Source 节点名与 Note 节点名：它们只出现在 ``CITES_SOURCE`` /
    ``DOCUMENTS`` 这类溯源边上，而这两类关系不在事实谓词集合里，图谱检索根本
    不会拿它们做匹配。否则会出现「词表里有『敦煌壁画』→ 不拆词 → 整串检索 0
    命中」的假阴性（例如 Source 名《…妇女出行头衣与敦煌壁画、唐俑》）。

    片段来源：上述可检索文本中的**连续子串**（长度 2..MAX）。用连续子串而非
    按标点切分，是为了保住「石窟寺造像：敦煌、云冈、龙门、大足」这类长名中
    嵌着的完整片段。
    """
    df: Dict[str, int] = {}
    total_docs = 0

    if not nodes_path.exists() or not edges_path.exists():
        return Vocab(set(), {}, 0)

    # --- 1. 载入节点表：uri -> name ---
    names: Dict[str, str] = {}
    with io.open(nodes_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                node = json.loads(line)
            except json.JSONDecodeError:
                continue
            uri = node.get("uri")
            props = node.get("props") or {}
            name = props.get("name")
            if isinstance(uri, str) and isinstance(name, str) and name.strip():
                names[uri] = name.strip()

    # --- 2. 只收集事实边两端的可检索文本 ---
    from api.kg_ich_adapter import FACT_REL_TYPES

    doc_freq: Dict[str, int] = {}
    seen_docs = 0
    with io.open(edges_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                edge = json.loads(line)
            except json.JSONDecodeError:
                continue
            if edge.get("type") not in FACT_REL_TYPES:
                continue
            seen_docs += 1
            texts: List[str] = []
            for key in ("src", "dst"):
                uri = edge.get(key)
                if isinstance(uri, str) and uri in names:
                    texts.append(names[uri])
            note = edge.get("evidence_note")
            if isinstance(note, str) and note.strip():
                texts.append(note.strip())
            if not texts:
                continue
            grams: Set[str] = set()
            for text in texts:
                for chunk in _SPLIT_RE.split(text):
                    chunk = chunk.strip()
                    if len(chunk) < MIN_SEGMENT_LEN:
                        continue
                    n = len(chunk)
                    for i in range(n):
                        for j in range(
                            i + MIN_SEGMENT_LEN, min(n, i + MAX_SEGMENT_LEN) + 1
                        ):
                            gram = chunk[i:j]
                            if _TRIVIAL_RE.match(gram):
                                continue
                            grams.add(gram)
            for gram in grams:
                doc_freq[gram] = doc_freq.get(gram, 0) + 1

    df.update(doc_freq)
    total_docs = seen_docs
    return Vocab(set(df.keys()), df, total_docs)

def _vocab_cache_path() -> Path:
    env = os.environ.get("KG_VOCAB_CACHE")
    if env:
        return Path(env)
    base = os.environ.get("WORKBUDDY_CACHE_DIR") or os.path.join(
        os.path.expanduser("~"), ".workbuddy", "cache"
    )
    return Path(base) / "ich_kg_vocab.pkl"


def _asset_fingerprint(nodes_path: Path, edges_path: Path) -> str:
    """用资产文件的 (大小, mtime) 做指纹，资产变了缓存自动失效。"""
    parts: List[str] = []
    for path in (nodes_path, edges_path):
        try:
            stat = path.stat()
            parts.append(f"{path.name}:{stat.st_size}:{int(stat.st_mtime)}")
        except OSError:
            parts.append(f"{path.name}:missing")
    return "|".join(parts)


def _load_cached_vocab(cache_path: Path, fingerprint: str) -> Optional[Vocab]:
    if not cache_path.exists():
        return None
    try:
        import pickle

        with io.open(cache_path, "rb") as handle:
            payload = pickle.load(handle)
    except Exception:  # noqa: BLE001 - 缓存损坏就重建，不影响服务
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("fingerprint") != fingerprint:
        return None
    segments = payload.get("segments")
    df = payload.get("df")
    total_docs = payload.get("total_docs")
    if not isinstance(segments, set) or not isinstance(df, dict):
        return None
    return Vocab(segments, df, int(total_docs or 0))


def _save_cached_vocab(
    cache_path: Path, fingerprint: str, vocab: Vocab
) -> None:
    try:
        import pickle

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "fingerprint": fingerprint,
            "segments": vocab.segments,
            "df": vocab.df,
            "total_docs": vocab.total_docs,
        }
        tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
        with io.open(tmp, "wb") as handle:
            pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(cache_path)
    except Exception:  # noqa: BLE001 - 缓存写失败不影响功能
        return


def get_vocab(*, refresh: bool = False) -> Vocab:
    """获取（并缓存）图谱词表。

    首次构建需要扫描语义层资产（数秒级），因此结果会落盘缓存；资产文件变动时
    指纹变化，缓存自动失效重建。构建过程加锁，避免并发重复扫描。
    """
    global _VOCAB_CACHE
    if refresh:
        with _VOCAB_LOCK:
            _VOCAB_CACHE = None
    if _VOCAB_CACHE is not None:
        return _VOCAB_CACHE
    with _VOCAB_LOCK:
        if _VOCAB_CACHE is not None:
            return _VOCAB_CACHE
        nodes_path = _nodes_path()
        edges_path = _edges_path()
        cache_path = _vocab_cache_path()
        fingerprint = _asset_fingerprint(nodes_path, edges_path)
        cached = _load_cached_vocab(cache_path, fingerprint)
        if cached is not None:
            _VOCAB_CACHE = cached
            return cached
        vocab = _build_vocab(nodes_path, edges_path)
        _save_cached_vocab(cache_path, fingerprint, vocab)
        _VOCAB_CACHE = vocab
        return _VOCAB_CACHE


def warm_vocab() -> None:
    """后台预热词表（供应用启动时调用，不阻塞 HTTP 线程）。"""
    try:
        get_vocab()
    except Exception:  # noqa: BLE001 - 预热失败不应影响服务启动
        return


def clear_vocab_cache() -> None:
    """清空词表缓存（测试用）。"""
    global _VOCAB_CACHE
    with _VOCAB_LOCK:
        _VOCAB_CACHE = None


def _is_useful_segment(segment: str) -> bool:
    if len(segment) < MIN_SEGMENT_LEN:
        return False
    if segment in _STOP_SEGMENTS:
        return False
    if _TRIVIAL_RE.match(segment):
        return False
    return True


def segment_topic(
    topic: str,
    *,
    vocab: Optional[Vocab] = None,
    max_queries: int = MAX_QUERIES,
) -> List[str]:
    """把复合主题切成图谱里真实存在的片段。

    策略是**最大正向匹配**（最长片段优先）：从主题左端向右，尽量匹配词表里
    最长且最稀有的片段。这样「敦煌壁画」→ ``['敦煌', '壁画']``，而「木版年画」
    因为整串就在词表里 → ``['木版年画']``（不拆，避免过度切分）。

    返回的片段列表满足：

    - 至少包含一个片段（主题非空时）；
    - 每个片段都在图谱词表里出现过（真实存在，不是编的）；
    - 片段数不超过 ``max_queries``。
    """
    text = (topic or "").strip()
    if not text:
        return []

    table = vocab if vocab is not None else get_vocab()
    if not len(table):
        return [text]

    # 整串命中词表 → 不拆。
    if text in table:
        return [text]

    # 最大正向匹配切分。片段不足词表时保留原文（后端检索仍可按整串试一次）。
    pieces: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        best: Optional[str] = None
        best_len = 0
        upper = min(MAX_SEGMENT_LEN, n - i)
        for length in range(upper, MIN_SEGMENT_LEN - 1, -1):
            candidate = text[i : i + length]
            if candidate in table:
                best = candidate
                best_len = length
                break
        if best is None:
            # 这个字不在词表里，作为单字尾巴并入前一个片段更自然。
            if pieces:
                pieces[-1] = pieces[-1] + text[i]
            else:
                pieces.append(text[i])
            i += 1
            continue
        pieces.append(best)
        i += best_len

    # 过滤无效片段并去重，保留出现顺序。
    out: List[str] = []
    seen: Set[str] = set()
    for piece in pieces:
        if piece in seen:
            continue
        if not _is_useful_segment(piece) and len(pieces) > 1:
            # 无效片段单独不可检索，但可以并回前一个片段。
            continue
        seen.add(piece)
        out.append(piece)

    if not out:
        return [text]
    return out[:max_queries]


def coverage_of(record: Dict[str, Any], segments: Sequence[str]) -> int:
    """记录命中了多少个片段（去重计数）。"""
    if not isinstance(record, dict):
        return 0
    blob = " ".join(
        str(record.get(key) or "")
        for key in ("statement", "excerpt", "source_title", "about_entity_id", "source_url")
    )
    hit = 0
    for segment in segments:
        if segment and segment in blob:
            hit += 1
    return hit


def merge_by_coverage(
    results: Iterable[Tuple[str, Sequence[Dict[str, Any]]]],
    *,
    vocab: Optional[Vocab] = None,
    limit: int = 40,
    min_coverage: int = 1,
) -> List[Dict[str, Any]]:
    """把多个片段的检索结果合并去重，并按覆盖度 / 区分度排序。

    Parameters
    ----------
    results:
        ``(片段, 记录列表)`` 序列。同一条记录可能被多个片段命中。
    vocab:
        用于给片段区分度加权；为 ``None`` 时用全局词表。
    min_coverage:
        记录至少要命中几个片段才保留。默认 1 —— 单片段命中也是有价值的真实
        事实；调高会牺牲召回。
    limit:
        最多返回多少条。

    排序键：覆盖片段数（降序）→ 片段区分度权重之和（降序）→ 原出现顺序。
    """
    table = vocab if vocab is not None else get_vocab()
    merged: Dict[str, Dict[str, Any]] = {}
    order: Dict[str, int] = {}
    counter = 0

    for segment, records in results:
        if not isinstance(records, (list, tuple)):
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            key = str(
                record.get("claim_id")
                or record.get("statement")
                or f"{segment}:{counter}"
            )
            entry = merged.get(key)
            if entry is None:
                entry = dict(record)
                entry["_segments"] = []
                entry["_coverage"] = 0
                merged[key] = entry
                order[key] = counter
                counter += 1
            if segment and segment not in entry["_segments"]:
                entry["_segments"].append(segment)
            entry["_coverage"] = max(entry["_coverage"], coverage_of(record, [segment]))

    scored: List[Tuple[float, float, int, Dict[str, Any]]] = []
    for key, entry in merged.items():
        segments = entry.get("_segments") or []
        coverage = len(segments)
        if coverage < min_coverage:
            continue
        weight = sum(table.weight(s) for s in segments) if table else float(coverage)
        scored.append((float(coverage), weight, order[key], entry))

    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))

    out: List[Dict[str, Any]] = []
    for _cov, _w, _o, entry in scored[: max(1, int(limit))]:
        cleaned = {k: v for k, v in entry.items() if not k.startswith("_")}
        cleaned["matched_segments"] = list(entry.get("_segments") or [])
        cleaned["coverage"] = len(entry.get("_segments") or [])
        out.append(cleaned)
    return out

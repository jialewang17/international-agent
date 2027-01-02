"""Common JSON extraction for OpenAI-compatible reasoning models.

Some providers (e.g. MiniMax) emit a ``<think>...</think>`` reasoning block
inside ``message.content`` even when ``reasoning_content`` is empty. Strip that
block and optional Markdown fences before strict JSON parsing. Never fabricates
or repairs payloads: the caller still validates every required field.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict

__all__ = ["extract_json_object"]

_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"^\s*<think\b[^>]*>.*", re.DOTALL | re.IGNORECASE)


def strip_reasoning(raw: str) -> str:
    text = (raw or "").strip()
    text = _THINK_BLOCK.sub("", text).strip()
    if "<think" in text.lower() and not re.search(r"</think\s*>", text, re.IGNORECASE):
        text = _THINK_OPEN.sub("", text).strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    return text


def extract_json_object(raw: str) -> Dict[str, Any]:
    """Parse a strict JSON object, tolerating reasoning blocks and fences."""
    text = strip_reasoning(raw)
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        inner = text[start:end + 1]
        if inner != text:
            candidates.append(inner)
    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            continue
        if isinstance(payload, dict):
            return payload
        raise ValueError("模型输出不是 JSON 对象")
    raise ValueError(f"模型输出不是合法 JSON：{last_error}")

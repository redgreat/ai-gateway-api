"""Token 估算：上游不返回 usage 时的兜底口径（设计 §5.8 / req7 断流待核对）。

口径说明：
- 编码固定 cl100k_base（GPT-4/3.5 系），对国产模型是近似值——估算只用于
  「上游缺失 usage」场景，账仍以上游返回为准（UPSTREAM 优先）。
- prompt 估算按 OpenAI cookbook 口径：每条消息正文 token 数 + 4 tokens 结构开销，
  末尾 +3 作为回复引导。多模态 / tool 消息按文本部分 best-effort。
"""

from __future__ import annotations

import threading
from typing import Any

import tiktoken

_lock = threading.Lock()
_encoding = None
_encoding_failed = False

# 粗略兜底：BPE 文件拉取失败（内网离线）时按字符数 /4 估算，宁可粗不可崩
_FALLBACK_DIVISOR = 4


def _enc():
    global _encoding, _encoding_failed
    if _encoding is None and not _encoding_failed:
        with _lock:
            if _encoding is None and not _encoding_failed:
                try:
                    _encoding = tiktoken.get_encoding("cl100k_base")
                except Exception:  # noqa: BLE001 - 估算兜底不得影响热路径
                    _encoding_failed = True
    return _encoding


def count_text(text: str) -> int:
    if not text:
        return 0
    enc = _enc()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:  # noqa: BLE001, S110 - 含畸形字符时降级为字符估算
            pass
    return max(1, len(text) // _FALLBACK_DIVISOR)


def _message_text(content: Any) -> str:
    """消息正文提取：字符串直接用；数组形态（多模态分段）拼接 text 段。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for seg in content:
            if isinstance(seg, dict) and isinstance(seg.get("text"), str):
                parts.append(seg["text"])
        return "".join(parts)
    return ""


def estimate_prompt_tokens(payload: dict[str, Any]) -> int:
    """按请求体估算输入 token。chat 走 messages；embeddings 走 input。"""
    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        total = 0
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            total += count_text(_message_text(msg.get("content"))) + 4
            # tool_calls / function_call 的参数也计费（best-effort 文本化）
            for call in msg.get("tool_calls") or []:
                if isinstance(call, dict):
                    fn = call.get("function") or {}
                    total += count_text(str(fn.get("arguments") or ""))
        return total + 3
    inp = payload.get("input")
    if isinstance(inp, str):
        return count_text(inp)
    if isinstance(inp, list):
        return sum(count_text(str(item)) for item in inp)
    return 0


def estimate_completion_tokens(text: str) -> int:
    return count_text(text)


def extract_completion_text(body: dict[str, Any] | None) -> str:
    """非流式响应正文提取（chat）；embeddings 无正文返回空串。"""
    if not isinstance(body, dict):
        return ""
    parts = []
    for choice in body.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message") or {}
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            parts.append(message["content"])
    return "".join(parts)


def estimate_usage(payload: dict[str, Any], completion_text: str) -> dict[str, int]:
    """汇总估算 usage（与上游 usage 同构）。"""
    prompt = estimate_prompt_tokens(payload)
    completion = estimate_completion_tokens(completion_text)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "cached_tokens": 0,
    }

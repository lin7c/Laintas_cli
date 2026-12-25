"""Fast, model-aware token estimation with tiktoken fallback.

Provides `_count(text, model=None)` for accurate token counts.
When tiktoken is unavailable, falls back to a calibrated chars/4 heuristic
that accounts for CJK density better than naive len(text)//4.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from functools import lru_cache
from typing import Optional

# ---------------------------------------------------------------------------
# Tiktoken encoder cache
# ---------------------------------------------------------------------------

_TIKTOKEN_AVAILABLE: Optional[bool] = None


def _tiktoken_ok() -> bool:
    global _TIKTOKEN_AVAILABLE
    if _TIKTOKEN_AVAILABLE is None:
        try:
            import tiktoken  # noqa: F401
            _TIKTOKEN_AVAILABLE = True
        except Exception:
            _TIKTOKEN_AVAILABLE = False
    return _TIKTOKEN_AVAILABLE


# Model-name substring → tiktoken encoding name.
# Order matters: more specific first.
_ENCODING_MAP = [
    ("gpt-4o", "o200k_base"),
    ("gpt-4", "cl100k_base"),
    ("gpt-3.5", "cl100k_base"),
    ("text-embedding-3", "cl100k_base"),
    ("text-embedding-ada", "cl100k_base"),
    ("claude", "cl100k_base"),      # Anthropic uses ~cl100k-like tokenisation
    ("gemini", "cl100k_base"),      # Approximation; no public tokenizer
]


def _guess_encoding(model: Optional[str]) -> str:
    """Return best-effort tiktoken encoding name for a model string."""
    m = (model or "").lower()
    for needle, enc in _ENCODING_MAP:
        if needle in m:
            return enc
    return "cl100k_base"  # safe default for modern models


@lru_cache(maxsize=8)
def _get_encoder(encoding_name: str):
    import tiktoken
    return tiktoken.get_encoding(encoding_name)


def _encoder_for_model(model: Optional[str]):
    if not _tiktoken_ok():
        return None
    try:
        return _get_encoder(_guess_encoding(model))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Calibrated fallback (no tiktoken): per-character weights, computed with
# C-speed bulk operations instead of a per-character Python loop. Every
# weight is a multiple of 0.25, so the grouped sums below are exact in
# binary floating point and identical to the old loop's total.
# ---------------------------------------------------------------------------

#: ~1 token per char: CJK ideographs, Hangul, Hiragana/Katakana.
_WEIGHT1_RE = re.compile(
    "[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
     "\uac00-\ud7af\u3040-\u309f\u30a0-\u30ff]")
#: ~0.5 token per char: the rest of U+0080..U+07FF (Latin-1 supplement,
#: Greek, Cyrillic, Hebrew, Arabic, ...). No overlap with the ranges above.
_WEIGHT05_RE = re.compile("[\u0080-\u07ff]")


def _fallback_weight(text: str) -> float:
    """Total heuristic weight of *text* (before int()/max(1, ...) shaping)."""
    n_ascii = len(text.encode("ascii", "ignore"))
    n_w1 = len(_WEIGHT1_RE.findall(text))
    n_w05 = len(_WEIGHT05_RE.findall(text))
    n_other = len(text) - n_ascii - n_w1 - n_w05
    return 0.25 * n_ascii + 1.0 * n_w1 + 0.5 * n_w05 + 0.75 * n_other


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def count_tokens(text: str, model: Optional[str] = None) -> int:
    """Return token count for *text*.

    If tiktoken is installed and the model is recognised, use the real
    tokenizer.  Otherwise fall back to a calibrated heuristic that weights
    CJK characters more heavily (~1 token per char) and ASCII ~0.25.
    """
    if not isinstance(text, str):
        text = str(text) if text is not None else ""
    if not text:
        return 0
    enc = _encoder_for_model(model)
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    # --- calibrated fallback (see _fallback_weight) ---
    return max(1, int(_fallback_weight(text)))


#: Bounded LRU of per-message fallback weights, keyed by the message's own
#: JSON serialisation. Thread-token accounting recounts overlapping slices
#: of the same history on every compaction checkpoint; the unchanged
#: messages dominate and are pure repeats.
_MSG_WEIGHT_CACHE: "OrderedDict[str, float]" = OrderedDict()
_MSG_WEIGHT_CACHE_CAP = 1024


def _message_weight(blob: str) -> float:
    weight = _MSG_WEIGHT_CACHE.get(blob)
    if weight is None:
        weight = _fallback_weight(blob)
        _MSG_WEIGHT_CACHE[blob] = weight
        while len(_MSG_WEIGHT_CACHE) > _MSG_WEIGHT_CACHE_CAP:
            _MSG_WEIGHT_CACHE.popitem(last=False)
    else:
        _MSG_WEIGHT_CACHE.move_to_end(blob)
    return weight


def count_messages(messages: list, model: Optional[str] = None) -> int:
    """Count tokens in a list of OpenAI-style message dicts.

    Serialises to JSON (the wire format the model actually sees) and
    counts that text.  Adds a small per-message overhead constant to
    approximate the role/name tokens that tiktoken’s chat format would
    add.
    """
    if not messages:
        return 0
    # per-message overhead (~4 tokens for role + formatting)
    overhead = len(messages) * 4
    if _encoder_for_model(model) is not None:
        # BPE counts are not additive across message boundaries, so the
        # tiktoken path keeps counting the whole serialised list exactly
        # as before.
        try:
            blob = json.dumps(messages, ensure_ascii=False)
        except (TypeError, ValueError):
            blob = str(messages)
        return count_tokens(blob, model=model) + overhead
    # Fallback weights are per-character, hence exactly additive: the
    # whole-list weight is the bracket/separator weights plus the sum of
    # the (cached) per-message weights, shaped once at the end — the same
    # number count_tokens() would produce for the joined blob.
    try:
        parts = [json.dumps(msg, ensure_ascii=False) for msg in messages]
    except (TypeError, ValueError):
        return count_tokens(str(messages), model=model) + overhead
    total = _fallback_weight("[") + _fallback_weight("]")
    if len(parts) > 1:
        total += (len(parts) - 1) * _fallback_weight(", ")
    total += sum(_message_weight(part) for part in parts)
    return max(1, int(total)) + overhead

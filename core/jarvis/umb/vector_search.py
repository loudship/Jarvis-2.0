import json
import logging
import math
import re
import struct
from typing import List, Optional, Sequence, Tuple

from core.jarvis.umb.umb_daemon import umb

try:
    import numpy as np  # type: ignore
except Exception:
    np = None  # type: ignore


logger = logging.getLogger("Vector_Search")

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _to_float_list(values: Sequence[float]) -> List[float]:
    return [float(v) for v in values]


def _parse_embedding(raw) -> Optional[List[float]]:
    if raw is None:
        return None

    if isinstance(raw, (list, tuple)):
        try:
            out = _to_float_list(raw)
            return out if out else None
        except Exception:
            return None

    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                out = _to_float_list(parsed)
                return out if out else None
        except Exception:
            return None

    if isinstance(raw, (bytes, bytearray, memoryview)):
        b = bytes(raw)
        if not b:
            return None

        # Preferred path: JSON-serialized embedding bytes from forge.
        try:
            decoded = b.decode("utf-8")
            parsed = json.loads(decoded)
            if isinstance(parsed, list):
                out = _to_float_list(parsed)
                return out if out else None
        except Exception:
            pass

        # Fallback path: float32 binary payload.
        if len(b) % 4 == 0:
            if np is not None:
                try:
                    arr = np.frombuffer(b, dtype=np.float32)
                    out = arr.astype(float).tolist()
                    return out if out else None
                except Exception:
                    pass

            try:
                count = len(b) // 4
                unpacked = struct.unpack(f"<{count}f", b)
                out = _to_float_list(unpacked)
                return out if out else None
            except Exception:
                pass

    return None


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    if not vec_a or not vec_b:
        return 0.0

    size = min(len(vec_a), len(vec_b))
    if size == 0:
        return 0.0

    a = vec_a[:size]
    b = vec_b[:size]

    if np is not None:
        try:
            aa = np.asarray(a, dtype=float)
            bb = np.asarray(b, dtype=float)
            denom = float(np.linalg.norm(aa) * np.linalg.norm(bb))
            if denom == 0.0:
                return 0.0
            return float(np.dot(aa, bb) / denom)
        except Exception:
            pass

    dot = 0.0
    mag_a = 0.0
    mag_b = 0.0
    for x, y in zip(a, b):
        dot += x * y
        mag_a += x * x
        mag_b += y * y

    denom = math.sqrt(mag_a) * math.sqrt(mag_b)
    if denom == 0.0:
        return 0.0
    return dot / denom


def _validated_identifier(name: str, fallback: str) -> str:
    candidate = (name or "").strip()
    if not candidate:
        return fallback
    if _IDENTIFIER_PATTERN.match(candidate):
        return candidate

    logger.warning("Invalid SQL identifier '%s'; using fallback '%s'", candidate, fallback)
    return fallback


def _load_embeddings_index(
    table: str = "genesis_lore",
    content_column: str = "content",
    label_column: Optional[str] = None,
) -> List[Tuple[str, str, List[float]]]:
    safe_table = _validated_identifier(table, "genesis_lore")
    safe_content = _validated_identifier(content_column, "content")

    if label_column:
        safe_label = _validated_identifier(label_column, "entity_name")
        select_label = safe_label
    else:
        select_label = "''"

    query = (
        f"SELECT {select_label} AS label_value, {safe_content} AS content_value, embedding "
        f"FROM {safe_table} WHERE embedding IS NOT NULL"
    )
    rows = umb.execute_read(query)

    index: List[Tuple[str, str, List[float]]] = []
    for label, content, embedding_raw in rows:
        parsed = _parse_embedding(embedding_raw)
        if not parsed:
            continue
        index.append((str(label or ""), str(content or ""), parsed))

    return index


def search_lore(
    query_vector: List[float],
    top_k: int = 3,
    table: str = "genesis_lore",
    content_column: str = "content",
    label_column: Optional[str] = None,
) -> List[str]:
    """
    Semantic cosine search over an embedding-backed UMB table.

    Defaults preserve existing behavior for genesis lore. For non-lore tables
    (for example episodic memory), returned rows are the raw content payloads
    unless a label column is explicitly provided.
    """
    if not query_vector or top_k <= 0:
        return []

    auto_label = label_column
    if auto_label is None and table == "genesis_lore":
        auto_label = "entity_name"

    index = _load_embeddings_index(
        table=table,
        content_column=content_column,
        label_column=auto_label,
    )
    if not index:
        return []

    scored: List[Tuple[float, str, str]] = []
    for label, content, vec in index:
        score = cosine_similarity(query_vector, vec)
        scored.append((score, label, content))

    scored.sort(key=lambda x: x[0], reverse=True)
    best = scored[:top_k]

    if auto_label:
        return [f"[{label}]: {content}" for _, label, content in best]

    return [content for _, _, content in best]

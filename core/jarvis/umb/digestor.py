from __future__ import annotations

import hashlib
import html
import logging
import re
from pathlib import Path
from typing import Any, List

try:
    import fitz  # type: ignore
except Exception:
    fitz = None  # type: ignore

try:
    import markdown as markdown_lib  # type: ignore
except Exception:
    markdown_lib = None  # type: ignore

logger = logging.getLogger("Lore_Digestor")


class Digestor:
    CHUNK_SIZE = 512
    OVERLAP = 50
    STEP = CHUNK_SIZE - OVERLAP

    def extract_text(self, path: str | Path) -> str:
        source_path = Path(path)
        suffix = source_path.suffix.lower()
        if suffix == ".pdf":
            return self._extract_pdf_text(source_path)
        if suffix == ".md":
            return self._extract_markdown_text(source_path)
        raise ValueError(f"Unsupported lore file type: {suffix}")

    def _extract_pdf_text(self, path: Path) -> str:
        if fitz is None:
            raise RuntimeError("PyMuPDF (fitz) is required for PDF lore ingestion.")

        with fitz.open(path) as document:
            return "\n".join(page.get_text() for page in document).strip()

    def _extract_markdown_text(self, path: Path) -> str:
        raw_text = path.read_text(encoding="utf-8", errors="ignore")
        return raw_text.replace("\r\n", "\n").strip()

    def split_semantic_sections(self, text: str, suffix: str) -> List[str]:
        raw = str(text or "").replace("\r\n", "\n").strip()
        if not raw:
            return []

        if str(suffix or "").lower() == ".md":
            sections = re.split(r"(?:\n\s*\n|^#.*$)", raw, flags=re.MULTILINE)
            normalized = [self._normalize_markdown_section(section) for section in sections]
            return [section for section in normalized if section]

        sections = re.split(r"\n\s*\n+", raw)
        cleaned = [re.sub(r"\s+", " ", section).strip() for section in sections]
        return [section for section in cleaned if section]

    def chunk_text(self, text: str, tokenizer: Any) -> List[dict[str, Any]]:
        source_text = str(text or "").strip()
        if not source_text:
            return []

        tokens = self._encode_tokens(tokenizer, source_text)
        if not tokens:
            return []

        chunks: List[dict[str, Any]] = []
        for chunk_index, start in enumerate(range(0, len(tokens), self.STEP)):
            chunk_tokens = tokens[start : start + self.CHUNK_SIZE]
            if not chunk_tokens:
                break

            chunk_text = self._decode_tokens(tokenizer, chunk_tokens, fallback=source_text)
            chunk_text = re.sub(r"\s+", " ", str(chunk_text or "")).strip()
            if not chunk_text:
                continue

            chunks.append(
                {
                    "chunk_index": int(chunk_index),
                    "text": chunk_text,
                    "token_count": int(len(chunk_tokens)),
                    "content_sha256": hashlib.sha256(chunk_text.encode("utf-8")).hexdigest(),
                }
            )

            if start + self.CHUNK_SIZE >= len(tokens):
                break

        return chunks

    def digest_file(self, path: str | Path, tokenizer: Any) -> List[dict[str, Any]]:
        source_path = Path(path)
        text = self.extract_text(source_path)
        sections = self.split_semantic_sections(text, source_path.suffix.lower())
        if not sections:
            sections = [text]

        digested: List[dict[str, Any]] = []
        next_index = 0
        for section_index, section in enumerate(sections):
            for chunk in self.chunk_text(section, tokenizer):
                chunk["chunk_index"] = next_index
                chunk["section_index"] = int(section_index)
                digested.append(chunk)
                next_index += 1

        return digested

    def _normalize_markdown_section(self, section: str) -> str:
        cleaned = str(section or "").replace("\r\n", "\n").strip()
        if not cleaned:
            return ""

        if markdown_lib is not None:
            try:
                rendered = markdown_lib.markdown(cleaned, output_format="html5")
                plain = re.sub(r"<[^>]+>", " ", rendered)
                plain = html.unescape(plain)
                plain = re.sub(r"\s+", " ", plain).strip()
                if plain:
                    return plain
            except Exception as exc:
                logger.debug("Markdown normalization fault: %s", exc)

        return re.sub(r"\s+", " ", cleaned).strip()

    @staticmethod
    def _encode_tokens(tokenizer: Any, text: str) -> List[int]:
        if tokenizer is None:
            return []

        if hasattr(tokenizer, "tokenize"):
            try:
                encoded = tokenizer.tokenize(text)
                return [int(token) for token in encoded]
            except TypeError:
                encoded = tokenizer.tokenize(text.encode("utf-8"))
                return [int(token) for token in encoded]

        if hasattr(tokenizer, "encode"):
            encoded = tokenizer.encode(text)
            return [int(token) for token in encoded]

        if callable(tokenizer):
            encoded = tokenizer(text)
            return [int(token) for token in encoded]

        return []

    @staticmethod
    def _decode_tokens(tokenizer: Any, tokens: List[int], fallback: str = "") -> str:
        if tokenizer is None:
            return fallback

        if hasattr(tokenizer, "detokenize"):
            try:
                decoded = tokenizer.detokenize(tokens)
            except TypeError:
                decoded = tokenizer.detokenize(list(tokens))
            if isinstance(decoded, bytes):
                return decoded.decode("utf-8", errors="ignore")
            return str(decoded)

        if hasattr(tokenizer, "decode"):
            decoded = tokenizer.decode(tokens)
            if isinstance(decoded, bytes):
                return decoded.decode("utf-8", errors="ignore")
            return str(decoded)

        return fallback


__all__ = ["Digestor"]

import json
import logging
import re
from typing import Any, Dict, List

import requests

from core.jarvis.os_bridge.affinity_manager import affinity
from core.jarvis.umb.vector_engine import vector_engine

logger = logging.getLogger("ResearcherAgent")


class ResearcherAgent:
    """Checks manuscript text against stored lore and flags contradictions or missing canon."""

    DEFAULT_MODEL = "qwen2.5:7b"
    OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

    def execute(self, text_chunk: str, context_data: Dict[str, Any]) -> Dict[str, Any]:
        text = str(text_chunk or "").strip()
        meta = dict(context_data or {})
        query = str(meta.get("query") or text[:900]).strip()
        if not text and not query:
            return {
                "ok": False,
                "summary": "No lore topic was provided.",
                "contradictions": [],
                "missing_context": [],
                "follow_up_queries": [],
                "related_hits": [],
                "raw_text": "",
            }

        related_hits = self._search_lore(query=query or text)
        lore_context = self._build_lore_context(related_hits)
        model_id = str(meta.get("model_id") or self.DEFAULT_MODEL).strip() or self.DEFAULT_MODEL
        prompt = self._build_prompt(text=text or query, query=query, lore_context=lore_context)

        affinity.HardLockProcessTree("ollama")
        affinity.enforce_process_governor("ollama")

        payload = {
            "model": model_id,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_gpu": 0,
                "temperature": 0.15,
                "num_predict": 360,
            },
        }

        try:
            response = requests.post(self.OLLAMA_URL, json=payload, timeout=80)
            response.raise_for_status()
            data = response.json()
            raw_text = str(data.get("response", "")).strip()
        except Exception as exc:
            logger.warning("ResearcherAgent generation fault: %s", exc)
            return {
                "ok": False,
                "summary": "Researcher could not evaluate lore consistency.",
                "contradictions": [str(exc)],
                "missing_context": [],
                "follow_up_queries": [],
                "related_hits": related_hits,
                "raw_text": "",
            }

        parsed = self._parse_response(raw_text)
        parsed["related_hits"] = related_hits
        parsed["raw_text"] = raw_text
        parsed["ok"] = bool(
            parsed.get("summary")
            or parsed.get("contradictions")
            or parsed.get("missing_context")
            or parsed.get("follow_up_queries")
        )
        return parsed

    def _search_lore(self, query: str) -> List[Dict[str, Any]]:
        try:
            hits = vector_engine.search_lore(query=query, k=5)
        except Exception as exc:
            logger.warning("ResearcherAgent lore search fault: %s", exc)
            return []

        normalized: List[Dict[str, Any]] = []
        for hit in hits[:5]:
            if not isinstance(hit, dict):
                continue
            normalized.append(
                {
                    "entity_name": str(hit.get("entity_name") or "Lore Node"),
                    "content": str(hit.get("content") or "").strip(),
                    "score": float(hit.get("score", 0.0) or 0.0),
                }
            )
        return normalized

    def _build_lore_context(self, hits: List[Dict[str, Any]]) -> str:
        if not hits:
            return "NO_CANON_HITS"
        lines = []
        for idx, hit in enumerate(hits, start=1):
            lines.append(
                f"{idx}. {hit['entity_name']} ({hit['score']:.3f}) :: {hit['content']}"
            )
        return "\n".join(lines)

    def _build_prompt(self, text: str, query: str, lore_context: str) -> str:
        return (
            "You are The Researcher, the lore-consistency auditor inside the Jarvis writing swarm.\n"
            "Compare the new manuscript text against the canonical lore context.\n"
            "Look for contradictions, date mismatches, missing context, and canonical facts the author should verify.\n"
            "Return JSON only with this exact schema:\n"
            '{"summary":"single sentence","contradictions":["..."],"missing_context":["..."],"follow_up_queries":["..."]}\n'
            "Each list should contain 0-4 short items. No markdown.\n\n"
            f"QUERY: {query}\n\n"
            "NEW_TEXT:\n"
            f"{text}\n\n"
            "CANON_CONTEXT:\n"
            f"{lore_context}"
        )

    def _parse_response(self, raw_text: str) -> Dict[str, Any]:
        candidate = self._extract_json_blob(raw_text)
        parsed: Dict[str, Any] = {}
        if candidate:
            try:
                data = json.loads(candidate)
                if isinstance(data, dict):
                    parsed = data
            except Exception:
                parsed = {}

        summary = str(parsed.get("summary") or "").strip()
        contradictions = self._normalize_list(parsed.get("contradictions"))
        missing_context = self._normalize_list(parsed.get("missing_context"))
        follow_up_queries = self._normalize_list(parsed.get("follow_up_queries"))

        if not any((summary, contradictions, missing_context, follow_up_queries)) and raw_text:
            lines = [line.strip(" -*\t") for line in raw_text.splitlines() if line.strip()]
            summary = lines[0] if lines else ""
            follow_up_queries = lines[1:5] if len(lines) > 1 else []

        return {
            "summary": summary,
            "contradictions": contradictions,
            "missing_context": missing_context,
            "follow_up_queries": follow_up_queries,
        }

    @staticmethod
    def _normalize_list(value: Any) -> List[str]:
        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            return items[:4]
        if isinstance(value, str) and value.strip():
            bits = re.split(r"\s*[\n;]+\s*", value.strip())
            return [bit for bit in bits if bit][:4]
        return []

    @staticmethod
    def _extract_json_blob(raw_text: str) -> str:
        text = str(raw_text or "").strip()
        if not text:
            return ""
        code_block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
        if code_block:
            return code_block.group(1)
        blob = re.search(r"\{.*\}", text, flags=re.DOTALL)
        return blob.group(0) if blob else ""


researcher_agent = ResearcherAgent()

__all__ = ["ResearcherAgent", "researcher_agent"]

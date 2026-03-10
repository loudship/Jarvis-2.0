import json
import logging
import re
from typing import Any, Dict, List

import requests

from core.jarvis.os_bridge.affinity_manager import affinity

logger = logging.getLogger("CriticAgent")


class CriticAgent:
    """Analyzes prose for pacing, repetition, and tonal consistency."""

    DEFAULT_MODEL = "qwen2.5:7b"
    OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

    def execute(self, text_chunk: str, context_data: Dict[str, Any]) -> Dict[str, Any]:
        text = str(text_chunk or "").strip()
        meta = dict(context_data or {})
        if not text:
            return {
                "ok": False,
                "summary": "No prose was provided for critique.",
                "strengths": [],
                "risks": [],
                "revision_focus": [],
                "raw_text": "",
            }

        model_id = str(meta.get("model_id") or self.DEFAULT_MODEL).strip() or self.DEFAULT_MODEL
        prompt = self._build_prompt(text=text, context_data=meta)

        affinity.HardLockProcessTree("ollama")
        affinity.enforce_process_governor("ollama")

        payload = {
            "model": model_id,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_gpu": 0,
                "temperature": 0.2,
                "num_predict": 320,
            },
        }

        try:
            response = requests.post(self.OLLAMA_URL, json=payload, timeout=70)
            response.raise_for_status()
            data = response.json()
            raw_text = str(data.get("response", "")).strip()
        except Exception as exc:
            logger.warning("CriticAgent generation fault: %s", exc)
            return {
                "ok": False,
                "summary": "Critic could not analyze the passage.",
                "strengths": [],
                "risks": [str(exc)],
                "revision_focus": [],
                "raw_text": "",
            }

        parsed = self._parse_response(raw_text)
        parsed["ok"] = bool(parsed.get("summary") or parsed.get("strengths") or parsed.get("risks") or parsed.get("revision_focus"))
        parsed["raw_text"] = raw_text
        return parsed

    def _build_prompt(self, text: str, context_data: Dict[str, Any]) -> str:
        chapter_count = int(context_data.get("chapter_count", 0) or 0)
        source = str(context_data.get("source") or "manual_command")
        return (
            "You are The Critic, a precision prose analyst inside the Jarvis writing swarm.\n"
            "Review the passage for pacing, repetitive sentence structure, tonal consistency, and narrative drag.\n"
            "Stay concise and actionable. Prefer line-level craft guidance over abstract theory.\n"
            "Return JSON only with this exact schema:\n"
            '{"summary":"single sentence","strengths":["..."],"risks":["..."],"revision_focus":["..."]}\n'
            "Each list should contain 2-4 short items. No markdown.\n\n"
            f"SOURCE={source} | CHAPTER_COUNT={chapter_count}\n"
            "PASSAGE:\n"
            f"{text}"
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
        strengths = self._normalize_list(parsed.get("strengths"))
        risks = self._normalize_list(parsed.get("risks"))
        revision_focus = self._normalize_list(parsed.get("revision_focus"))

        if not any((summary, strengths, risks, revision_focus)) and raw_text:
            lines = [line.strip(" -*\t") for line in raw_text.splitlines() if line.strip()]
            summary = lines[0] if lines else ""
            revision_focus = lines[1:5] if len(lines) > 1 else []

        return {
            "summary": summary,
            "strengths": strengths,
            "risks": risks,
            "revision_focus": revision_focus,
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


critic_agent = CriticAgent()

__all__ = ["CriticAgent", "critic_agent"]

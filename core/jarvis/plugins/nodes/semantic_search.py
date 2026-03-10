from __future__ import annotations

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec
from core.jarvis.umb.vector_engine import vector_engine


class SemanticSearchNodePlugin(BaseNodePlugin):
    template_id = "semantic_search"
    title = "Semantic Search"
    accent = "#4CB6CB"
    default_size = (230.0, 140.0)
    description = "Runs vector search and yields structured matches."
    sort_order = 50

    executor_kind = "semantic_search"
    device_preference = "cpu"
    model_key = "semantic_search/default"
    router_model_id = "qwen2.5:7b"
    prefetch_key = "semantic_search/default"
    timeout_sec = 120

    input_ports = (PluginPortSpec("query", "Query", "input", "text", required=True),)
    output_ports = (PluginPortSpec("matches", "Matches", "output", "json", multiple=True),)
    default_config = {"top_k": 5}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        query = context.first_text("query", "prompt", "topic")
        top_k = int(context.config.get("top_k", 5) or 5)
        matches = vector_engine.search_lore(query or "jarvis", k=top_k)
        summary = f"Semantic search returned {len(matches)} match(es)."
        outputs = [
            context.write_artifact(
                "matches",
                matches,
                "json",
                summary=summary,
                metadata={"kind": "matches"},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["SemanticSearchNodePlugin"]

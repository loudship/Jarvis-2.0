from __future__ import annotations

from core.jarvis.plugins.base import (
    BaseNodePlugin,
    PluginConfigField,
    PluginExecutionContext,
    PluginExecutionResult,
    PluginPortSpec,
)
from core.jarvis.umb.umb_daemon import umb


class LibrarianNodePlugin(BaseNodePlugin):
    template_id = "librarian"
    title = "Librarian"
    accent = "#84DCC6"
    default_size = (220.0, 140.0)
    description = "Queries local lore and returns structured context."
    sort_order = 20

    executor_kind = "lore_lookup"
    device_preference = "cpu"
    model_key = "librarian/default"
    router_model_id = "qwen2.5:7b"
    prefetch_key = "librarian/default"
    timeout_sec = 90

    input_ports = (PluginPortSpec("query", "Query", "input", "text", required=True),)
    output_ports = (PluginPortSpec("context", "Context", "output", "json", multiple=True),)
    default_config = {"top_k": 5, "similarity_threshold": 0.35}
    config_fields = (
        PluginConfigField(
            "top_k",
            "Top-K",
            "int",
            default=5,
            minimum=1,
            maximum=20,
            step=1,
            help_text="Maximum lore records to return.",
        ),
        PluginConfigField(
            "similarity_threshold",
            "Similarity Threshold",
            "float",
            default=0.35,
            minimum=0.0,
            maximum=1.0,
            step=0.05,
            help_text="Minimum semantic score for retained matches.",
        ),
    )

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        config = self.resolve_config(context.config)
        query = context.first_text("query", "prompt", "topic", "payload")
        top_k = max(1, min(int(config.get("top_k", 5) or 5), 20))
        similarity_threshold = float(config.get("similarity_threshold", 0.35) or 0.35)

        ensure_started = getattr(umb, "ensure_lore_services_started", None)
        if callable(ensure_started):
            ensure_started()
        vector_engine = getattr(umb, "vector_engine", None)
        if vector_engine is None:
            raise RuntimeError("Librarian semantic retrieval is unavailable because the vector engine is not online.")

        hits = vector_engine.search_lore(query, k=top_k)
        payload: list[dict[str, object]] = []
        for row in hits:
            score = float(row.get("score", 0.0) or 0.0)
            if score < similarity_threshold:
                continue
            payload.append(
                {
                    "entity_name": str(row.get("entity_name") or ""),
                    "content": str(row.get("content") or "")[:1200],
                    "score": score,
                    "metadata": dict(row.get("metadata") or {}),
                }
            )

        summary = (
            f"Librarian returned {len(payload)} semantic context record(s) for '{query or 'empty query'}' "
            f"(top_k={top_k}, threshold={similarity_threshold:.2f})."
        )
        outputs = [
            context.write_artifact(
                "context",
                payload,
                "json",
                summary=summary,
                metadata={
                    "kind": "context",
                    "retrieval_backend": "semantic",
                    "top_k": top_k,
                    "similarity_threshold": similarity_threshold,
                },
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary, metadata={"config": config})


__all__ = ["LibrarianNodePlugin"]

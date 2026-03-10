from __future__ import annotations

from core.jarvis.plugins.base import BaseNodePlugin, PluginExecutionContext, PluginExecutionResult, PluginPortSpec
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
    default_config = {"source": "umb"}

    def execute(self, context: PluginExecutionContext) -> PluginExecutionResult:
        query = context.first_text("query", "prompt", "topic", "payload")
        like = f"%{query}%"
        rows = umb.execute_read(
            """
            SELECT entity_name, content
            FROM genesis_lore
            WHERE entity_name LIKE ? OR content LIKE ?
            ORDER BY id DESC
            LIMIT 5
            """,
            (like, like),
        )
        payload = [
            {
                "entity_name": str(row["entity_name"] or ""),
                "content": str(row["content"] or "")[:1200],
            }
            for row in rows
        ]
        summary = f"Librarian returned {len(payload)} context record(s) for '{query or 'empty query'}'."
        outputs = [
            context.write_artifact(
                "context",
                payload,
                "json",
                summary=summary,
                metadata={"kind": "context"},
            )
        ]
        return PluginExecutionResult(outputs=outputs, summary=summary)


__all__ = ["LibrarianNodePlugin"]

from core.jarvis.umb.umb_daemon import umb
from plugins.core.obsidian_facade import vault

def export_lore_to_markdown(*args) -> str:
    """Extracts UMB SQLite lore and writes it to a physical .md file for Obsidian."""
    query = "SELECT entity_name, content FROM genesis_lore"
    results = umb.execute_read(query)
    
    if not results:
        return "Lore database is empty. Nothing to export."
        
    md_content = "# The Genesis Lore Index\n\n"
    for name, content in results:
        md_content += f"## {name}\n{content}\n\n"
        
    export_filename = "lore_index_compiled.md"
    vault.commit_document(export_filename, md_content)
    
    return f"Successfully exported {len(results)} lore nodes to {export_filename}."

def register_commands():
    """Binds the slash command to the function."""
    return {
        "/export_lore": export_lore_to_markdown
    }

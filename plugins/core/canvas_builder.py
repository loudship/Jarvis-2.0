import json
import uuid
import logging
from core.jarvis.umb.umb_daemon import umb
from plugins.core.obsidian_facade import vault

logger = logging.getLogger("Canvas_Builder")

def generate_spatial_canvas(*args) -> str:
    """
    V4 Spatial Node Generator.
    Extracts entities from the UMB and mathematically plots them onto a 2D coordinate plane 
    compatible with the Obsidian .canvas JSON schema.
    """
    query = "SELECT id, entity_name, content FROM genesis_lore"
    results = umb.execute_read(query)
    
    if not results:
        return "[FAULT] Lore database is empty. Spatial mapping aborted."
        
    nodes = []
    edges = []
    
    # Starting coordinate anchor
    cursor_x = 0
    cursor_y = 0
    
    # Mathematical layout constraints (Standard Grid Algorithm)
    NODE_WIDTH = 400
    NODE_HEIGHT = 200
    PADDING_X = 50
    PADDING_Y = 50
    MAX_ROW_WIDTH = 1500
    
    for idx, name, content in results:
        node_id = str(uuid.uuid4()).replace("-", "")[:16]
        
        nodes.append({
            "id": node_id,
            "type": "text",
            "text": f"### {name}\n\n{content}",
            "x": cursor_x,
            "y": cursor_y,
            "width": NODE_WIDTH,
            "height": NODE_HEIGHT
        })
        
        # Advance the spatial cursor
        cursor_x += (NODE_WIDTH + PADDING_X)
        if cursor_x > MAX_ROW_WIDTH:
            cursor_x = 0
            cursor_y += (NODE_HEIGHT + PADDING_Y)
            
    canvas_payload = {
        "nodes": nodes,
        "edges": edges # In a future upgrade, the LLM will map semantic edges here
    }
    
    # Serialize to JSON and commit via the Obsidian Vault Facade
    canvas_json = json.dumps(canvas_payload, indent=2)
    filename = "genesis_spatial_map.canvas"
    vault.commit_document(filename, canvas_json)
    
    logger.info(f"Synthesized Obsidian Canvas with {len(nodes)} entities.")
    return f"Successfully plotted {len(nodes)} spatial nodes to {filename}."

def register_commands():
    """Binds the execution routine to the Swarm Comms matrix."""
    return {
        "/build_canvas": generate_spatial_canvas
    }

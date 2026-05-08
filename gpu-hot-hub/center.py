import os
import time
from typing import Dict, Any, Optional, List
from datetime import datetime
from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="GPU Hot Hub")

from pathlib import Path as _Path
_static_dir = _Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

GPU_HOT_TOKEN = os.environ.get("GPU_HOT_TOKEN", "gpu-hot-token")
STALE_THRESHOLD = 60  # seconds

# In-memory storage
nodes_storage: Dict[str, Dict[str, Any]] = {}
history_storage: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}

class GPUDataPayload(BaseModel):
    node_id: str
    hostname: str
    reported_at: Optional[str] = None
    data: Dict[str, Any]

def verify_token(authorization: Optional[str] = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header missing")
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid authorization header format")
    if parts[1] != GPU_HOT_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid token")
    return True

@app.get("/health")
def health_check():
    return {"ok": True}

@app.post("/api/ingest")
def ingest_data(payload: GPUDataPayload, _ = Depends(verify_token)):
    now = time.time()
    reported_at = payload.reported_at or datetime.utcnow().isoformat() + "Z"
    
    nodes_storage[payload.node_id] = {
        "hostname": payload.hostname,
        "last_seen": now,
        "reported_at": reported_at,
        "data": payload.data
    }
    
    if payload.node_id not in history_storage:
        history_storage[payload.node_id] = {}
        
    gpus = payload.data.get("gpus", {})
    for gpu_idx, gpu_info in gpus.items():
        if gpu_idx not in history_storage[payload.node_id]:
            history_storage[payload.node_id][gpu_idx] = []
            
        history_storage[payload.node_id][gpu_idx].append({
            "timestamp": reported_at,
            "utilization": gpu_info.get("utilization", 0),
            "memory_used": gpu_info.get("memory_used", 0),
            "memory_total": gpu_info.get("memory_total", 1),
            "temperature": gpu_info.get("temperature", 0),
            "power_draw": gpu_info.get("power_draw", 0)
        })
        
        # Keep last 10 minutes (60 samples for 10s intervals)
        history_storage[payload.node_id][gpu_idx] = history_storage[payload.node_id][gpu_idx][-60:]

    return {"status": "ok", "node_id": payload.node_id}

@app.get("/api/nodes")
def get_nodes():
    import copy
    now = time.time()
    result = {}
    for node_id, info in nodes_storage.items():
        stale = (now - info["last_seen"]) > STALE_THRESHOLD
        node_info = copy.deepcopy(info)
        node_info["status"] = "offline" if stale else "online"
        
        if node_id in history_storage:
             for gpu_idx, gpu_info in node_info["data"].get("gpus", {}).items():
                  hist = history_storage[node_id].get(gpu_idx, [])
                  gpu_info["history_util"] = [x["utilization"] for x in hist[-20:]]
                  
        result[node_id] = node_info
    return result

@app.delete("/api/nodes/{node_id}")
def delete_node(node_id: str, _ = Depends(verify_token)):
    if node_id not in nodes_storage:
        raise HTTPException(status_code=404, detail="Node not found")
    del nodes_storage[node_id]
    if node_id in history_storage:
        del history_storage[node_id]
    return {"ok": True, "deleted": node_id}

@app.get("/api/history/{node_id}")
def get_history(node_id: str):
    if node_id not in history_storage:
        return {}
    return history_storage[node_id]

@app.get("/", response_class=HTMLResponse)
def index():
    from pathlib import Path
    index_path = Path(__file__).parent / "index.html"
    if index_path.exists():
        return index_path.read_text(encoding="utf-8")
    return "<html><body><h1>Dashboard UI (index.html) not found.</h1></body></html>"

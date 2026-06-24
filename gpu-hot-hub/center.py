import os
import time
import json
import hmac
import hashlib
import secrets
import tempfile
import threading
from typing import Dict, Any, Optional, List
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="GPU Hot Hub", docs_url=None, redoc_url=None, openapi_url=None)

from pathlib import Path as _Path
_static_dir = _Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

ADMIN_TOKEN = os.environ.get("GPU_HOT_ADMIN_TOKEN", "").strip()
SHARED_INGEST_TOKEN = (
    os.environ.get("GPU_HOT_INGEST_TOKEN", "").strip()
    or os.environ.get("GPU_HOT_TOKEN", "").strip()
)
STALE_THRESHOLD = 60  # 秒
MAX_NODES = int(os.environ.get("GPU_HOT_MAX_NODES", "200"))
MAX_GPUS_PER_NODE = int(os.environ.get("GPU_HOT_MAX_GPUS_PER_NODE", "16"))
MAX_NODE_ID_LENGTH = int(os.environ.get("GPU_HOT_MAX_NODE_ID_LENGTH", "80"))
MAX_TEXT_LENGTH = int(os.environ.get("GPU_HOT_MAX_TEXT_LENGTH", "200"))


def _parse_token_map(raw: str) -> Dict[str, str]:
    """Parse node token config from JSON or node=token comma-separated pairs."""
    raw = (raw or "").strip()
    if not raw:
        return {}

    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("GPU_HOT_NODE_TOKENS must be a JSON object") from exc
        if not isinstance(data, dict):
            raise RuntimeError("GPU_HOT_NODE_TOKENS must be a JSON object")
        return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()}

    result: Dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" in item:
            key, value = item.split("=", 1)
        elif ":" in item:
            key, value = item.split(":", 1)
        else:
            raise RuntimeError("GPU_HOT_NODE_TOKENS entries must use node=token")
        key = key.strip()
        value = value.strip()
        if key and value:
            result[key] = value
    return result


NODE_TOKENS = _parse_token_map(os.environ.get("GPU_HOT_NODE_TOKENS", ""))


def _extract_bearer_token(authorization: Optional[str], *, required: bool = True) -> Optional[str]:
    if not authorization:
        if required:
            raise HTTPException(status_code=401, detail="Authorization header missing")
        return None
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        if required:
            raise HTTPException(status_code=401, detail="Invalid authorization header format")
        return None
    return parts[1]


def _token_matches(provided: Optional[str], configured: str) -> bool:
    if not provided or not configured:
        return False
    configured = configured.strip()
    if configured.startswith("sha256:"):
        expected = configured[len("sha256:"):].strip().lower()
        actual = hashlib.sha256(provided.encode("utf-8")).hexdigest()
        return hmac.compare_digest(actual, expected)
    return hmac.compare_digest(provided, configured)


def _validate_id(value: str, field_name: str, *, max_len: Optional[int] = None) -> str:
    text = (value or "").strip()
    max_len = max_len or MAX_NODE_ID_LENGTH
    if not text:
        raise HTTPException(status_code=400, detail=f"{field_name} is required")
    if len(text) > max_len:
        raise HTTPException(status_code=400, detail=f"{field_name} is too long")
    if any(ch in text for ch in "\r\n\t"):
        raise HTTPException(status_code=400, detail=f"{field_name} contains invalid characters")
    return text


def _clean_text(value: Optional[str], field_name: str, *, max_len: int = MAX_TEXT_LENGTH) -> str:
    text = (value or "").strip()
    if len(text) > max_len:
        raise HTTPException(status_code=400, detail=f"{field_name} is too long")
    return text

META_PATH = Path(__file__).parent / "meta.json"
_meta_lock = threading.Lock()

def _load_meta() -> Dict[str, Any]:
    if META_PATH.exists():
        try:
            with META_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("nodes", {})
                    data.setdefault("aliases", {})
                    data.setdefault("occupancy", {})
                    data.setdefault("reservations", {})
                    return data
        except (OSError, json.JSONDecodeError):
            pass
    return {"nodes": {}, "aliases": {}, "occupancy": {}, "reservations": {}}

def _save_meta(data: Dict[str, Any]) -> None:
    tmp = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=str(META_PATH.parent),
        prefix=".meta.", suffix=".tmp", delete=False,
    )
    try:
        json.dump(data, tmp, ensure_ascii=False, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        os.replace(tmp.name, META_PATH)
    except Exception:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise

meta_storage: Dict[str, Any] = _load_meta()

# Realtime node samples live in memory; latest node snapshots persist in meta_storage["nodes"].
nodes_storage: Dict[str, Dict[str, Any]] = {}

# 内存中的实时节点和历史采样数据；重启后由 reporter 重新上报填充。
nodes_storage: Dict[str, Dict[str, Any]] = {}
history_storage: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}

class GPUDataPayload(BaseModel):
    node_id: str
    hostname: str
    reported_at: Optional[str] = None
    data: Dict[str, Any]

def verify_admin_token(
    authorization: Optional[str] = Header(None),
    x_gpu_hub_admin_token: Optional[str] = Header(None, alias="X-GPU-Hub-Admin-Token"),
):
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="Admin token is not configured")
    token = x_gpu_hub_admin_token or _extract_bearer_token(authorization, required=False)
    if not _token_matches(token, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid admin token")
    return True


def verify_ingest_token(payload: GPUDataPayload, authorization: Optional[str] = Header(None)):
    token = _extract_bearer_token(authorization)
    node_id = _validate_id(payload.node_id, "node_id")

    if SHARED_INGEST_TOKEN and _token_matches(token, SHARED_INGEST_TOKEN):
        return True

    node_token = NODE_TOKENS.get(node_id)
    if node_token:
        if _token_matches(token, node_token):
            return True
        raise HTTPException(status_code=401, detail="Invalid node token")

    if SHARED_INGEST_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid ingest token")

    if NODE_TOKENS:
        raise HTTPException(status_code=401, detail="Unknown node or missing node token")
    raise HTTPException(status_code=503, detail="Ingest token is not configured")


def _sanitize_ingest_payload(payload: GPUDataPayload) -> Dict[str, Any]:
    node_id = _validate_id(payload.node_id, "node_id")
    hostname = _clean_text(payload.hostname, "hostname")
    reported_at = _clean_text(payload.reported_at, "reported_at", max_len=80) or datetime.utcnow().isoformat() + "Z"

    data = dict(payload.data or {})
    gpus = data.get("gpus", {})
    if gpus is None:
        gpus = {}
    if not isinstance(gpus, dict):
        raise HTTPException(status_code=400, detail="data.gpus must be an object")
    if len(gpus) > MAX_GPUS_PER_NODE:
        raise HTTPException(status_code=400, detail="too many GPUs in payload")

    sanitized_gpus: Dict[str, Dict[str, Any]] = {}
    for gpu_idx, gpu_info in gpus.items():
        gpu_key = _validate_id(str(gpu_idx), "gpu_idx", max_len=32)
        if not isinstance(gpu_info, dict):
            raise HTTPException(status_code=400, detail="GPU info must be an object")
        sanitized_gpus[gpu_key] = gpu_info
    data["gpus"] = sanitized_gpus

    return {
        "node_id": node_id,
        "hostname": hostname,
        "reported_at": reported_at,
        "data": data,
    }


def _ensure_node_capacity(node_id: str) -> None:
    if node_id not in nodes_storage and len(nodes_storage) >= MAX_NODES:
        raise HTTPException(status_code=429, detail="node limit reached")
    return True


def _parse_reservation_time(value: Optional[str], field_name: str) -> datetime:
    text = _clean_text(value, field_name, max_len=80)
    if not text:
        raise HTTPException(status_code=400, detail=f"{field_name} is required")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field_name} must be an ISO datetime")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed


def _reservation_times(reservation: Dict[str, Any]) -> Optional[tuple]:
    try:
        return (
            _parse_reservation_time(str(reservation.get("start", "")), "start"),
            _parse_reservation_time(str(reservation.get("end", "")), "end"),
        )
    except HTTPException:
        return None


def _find_reservation_conflict(
    reservations: List[Dict[str, Any]],
    start_at: datetime,
    end_at: datetime,
    *,
    exclude_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    for reservation in reservations:
        if exclude_id and reservation.get("id") == exclude_id:
            continue
        times = _reservation_times(reservation)
        if not times:
            continue
        existing_start, existing_end = times
        if start_at < existing_end and end_at > existing_start:
            return reservation
    return None


def _clean_reservation_payload(payload: "ReservationPayload") -> Dict[str, Any]:
    user = _clean_text(payload.user, "user")
    if not user:
        raise HTTPException(status_code=400, detail="user is required")
    purpose = _clean_text(payload.purpose, "purpose", max_len=500)
    start_at = _parse_reservation_time(payload.start, "start")
    end_at = _parse_reservation_time(payload.end, "end")
    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end must be after start")
    return {
        "user": user,
        "purpose": purpose,
        "start": start_at.isoformat(),
        "end": end_at.isoformat(),
    }

@app.get("/health")
def health_check():
    return {"ok": True}

@app.post("/api/ingest")
def ingest_data(payload: GPUDataPayload, authorization: Optional[str] = Header(None)):
    verify_ingest_token(payload, authorization)
    now = time.time()
    sanitized = _sanitize_ingest_payload(payload)
    node_id = sanitized["node_id"]
    _ensure_node_capacity(node_id)
    reported_at = sanitized["reported_at"]
    
    node_snapshot = {
        "hostname": sanitized["hostname"],
        "last_seen": now,
        "reported_at": reported_at,
        "data": sanitized["data"]
    }
    nodes_storage[node_id] = node_snapshot
    with _meta_lock:
        meta_storage.setdefault("nodes", {})[node_id] = node_snapshot
        _save_meta(meta_storage)
    
    if node_id not in history_storage:
        history_storage[node_id] = {}
        
    gpus = sanitized["data"].get("gpus", {})
    for gpu_idx, gpu_info in gpus.items():
        if gpu_idx not in history_storage[node_id]:
            history_storage[node_id][gpu_idx] = []
            
        history_storage[node_id][gpu_idx].append({
            "timestamp": reported_at,
            "utilization": gpu_info.get("utilization", 0),
            "memory_used": gpu_info.get("memory_used", 0),
            "memory_total": gpu_info.get("memory_total", 1),
            "temperature": gpu_info.get("temperature", 0),
            "power_draw": gpu_info.get("power_draw", 0)
        })
        
        # 保留最近 10 分钟历史数据（按 10 秒上报间隔约 60 个采样点）。
        history_storage[node_id][gpu_idx] = history_storage[node_id][gpu_idx][-60:]

    return {"status": "ok", "node_id": node_id}

@app.get("/api/nodes")
def get_nodes():
    import copy
    now = time.time()
    result = {}
    with _meta_lock:
        nodes_snapshot = copy.deepcopy(meta_storage.get("nodes", {}))
        aliases_snapshot = copy.deepcopy(meta_storage.get("aliases", {}))
        occupancy_snapshot = copy.deepcopy(meta_storage.get("occupancy", {}))
        reservations_snapshot = copy.deepcopy(meta_storage.get("reservations", {}))

    combined_nodes = nodes_snapshot
    combined_nodes.update(copy.deepcopy(nodes_storage))

    for node_id, info in combined_nodes.items():
        stale = node_id not in nodes_storage or (now - info["last_seen"]) > STALE_THRESHOLD
        node_info = copy.deepcopy(info)
        node_info["status"] = "offline" if stale else "online"
        node_info["alias"] = aliases_snapshot.get(node_id, {})
        node_info["gpu_occupancy"] = occupancy_snapshot.get(node_id, {})
        node_info["gpu_reservations"] = reservations_snapshot.get(node_id, {})

        if node_id in history_storage:
             for gpu_idx, gpu_info in node_info["data"].get("gpus", {}).items():
                  hist = history_storage[node_id].get(gpu_idx, [])
                  gpu_info["history_util"] = [x["utilization"] for x in hist[-20:]]

        result[node_id] = node_info
    return result

@app.delete("/api/nodes/{node_id}")
def delete_node(node_id: str, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    if node_id not in nodes_storage and node_id not in meta_storage.get("nodes", {}):
        raise HTTPException(status_code=404, detail="Node not found")
    nodes_storage.pop(node_id, None)
    if node_id in history_storage:
        del history_storage[node_id]
    with _meta_lock:
        changed = False
        if node_id in meta_storage.get("nodes", {}):
            del meta_storage["nodes"][node_id]
            changed = True
        if node_id in meta_storage.get("aliases", {}):
            del meta_storage["aliases"][node_id]
            changed = True
        if node_id in meta_storage.get("occupancy", {}):
            del meta_storage["occupancy"][node_id]
            changed = True
        if node_id in meta_storage.get("reservations", {}):
            del meta_storage["reservations"][node_id]
            changed = True
        if changed:
            _save_meta(meta_storage)
    return {"ok": True, "deleted": node_id}

class AliasPayload(BaseModel):
    displayName: Optional[str] = ""
    provider: Optional[str] = ""
    providerIcon: Optional[str] = ""
    note: Optional[str] = ""

class OccupancyPayload(BaseModel):
    occupant: str = ""

class ReservationPayload(BaseModel):
    user: str = ""
    purpose: Optional[str] = ""
    start: str
    end: str

class ReservationBatchPayload(ReservationPayload):
    gpu_indices: List[str]

class ReservationDeleteItemPayload(BaseModel):
    gpu_idx: str
    reservation_id: str

class ReservationBatchDeletePayload(BaseModel):
    items: List[ReservationDeleteItemPayload]

class MetaMigratePayload(BaseModel):
    aliases: Optional[Dict[str, Dict[str, Any]]] = None
    occupancy: Optional[Dict[str, Dict[str, str]]] = None

@app.get("/api/meta")
def get_meta():
    with _meta_lock:
        return {
            "aliases": dict(meta_storage.get("aliases", {})),
            "occupancy": dict(meta_storage.get("occupancy", {})),
            "reservations": dict(meta_storage.get("reservations", {})),
        }

@app.put("/api/meta/alias/{node_id}")
def put_alias(node_id: str, payload: AliasPayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    cleaned = {
        "displayName": _clean_text(payload.displayName, "displayName"),
        "provider": _clean_text(payload.provider, "provider"),
        "providerIcon": _clean_text(payload.providerIcon, "providerIcon", max_len=500),
        "note": _clean_text(payload.note, "note", max_len=500),
    }
    with _meta_lock:
        if not any(cleaned.values()):
            meta_storage.setdefault("aliases", {}).pop(node_id, None)
        else:
            meta_storage.setdefault("aliases", {})[node_id] = cleaned
        _save_meta(meta_storage)
    return {"ok": True, "node_id": node_id, "alias": cleaned}

@app.put("/api/meta/occupancy/{node_id}/{gpu_idx}")
def put_occupancy(node_id: str, gpu_idx: str, payload: OccupancyPayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    gpu_idx = _validate_id(gpu_idx, "gpu_idx", max_len=32)
    occupant = _clean_text(payload.occupant, "occupant")
    with _meta_lock:
        occ_root = meta_storage.setdefault("occupancy", {})
        node_occ = occ_root.setdefault(node_id, {})
        if occupant:
            node_occ[gpu_idx] = occupant
        else:
            node_occ.pop(gpu_idx, None)
            if not node_occ:
                occ_root.pop(node_id, None)
        _save_meta(meta_storage)
    return {"ok": True, "node_id": node_id, "gpu_idx": gpu_idx, "occupant": occupant}


def _clean_gpu_indices(gpu_indices: List[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for raw_idx in gpu_indices or []:
        gpu_idx = _validate_id(str(raw_idx), "gpu_idx", max_len=32)
        if gpu_idx not in seen:
            seen.add(gpu_idx)
            result.append(gpu_idx)
    if not result:
        raise HTTPException(status_code=400, detail="gpu_indices is required")
    return result


def _create_reservations_locked(
    node_id: str,
    gpu_indices: List[str],
    cleaned: Dict[str, Any],
    start_at: datetime,
    end_at: datetime,
) -> Dict[str, Dict[str, Any]]:
    reservations_root = meta_storage.setdefault("reservations", {})
    node_reservations = reservations_root.setdefault(node_id, {})

    for gpu_idx in gpu_indices:
        gpu_reservations = node_reservations.setdefault(gpu_idx, [])
        conflict = _find_reservation_conflict(gpu_reservations, start_at, end_at)
        if conflict:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "reservation overlaps an existing reservation",
                    "gpu_idx": gpu_idx,
                    "reservation_id": conflict.get("id"),
                },
            )

    created: Dict[str, Dict[str, Any]] = {}
    for gpu_idx in gpu_indices:
        reservation = {
            "id": secrets.token_urlsafe(8),
            **cleaned,
            "created_at": datetime.utcnow().isoformat() + "Z",
        }
        gpu_reservations = node_reservations.setdefault(gpu_idx, [])
        gpu_reservations.append(reservation)
        gpu_reservations.sort(key=lambda item: item.get("start", ""))
        created[gpu_idx] = reservation
    return created


@app.post("/api/meta/reservations/{node_id}/batch")
def create_batch_reservation(node_id: str, payload: ReservationBatchPayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    gpu_indices = _clean_gpu_indices(payload.gpu_indices)
    cleaned = _clean_reservation_payload(payload)
    start_at = _parse_reservation_time(cleaned["start"], "start")
    end_at = _parse_reservation_time(cleaned["end"], "end")
    with _meta_lock:
        reservations = _create_reservations_locked(node_id, gpu_indices, cleaned, start_at, end_at)
        _save_meta(meta_storage)
    return {
        "ok": True,
        "node_id": node_id,
        "gpu_indices": gpu_indices,
        "reservations": reservations,
    }


@app.post("/api/meta/reservations/{node_id}/batch-delete")
def delete_batch_reservations(node_id: str, payload: ReservationBatchDeletePayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    items = payload.items or []
    if not items:
        raise HTTPException(status_code=400, detail="items is required")

    cleaned_items = []
    seen = set()
    for item in items:
        gpu_idx = _validate_id(item.gpu_idx, "gpu_idx", max_len=32)
        reservation_id = _validate_id(item.reservation_id, "reservation_id", max_len=64)
        key = (gpu_idx, reservation_id)
        if key not in seen:
            seen.add(key)
            cleaned_items.append({"gpu_idx": gpu_idx, "reservation_id": reservation_id})

    with _meta_lock:
        reservations_root = meta_storage.setdefault("reservations", {})
        node_reservations = reservations_root.get(node_id, {})

        for item in cleaned_items:
            gpu_reservations = node_reservations.get(item["gpu_idx"], [])
            if not any(reservation.get("id") == item["reservation_id"] for reservation in gpu_reservations):
                raise HTTPException(
                    status_code=404,
                    detail={
                        "message": "Reservation not found",
                        "gpu_idx": item["gpu_idx"],
                        "reservation_id": item["reservation_id"],
                    },
                )

        for item in cleaned_items:
            gpu_idx = item["gpu_idx"]
            reservation_id = item["reservation_id"]
            next_reservations = [
                reservation
                for reservation in node_reservations.get(gpu_idx, [])
                if reservation.get("id") != reservation_id
            ]
            if next_reservations:
                node_reservations[gpu_idx] = next_reservations
            else:
                node_reservations.pop(gpu_idx, None)

        if not node_reservations:
            reservations_root.pop(node_id, None)
        _save_meta(meta_storage)

    return {"ok": True, "node_id": node_id, "deleted": cleaned_items, "deleted_count": len(cleaned_items)}


@app.post("/api/meta/reservations/{node_id}/{gpu_idx}")
def create_reservation(node_id: str, gpu_idx: str, payload: ReservationPayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    gpu_idx = _validate_id(gpu_idx, "gpu_idx", max_len=32)
    cleaned = _clean_reservation_payload(payload)
    start_at = _parse_reservation_time(cleaned["start"], "start")
    end_at = _parse_reservation_time(cleaned["end"], "end")
    with _meta_lock:
        reservation = _create_reservations_locked(node_id, [gpu_idx], cleaned, start_at, end_at)[gpu_idx]
        _save_meta(meta_storage)
    return {"ok": True, "node_id": node_id, "gpu_idx": gpu_idx, "reservation": reservation}

@app.put("/api/meta/reservations/{node_id}/{gpu_idx}/{reservation_id}")
def update_reservation(node_id: str, gpu_idx: str, reservation_id: str, payload: ReservationPayload, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    gpu_idx = _validate_id(gpu_idx, "gpu_idx", max_len=32)
    reservation_id = _validate_id(reservation_id, "reservation_id", max_len=64)
    cleaned = _clean_reservation_payload(payload)
    start_at = _parse_reservation_time(cleaned["start"], "start")
    end_at = _parse_reservation_time(cleaned["end"], "end")
    with _meta_lock:
        gpu_reservations = (
            meta_storage
            .setdefault("reservations", {})
            .setdefault(node_id, {})
            .setdefault(gpu_idx, [])
        )
        target = next((item for item in gpu_reservations if item.get("id") == reservation_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="Reservation not found")
        conflict = _find_reservation_conflict(gpu_reservations, start_at, end_at, exclude_id=reservation_id)
        if conflict:
            raise HTTPException(status_code=409, detail="reservation overlaps an existing reservation")
        target.update(cleaned)
        target["updated_at"] = datetime.utcnow().isoformat() + "Z"
        gpu_reservations.sort(key=lambda item: item.get("start", ""))
        _save_meta(meta_storage)
    return {"ok": True, "node_id": node_id, "gpu_idx": gpu_idx, "reservation": target}

@app.delete("/api/meta/reservations/{node_id}/{gpu_idx}/{reservation_id}")
def delete_reservation(node_id: str, gpu_idx: str, reservation_id: str, _ = Depends(verify_admin_token)):
    node_id = _validate_id(node_id, "node_id")
    gpu_idx = _validate_id(gpu_idx, "gpu_idx", max_len=32)
    reservation_id = _validate_id(reservation_id, "reservation_id", max_len=64)
    with _meta_lock:
        reservations_root = meta_storage.setdefault("reservations", {})
        node_reservations = reservations_root.get(node_id, {})
        gpu_reservations = node_reservations.get(gpu_idx, [])
        next_reservations = [item for item in gpu_reservations if item.get("id") != reservation_id]
        if len(next_reservations) == len(gpu_reservations):
            raise HTTPException(status_code=404, detail="Reservation not found")
        if next_reservations:
            node_reservations[gpu_idx] = next_reservations
        else:
            node_reservations.pop(gpu_idx, None)
        if not node_reservations:
            reservations_root.pop(node_id, None)
        _save_meta(meta_storage)
    return {"ok": True, "node_id": node_id, "gpu_idx": gpu_idx, "deleted": reservation_id}

@app.post("/api/meta/migrate")
def migrate_meta(payload: MetaMigratePayload, _ = Depends(verify_admin_token)):
    """One-time migration from a client's localStorage. Only fills fields the
    server doesn't already have - never overwrites existing server-side values."""
    added_aliases = 0
    added_occupancy = 0
    with _meta_lock:
        aliases_root = meta_storage.setdefault("aliases", {})
        for node_id, alias in (payload.aliases or {}).items():
            if not isinstance(alias, dict):
                continue
            node_id = _validate_id(str(node_id), "node_id")
            if node_id in aliases_root:
                continue
            cleaned = {
                "displayName": _clean_text(str(alias.get("displayName", "")), "displayName"),
                "provider": _clean_text(str(alias.get("provider", "")), "provider"),
                "providerIcon": _clean_text(str(alias.get("providerIcon", "")), "providerIcon", max_len=500),
                "note": _clean_text(str(alias.get("note", "")), "note", max_len=500),
            }
            if any(cleaned.values()):
                aliases_root[node_id] = cleaned
                added_aliases += 1

        occ_root = meta_storage.setdefault("occupancy", {})
        for node_id, gpu_map in (payload.occupancy or {}).items():
            if not isinstance(gpu_map, dict):
                continue
            node_id = _validate_id(str(node_id), "node_id")
            node_occ = occ_root.setdefault(node_id, {})
            for gpu_idx, occupant in gpu_map.items():
                gpu_idx = _validate_id(str(gpu_idx), "gpu_idx", max_len=32)
                occupant = _clean_text(str(occupant or ""), "occupant")
                if not occupant:
                    continue
                if gpu_idx in node_occ:
                    continue
                node_occ[gpu_idx] = occupant
                added_occupancy += 1
            if not node_occ:
                occ_root.pop(node_id, None)

        if added_aliases or added_occupancy:
            _save_meta(meta_storage)
    return {"ok": True, "added_aliases": added_aliases, "added_occupancy": added_occupancy}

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

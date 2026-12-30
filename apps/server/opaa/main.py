from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from core.agent.tools import TOOL_DEFINITIONS, ToolExecutor
from core.model_gateway.catalog import PROVIDER_CATALOG, public_catalog
from runtime.sandbox.docker import DockerSandbox, SandboxUnavailable

ROOT = Path(os.getenv("OPAA_DATA_DIR", ".")).resolve()
DB_PATH = ROOT / "state" / "opaa.db"
WORKSPACE_ROOT = ROOT / "workspaces"
def initialize() -> None:
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL, workspace TEXT NOT NULL, node_preference TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS permissions (agent_id TEXT NOT NULL, capability TEXT NOT NULL, allowed INTEGER NOT NULL, PRIMARY KEY(agent_id, capability));
        CREATE TABLE IF NOT EXISTS checkpoints (id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, created_at TEXT NOT NULL, snapshot TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT, kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS nodes (id TEXT PRIMARY KEY, kind TEXT NOT NULL, metadata TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS conversation_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT, extra TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
        """)


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield


app = FastAPI(title="OpenPersonalArmAgent", version="0.1.0", lifespan=lifespan)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    node_preference: Literal["local", "cloud", "auto"] = "auto"
    permissions: dict[str, bool] = Field(default_factory=lambda: {"workspace.read": True, "workspace.write": False, "terminal.run": False, "network.access": False})


class ProviderConfig(BaseModel):
    endpoint: str
    api_key: str
    model: str
    preset_id: str = "custom"
    capabilities: list[str] = Field(default_factory=lambda: ["chat", "stream"])
    context_length: int | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    provider_id: str


class FileWrite(BaseModel):
    content: str


class CommandRequest(BaseModel):
    command: str = Field(min_length=1, max_length=4000)
    network: bool = False
    timeout: int = Field(default=120, ge=1, le=600)


class NodeReport(BaseModel):
    node_type: Literal["cloud", "local"]
    operating_system: str
    architecture: str
    cpu: int = 0
    memory_mb: int = 0
    available_disk_mb: int = 0
    runtimes: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    status: str = "online"


providers: dict[str, ProviderConfig] = {}
subscribers: set[asyncio.Queue] = set()


async def emit(agent_id: str | None, kind: str, payload: dict[str, Any]) -> None:
    event = {"agent_id": agent_id, "kind": kind, "payload": payload, "created_at": now()}
    with connect() as db:
        db.execute("INSERT INTO events(agent_id,kind,payload,created_at) VALUES(?,?,?,?)", (agent_id, kind, json.dumps(payload), event["created_at"]))
    for queue in tuple(subscribers):
        await queue.put(event)


def agent_row(agent_id: str) -> sqlite3.Row:
    with connect() as db:
        row = db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Agent not found")
    return row


def require_permission(agent_id: str, capability: str) -> None:
    with connect() as db:
        row = db.execute("SELECT allowed FROM permissions WHERE agent_id=? AND capability=?", (agent_id, capability)).fetchone()
    if row is None or not row[0]:
        raise HTTPException(403, f"Permission denied: {capability}")


def tool_permission(agent_id: str, capability: str) -> None:
    try:
        require_permission(agent_id, capability)
    except HTTPException as exc:
        raise PermissionError(f"Permission denied: {capability}") from exc


def save_message(agent_id: str, role: str, content: str | None, extra: dict[str, Any] | None = None) -> None:
    with connect() as db:
        db.execute(
            "INSERT INTO conversation_messages(agent_id,role,content,extra,created_at) VALUES(?,?,?,?,?)",
            (agent_id, role, content, json.dumps(extra or {}), now()),
        )


def create_checkpoint_record(agent_id: str) -> str:
    row = agent_row(agent_id)
    base = WORKSPACE_ROOT / row["workspace"]
    snapshot = {}
    for path in base.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        resolved = path.resolve()
        if resolved == base.resolve() or base.resolve() not in resolved.parents:
            continue
        snapshot[str(path.relative_to(base))] = path.read_bytes().hex()
    checkpoint_id = str(uuid.uuid4())
    with connect() as db:
        db.execute("INSERT INTO checkpoints VALUES(?,?,?,?)", (checkpoint_id, agent_id, now(), json.dumps(snapshot)))
    return checkpoint_id


def workspace_path(agent_id: str, relative: str) -> Path:
    row = agent_row(agent_id)
    base = (WORKSPACE_ROOT / row["workspace"]).resolve()
    candidate = (base / relative).resolve()
    if candidate != base and base not in candidate.parents:
        raise HTTPException(400, "Path escapes authorized workspace")
    return candidate


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "opaa-control-plane"}


@app.get("/api/provider-catalog")
def provider_catalog() -> list[dict[str, Any]]:
    return public_catalog()


@app.get("/api/providers")
def list_providers() -> list[dict[str, Any]]:
    return [
        {
            "provider_id": provider_id,
            "preset_id": config.preset_id,
            "provider_name": PROVIDER_CATALOG[config.preset_id]["name"],
            "model": config.model,
            "capabilities": config.capabilities,
        }
        for provider_id, config in providers.items()
    ]


@app.post("/api/agents")
def create_agent(body: AgentCreate) -> dict[str, Any]:
    agent_id = str(uuid.uuid4())
    workspace = agent_id
    (WORKSPACE_ROOT / workspace).mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("INSERT INTO agents VALUES(?,?,?,?,?,?)", (agent_id, body.name, "Ready", workspace, body.node_preference, now()))
        db.executemany("INSERT INTO permissions VALUES(?,?,?)", [(agent_id, key, int(value)) for key, value in body.permissions.items()])
    return {"id": agent_id, "name": body.name, "state": "Ready", "workspace": workspace, "node_preference": body.node_preference, "permissions": body.permissions}


@app.get("/api/agents")
def list_agents() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM agents ORDER BY created_at DESC").fetchall()
        result = []
        for row in rows:
            agent = dict(row)
            agent["permissions"] = {p["capability"]: bool(p["allowed"]) for p in db.execute("SELECT capability,allowed FROM permissions WHERE agent_id=?", (row["id"],))}
            result.append(agent)
        return result


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: str) -> dict[str, Any]:
    row = agent_row(agent_id)
    with connect() as db:
        permissions = {p["capability"]: bool(p["allowed"]) for p in db.execute("SELECT capability,allowed FROM permissions WHERE agent_id=?", (agent_id,))}
    return {**dict(row), "permissions": permissions}


@app.post("/api/agents/{agent_id}/lifecycle/{action}")
async def lifecycle(agent_id: str, action: Literal["start", "pause", "resume", "stop", "cancel"]) -> dict[str, str]:
    row = agent_row(agent_id)
    transitions = {"start": ("Ready", "Running"), "pause": ("Running", "Paused"), "resume": ("Paused", "Running"), "stop": ("Running", "Completed"), "cancel": ("Running", "Cancelled")}
    expected, target = transitions[action]
    if row["state"] != expected:
        raise HTTPException(409, f"Cannot {action} Agent in state {row['state']}")
    with connect() as db:
        db.execute("UPDATE agents SET state=? WHERE id=?", (target, agent_id))
    await emit(agent_id, "agent.state_changed", {"from": expected, "to": target})
    return {"id": agent_id, "state": target}


@app.put("/api/agents/{agent_id}/permissions")
def set_permissions(agent_id: str, permissions: dict[str, bool]) -> dict[str, bool]:
    agent_row(agent_id)
    with connect() as db:
        db.executemany("INSERT INTO permissions VALUES(?,?,?) ON CONFLICT(agent_id,capability) DO UPDATE SET allowed=excluded.allowed", [(agent_id, k, int(v)) for k, v in permissions.items()])
    return permissions


@app.post("/api/providers")
def configure_provider(body: ProviderConfig) -> dict[str, Any]:
    if body.preset_id not in PROVIDER_CATALOG:
        raise HTTPException(400, "Unknown provider preset")
    if not body.endpoint.startswith(("https://", "http://")):
        raise HTTPException(400, "Provider endpoint must use HTTP or HTTPS")
    if not body.api_key.strip() or not body.model.strip():
        raise HTTPException(400, "API Key and Model ID are required")
    provider_id = str(uuid.uuid4())
    providers[provider_id] = body
    return {"provider_id": provider_id, "preset_id": body.preset_id, "provider_name": PROVIDER_CATALOG[body.preset_id]["name"], "model": body.model, "capabilities": body.capabilities, "secret_storage": "process_memory"}


@app.post("/api/agents/{agent_id}/chat")
async def chat(agent_id: str, body: ChatRequest) -> dict[str, Any]:
    row = agent_row(agent_id)
    if row["state"] != "Running":
        raise HTTPException(409, "Agent must be Running before chat")
    config = providers.get(body.provider_id)
    if not config:
        raise HTTPException(404, "Provider not found")
    with connect() as db:
        history_rows = db.execute("SELECT role,content,extra FROM conversation_messages WHERE agent_id=? ORDER BY id", (agent_id,)).fetchall()
    messages: list[dict[str, Any]] = [{"role": "system", "content": "You are the user's personal agent. Use the provided tools only for work explicitly requested by the user. Never claim a tool succeeded unless its result confirms success."}]
    for history in history_rows:
        item: dict[str, Any] = {"role": history["role"], "content": history["content"]}
        item.update(json.loads(history["extra"] or "{}"))
        messages.append(item)
    save_message(agent_id, "user", body.message)
    messages.append({"role": "user", "content": body.message})
    await emit(agent_id, "agent.message_received", {"model": config.model})
    use_tools = "tool_calls" in config.capabilities
    executor = ToolExecutor(
        WORKSPACE_ROOT / row["workspace"],
        lambda capability: tool_permission(agent_id, capability),
        lambda: create_checkpoint_record(agent_id),
    )
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            for _ in range(8):
                request_data: dict[str, Any] = {"model": config.model, "messages": messages}
                if use_tools:
                    request_data["tools"] = TOOL_DEFINITIONS
                    request_data["tool_choice"] = "auto"
                response = await client.post(config.endpoint.rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {config.api_key}"}, json=request_data)
                response.raise_for_status()
                model_message = response.json()["choices"][0]["message"]
                tool_calls = model_message.get("tool_calls") or []
                assistant_record = {"role": "assistant", "content": model_message.get("content")}
                if tool_calls:
                    assistant_record["tool_calls"] = tool_calls
                messages.append(assistant_record)
                save_message(agent_id, "assistant", assistant_record["content"], {"tool_calls": tool_calls} if tool_calls else {})
                if not tool_calls:
                    answer = model_message.get("content") or ""
                    await emit(agent_id, "agent.response", {"model": config.model})
                    return {"model": config.model, "content": answer}
                for call in tool_calls:
                    call_id = call.get("id", str(uuid.uuid4()))
                    function = call.get("function", {})
                    tool_name = function.get("name", "")
                    await emit(agent_id, "tool.started", {"name": tool_name})
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                        result_data = executor.execute(tool_name, arguments)
                    except (ValueError, TypeError, KeyError, OSError, PermissionError, SandboxUnavailable) as exc:
                        result_data = ToolExecutor.format_error(exc)
                    tool_result = json.dumps(result_data, ensure_ascii=False)
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": tool_result})
                    save_message(agent_id, "tool", tool_result, {"tool_call_id": call_id})
                    await emit(agent_id, "tool.finished", {"name": tool_name, "error": result_data.get("error")})
                    if result_data.get("checkpoint_id"):
                        await emit(agent_id, "workspace.checkpoint_created", {"checkpoint_id": result_data["checkpoint_id"], "reason": "before_tool_mutation"})
            raise HTTPException(502, "Agent tool-call limit reached")
    except HTTPException:
        raise
    except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError) as exc:
        await emit(agent_id, "model.error", {"message": str(exc)})
        raise HTTPException(502, "Model request failed") from exc


@app.get("/api/agents/{agent_id}/files/{path:path}")
def read_file(agent_id: str, path: str) -> dict[str, str]:
    require_permission(agent_id, "workspace.read")
    target = workspace_path(agent_id, path)
    if not target.is_file():
        raise HTTPException(404, "File not found")
    return {"path": path, "content": target.read_text(encoding="utf-8")}


@app.put("/api/agents/{agent_id}/files/{path:path}")
async def write_file(agent_id: str, path: str, body: FileWrite) -> dict[str, Any]:
    require_permission(agent_id, "workspace.write")
    target = workspace_path(agent_id, path)
    checkpoint_id = create_checkpoint_record(agent_id)
    previous = target.read_text(encoding="utf-8") if target.exists() and target.is_file() else ""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    diff = "".join(__import__("difflib").unified_diff(previous.splitlines(True), body.content.splitlines(True), fromfile=f"a/{path}", tofile=f"b/{path}"))
    await emit(agent_id, "workspace.file_changed", {"path": path, "diff": diff})
    return {"path": path, "diff": diff, "checkpoint_id": checkpoint_id}


@app.post("/api/agents/{agent_id}/checkpoints")
def checkpoint(agent_id: str) -> dict[str, str]:
    return {"id": create_checkpoint_record(agent_id), "created_at": now()}


@app.post("/api/agents/{agent_id}/checkpoints/{checkpoint_id}/restore")
async def restore_checkpoint(agent_id: str, checkpoint_id: str) -> dict[str, str]:
    row = agent_row(agent_id)
    with connect() as db:
        cp = db.execute("SELECT snapshot FROM checkpoints WHERE id=? AND agent_id=?", (checkpoint_id, agent_id)).fetchone()
    if cp is None:
        raise HTTPException(404, "Checkpoint not found")
    base = WORKSPACE_ROOT / row["workspace"]
    snapshot = json.loads(cp[0])
    for path in list(base.rglob("*")):
        if path.is_file() and str(path.relative_to(base)) not in snapshot:
            path.unlink()
    for relative, data in snapshot.items():
        target = workspace_path(agent_id, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes.fromhex(data))
    await emit(agent_id, "workspace.checkpoint_restored", {"checkpoint_id": checkpoint_id})
    return {"status": "restored", "checkpoint_id": checkpoint_id}


@app.post("/api/agents/{agent_id}/tools/command")
async def run_command(agent_id: str, body: CommandRequest) -> dict[str, Any]:
    require_permission(agent_id, "terminal.run")
    if body.network:
        require_permission(agent_id, "network.access")
    row = agent_row(agent_id)
    workspace = WORKSPACE_ROOT / row["workspace"]
    try:
        result = DockerSandbox().run(workspace, body.command, body.network, body.timeout)
    except SandboxUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    await emit(agent_id, "sandbox.command_finished", {"exit_code": result["exit_code"]})
    return result


@app.post("/api/nodes")
def register_node(report: NodeReport) -> dict[str, Any]:
    node_id = str(uuid.uuid4())
    metadata = report.model_dump()
    with connect() as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?)", (node_id, report.node_type, json.dumps(metadata), report.status, now()))
    return {"node_id": node_id, **metadata, "updated_at": now()}


@app.get("/api/nodes")
def list_nodes() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute("SELECT * FROM nodes ORDER BY updated_at DESC").fetchall()
    return [{"node_id": r["id"], **json.loads(r["metadata"]), "updated_at": r["updated_at"]} for r in rows]


@app.websocket("/api/events")
async def events(websocket: WebSocket) -> None:
    await websocket.accept()
    queue: asyncio.Queue = asyncio.Queue()
    subscribers.add(queue)
    try:
        while True:
            await websocket.send_json(await queue.get())
    except WebSocketDisconnect:
        pass
    finally:
        subscribers.discard(queue)

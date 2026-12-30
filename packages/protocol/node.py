"""Cloud Node 和 Local Node 共用的协议数据类型。"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class NodeReport(BaseModel):
    node_type: Literal["cloud", "local"]
    operating_system: str
    architecture: str
    cpu: int = Field(default=0, ge=0)
    memory_mb: int = Field(default=0, ge=0)
    available_disk_mb: int = Field(default=0, ge=0)
    runtimes: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    desktop_status: str | None = Field(default=None, max_length=300)
    workspace_ids: list[str] = Field(default_factory=list)
    status: Literal["online", "offline", "busy"] = "online"


class PairRequest(BaseModel):
    pairing_code: str = Field(min_length=16, max_length=128)
    report: NodeReport


class NodeHeartbeat(BaseModel):
    report: NodeReport | None = None


class NodeTaskCreate(BaseModel):
    instruction: str | None = Field(default=None, max_length=20_000)
    task_type: Literal["instruction", "command", "desktop", "restore"] = "instruction"
    workspace_id: str | None = None
    command: str | None = Field(default=None, max_length=4_000)
    network: bool = False
    timeout: int = Field(default=120, ge=1, le=600)
    node_preference: Literal["local", "cloud", "auto"] = "auto"
    required_capabilities: list[str] = Field(default_factory=list)


class NodeTaskEvent(BaseModel):
    kind: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)


class NodeTaskResult(BaseModel):
    status: Literal["completed", "failed"]
    result: dict[str, Any] = Field(default_factory=dict)

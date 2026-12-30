"""为节点命令保存可恢复的工作区快照并生成文本差异。"""

from __future__ import annotations

import base64
import difflib
import gzip
import json
import os
import uuid
from pathlib import Path, PurePosixPath
from typing import Any


MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024
MAX_SNAPSHOT_JSON_BYTES = 176 * 1024 * 1024
MAX_WORKSPACE_FILES = 20_000
MAX_DIFF_BYTES = 64 * 1024
MAX_DIFF_TOTAL_BYTES = 1024 * 1024
MAX_CHANGED_FILES = 100


def read_workspace(workspace: Path) -> dict[str, bytes]:
    root = workspace.resolve()
    files: dict[str, bytes] = {}
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        resolved = path.resolve()
        if root not in resolved.parents:
            continue
        data = path.read_bytes()
        total += len(data)
        if total > MAX_SNAPSHOT_BYTES:
            raise ValueError("工作区快照超过 128 MiB 限制")
        if len(files) >= MAX_WORKSPACE_FILES:
            raise ValueError("工作区文件数量超过 20,000 个限制")
        files[path.relative_to(root).as_posix()] = data
    return files


def checkpoint_workspace(workspace: Path, checkpoint_root: Path) -> str:
    files = read_workspace(workspace)
    checkpoint_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    checkpoint_id = str(uuid.uuid4())
    data = {path: base64.b64encode(content).decode("ascii") for path, content in files.items()}
    destination = checkpoint_root / f"{checkpoint_id}.json.gz"
    temporary = checkpoint_root / f".{checkpoint_id}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(gzip.compress(json.dumps(data, separators=(",", ":")).encode()))
    os.replace(temporary, destination)
    return checkpoint_id


def checkpoint_files(checkpoint_root: Path, checkpoint_id: str) -> dict[str, bytes]:
    if not checkpoint_id or any(char not in "0123456789abcdef-" for char in checkpoint_id.lower()):
        raise ValueError("本地检查点 ID 无效")
    path = checkpoint_root / f"{checkpoint_id}.json.gz"
    with gzip.open(path, "rb") as stream:
        decoded = stream.read(MAX_SNAPSHOT_JSON_BYTES + 1)
    if len(decoded) > MAX_SNAPSHOT_JSON_BYTES:
        raise ValueError("本地检查点解压后超过大小限制")
    data = json.loads(decoded)
    if not isinstance(data, dict):
        raise ValueError("本地检查点格式无效")
    files: dict[str, bytes] = {}
    total = 0
    if len(data) > MAX_WORKSPACE_FILES:
        raise ValueError("本地检查点文件数量超过限制")
    for relative, encoded in data.items():
        if not isinstance(relative, str) or not isinstance(encoded, str):
            raise ValueError("本地检查点格式无效")
        content = base64.b64decode(encoded, validate=True)
        total += len(content)
        if total > MAX_SNAPSHOT_BYTES:
            raise ValueError("本地检查点超过 128 MiB 限制")
        files[relative] = content
    return files


def file_changes(before: dict[str, bytes], after: dict[str, bytes], checkpoint_id: str | None = None) -> list[dict[str, Any]]:
    changes = []
    total_diff_bytes = 0
    omitted = 0
    for relative in sorted(set(before) | set(after)):
        old = before.get(relative, b"")
        new = after.get(relative, b"")
        if old == new:
            continue
        if len(changes) >= MAX_CHANGED_FILES or total_diff_bytes >= MAX_DIFF_TOTAL_BYTES:
            omitted += 1
            continue
        change: dict[str, Any] = {"path": relative, "checkpoint_id": checkpoint_id}
        try:
            old_text = old.decode("utf-8").splitlines(True)
            new_text = new.decode("utf-8").splitlines(True)
        except UnicodeDecodeError:
            change.update({"binary": True, "diff": "二进制文件已变化，无法显示文本差异。"})
        else:
            diff = "".join(difflib.unified_diff(old_text, new_text, fromfile=f"a/{relative}", tofile=f"b/{relative}"))
            encoded = diff.encode("utf-8")
            truncated = len(encoded) > MAX_DIFF_BYTES
            if truncated:
                diff = encoded[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore") + "\n…差异已截断…\n"
            remaining = MAX_DIFF_TOTAL_BYTES - total_diff_bytes
            diff_bytes = diff.encode("utf-8")
            if len(diff_bytes) > remaining:
                diff = diff_bytes[:remaining].decode("utf-8", errors="ignore") + "\n…本次任务差异总量已截断…\n"
                truncated = True
            total_diff_bytes += len(diff.encode("utf-8"))
            change.update({"binary": False, "diff": diff, "diff_truncated": truncated})
        changes.append(change)
    if omitted:
        changes.append({"path": "…", "checkpoint_id": checkpoint_id, "binary": False, "diff": f"另有 {omitted} 个文件变化未附加差异，请通过检查点审查或恢复。", "diff_truncated": True})
    return changes


def restore_workspace(workspace: Path, checkpoint_root: Path, checkpoint_id: str) -> tuple[str, list[dict[str, Any]]]:
    before = read_workspace(workspace)
    target_files = checkpoint_files(checkpoint_root, checkpoint_id)
    root = workspace.resolve()
    for relative in target_files:
        rel = PurePosixPath(relative)
        if rel.is_absolute() or not rel.parts or ".." in rel.parts:
            raise ValueError("本地检查点包含越界路径")
        target = root / Path(*rel.parts)
        current = root
        for part in rel.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("本地检查点不能通过符号链接写入")
        target = target.resolve()
        if target != root and root not in target.parents:
            raise ValueError("本地检查点包含越界路径")
    safety_checkpoint_id = checkpoint_workspace(root, checkpoint_root)
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.relative_to(root).as_posix() not in target_files:
            path.unlink()
    for relative, content in target_files.items():
        target = root / Path(*PurePosixPath(relative).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    after = read_workspace(root)
    return safety_checkpoint_id, file_changes(before, after, safety_checkpoint_id)

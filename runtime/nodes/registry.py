"""节点凭据与可用节点选择逻辑。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any


HEARTBEAT_TIMEOUT_SECONDS = 45


def new_pairing_code() -> str:
    return secrets.token_urlsafe(24)


def new_node_token() -> str:
    return secrets.token_urlsafe(48)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, stored_hash: str) -> bool:
    return hmac.compare_digest(token_hash(token), stored_hash)


def is_fresh(updated_at: str, now: datetime | None = None) -> bool:
    current = now or datetime.now(timezone.utc)
    try:
        last_seen = datetime.fromisoformat(updated_at)
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        return (current - last_seen).total_seconds() <= HEARTBEAT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        return False


def choose_node(rows: list[Any], preference: str, required: list[str]) -> Any | None:
    choices = []
    for row in rows:
        if preference != "auto" and row["kind"] != preference:
            continue
        metadata = row["decoded_metadata"]
        if not all(capability in metadata.get("capabilities", []) for capability in required):
            continue
        if row["status"] != "online":
            continue
        choices.append(row)
    if not choices:
        return None
    if preference in ("local", "cloud"):
        choices.sort(key=lambda item: (item["kind"] != preference, -item["decoded_metadata"].get("cpu", 0), -item["decoded_metadata"].get("memory_mb", 0)))
    else:
        choices.sort(key=lambda item: (-item["decoded_metadata"].get("cpu", 0), -item["decoded_metadata"].get("memory_mb", 0)))
    return choices[0]

"""GitHub 绑定与轻量 API 封装。

只使用 Personal Access Token 调 GitHub REST API，状态保存到本机 0600 文件，
不写入数据库、日志或模型上下文。供内置 GitHub 插件调用仓库、Issue 和
GitHub Codespaces（免费云电脑）能力。
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx


API_BASE = "https://api.github.com"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GitHubError(RuntimeError):
    """GitHub API 或绑定配置错误。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "OPA-GitHub-Plugin/1.0",
    }


def load_config(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not str(data.get("token") or "").strip():
        return None
    return data


def save_config(path: Path, config: dict[str, Any]) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def clear_config(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def public_status(config: dict[str, Any] | None) -> dict[str, Any]:
    if not config:
        return {"connected": False, "login": "", "name": "", "avatar_url": "", "default_repo": "", "connected_at": ""}
    return {
        "connected": True,
        "login": str(config.get("login") or ""),
        "name": str(config.get("name") or ""),
        "avatar_url": str(config.get("avatar_url") or ""),
        "default_repo": str(config.get("default_repo") or ""),
        "connected_at": str(config.get("connected_at") or ""),
    }


def _request(config: dict[str, Any], method: str, path: str, *, params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> Any:
    token = str(config.get("token") or "").strip()
    if not token:
        raise GitHubError("还没有绑定 GitHub，请先在 设置 → 插件 中填写 GitHub Token。")
    url = f"{API_BASE}{path}"
    try:
        with httpx.Client(timeout=25, headers=_headers(token)) as client:
            response = client.request(method, url, params=params, json=json_body)
    except httpx.HTTPError as exc:
        raise GitHubError(f"连接 GitHub 失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        try:
            payload = response.json()
            message = str(payload.get("message") or "").strip()
        except ValueError:
            message = ""
        hint = ""
        if response.status_code == 401:
            hint = "（Token 无效或已过期）"
        elif response.status_code == 403:
            hint = "（权限不足或触发限流；Codespaces 需要 token 带 codespace 权限）"
        raise GitHubError(f"GitHub API 错误（HTTP {response.status_code}）{hint}：{message or '请求失败'}")
    if response.status_code == 204 or not response.content:
        return {}
    try:
        return response.json()
    except ValueError as exc:
        raise GitHubError("GitHub 返回了无法解析的数据") from exc


def normalize_repo(value: str) -> str:
    raw = value.strip().strip("/")
    if raw.endswith(".git"):
        raw = raw[:-4]
    if raw and not REPO_RE.fullmatch(raw):
        raise GitHubError("仓库格式应为 owner/repo，例如 zzy35150310/unlimited-brawl")
    return raw


def resolve_repo(config: dict[str, Any], repo: str | None = None) -> str:
    value = normalize_repo(str(repo or "")) or normalize_repo(str(config.get("default_repo") or ""))
    if not value:
        raise GitHubError("还没有默认仓库；请传入 repo（owner/repo），或在 GitHub 绑定里设置默认仓库。")
    return value


def connect(path: Path, token: str, default_repo: str = "") -> dict[str, Any]:
    token = str(token or "").strip()
    if not token:
        raise GitHubError("请填写 GitHub Personal Access Token")
    if len(token) > 500 or any(ch.isspace() for ch in token):
        raise GitHubError("GitHub Token 格式不正确")
    repo = normalize_repo(str(default_repo or ""))
    probe = {"token": token}
    user = _request(probe, "GET", "/user")
    login = str(user.get("login") or "").strip()
    if not login:
        raise GitHubError("GitHub 没有返回账号信息")
    config = {
        "token": token,
        "login": login,
        "name": str(user.get("name") or ""),
        "avatar_url": str(user.get("avatar_url") or ""),
        "default_repo": repo,
        "connected_at": _now(),
    }
    save_config(path, config)
    return public_status(config)


def _trim_codespace(item: dict[str, Any]) -> dict[str, Any]:
    repo = item.get("repository") if isinstance(item.get("repository"), dict) else {}
    machine = item.get("machine") if isinstance(item.get("machine"), dict) else {}
    return {
        "name": item.get("name"),
        "state": item.get("state"),
        "repository": repo.get("full_name"),
        "web_url": item.get("web_url") or item.get("html_url"),
        "machine": machine.get("display_name") or machine.get("name"),
        "last_used_at": item.get("last_used_at"),
        "created_at": item.get("created_at"),
    }


def run_action(config: dict[str, Any], action: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    if action == "list_repos":
        rows = _request(config, "GET", "/user/repos", params={"sort": "updated", "per_page": 15, "affiliation": "owner,collaborator,organization_member"})
        return {"repos": [{"full_name": r.get("full_name"), "private": bool(r.get("private")), "description": r.get("description"), "html_url": r.get("html_url"), "updated_at": r.get("updated_at")} for r in rows if isinstance(r, dict)]}
    if action == "list_codespaces":
        data = _request(config, "GET", "/user/codespaces", params={"per_page": 20})
        rows = data.get("codespaces") if isinstance(data, dict) else []
        return {"codespaces": [_trim_codespace(x) for x in rows or [] if isinstance(x, dict)]}
    if action in {"start_codespace", "stop_codespace"}:
        code_name = str(args.get("name") or "").strip()
        if not code_name:
            raise GitHubError("启动/停止 Codespace 需要 name")
        suffix = "start" if action == "start_codespace" else "stop"
        data = _request(config, "POST", f"/user/codespaces/{quote(code_name, safe='')}/{suffix}")
        return {"codespace": _trim_codespace(data if isinstance(data, dict) else {}) or {"name": code_name}}
    repo = resolve_repo(config, str(args.get("repo") or ""))
    owner, name = repo.split("/", 1)
    if action == "repo_info":
        r = _request(config, "GET", f"/repos/{owner}/{name}")
        return {"full_name": r.get("full_name"), "private": bool(r.get("private")), "description": r.get("description"), "default_branch": r.get("default_branch"), "html_url": r.get("html_url"), "stars": r.get("stargazers_count"), "open_issues": r.get("open_issues_count"), "pushed_at": r.get("pushed_at")}
    if action == "list_issues":
        rows = _request(config, "GET", f"/repos/{owner}/{name}/issues", params={"state": "open", "per_page": 10})
        issues = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or r.get("pull_request"):
                continue
            issues.append({"number": r.get("number"), "title": r.get("title"), "state": r.get("state"), "html_url": r.get("html_url"), "user": (r.get("user") or {}).get("login")})
        return {"repo": repo, "issues": issues}
    if action == "create_issue":
        title = str(args.get("title") or "").strip()
        if not title:
            raise GitHubError("创建 Issue 需要 title")
        r = _request(config, "POST", f"/repos/{owner}/{name}/issues", json_body={"title": title[:256], "body": str(args.get("body") or "")[:10000]})
        return {"number": r.get("number"), "title": r.get("title"), "state": r.get("state"), "html_url": r.get("html_url")}
    if action == "create_codespace":
        repo_data = _request(config, "GET", f"/repos/{owner}/{name}")
        repo_id = repo_data.get("id")
        if not repo_id:
            raise GitHubError("无法读取仓库 ID，不能创建 Codespace")
        data = _request(config, "POST", "/user/codespaces", json_body={"repository_id": repo_id})
        return {"codespace": _trim_codespace(data if isinstance(data, dict) else {})}
    raise GitHubError(f"不支持的 GitHub 操作：{action}")

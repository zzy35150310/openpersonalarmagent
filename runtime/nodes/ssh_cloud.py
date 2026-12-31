"""OPA 云服务器（SSH）连接：从本机主动连接云主机执行任务，不需要云端反向连回本机。

支持 Serv00 这类只提供 SSH + 普通用户权限的免费虚拟主机：只需要用户名、密码
（或私钥），不依赖 Docker，也不要求公网能访问 OPA。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 32000
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-:\[\]]{0,253}$")
USER_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
REMOTE_DIR_RE = re.compile(r"^[A-Za-z0-9._~/@+\- ]{1,200}$")


class CloudSSHError(RuntimeError):
    """云服务器连接或命令执行失败（带面向用户的中文说明）。"""


def _friendly_ssh_error(stderr: str) -> str:
    text = (stderr or "").strip()
    lowered = text.lower()
    if "permission denied" in lowered or "authentication failed" in lowered:
        return "用户名或密码不正确（服务器返回 Permission denied）"
    if "connection refused" in lowered:
        return "服务器拒绝连接，请检查地址和 SSH 端口"
    if "could not resolve hostname" in lowered or "name or service not known" in lowered:
        return "找不到这个服务器地址，请检查域名是否填对"
    if "operation timed out" in lowered or "connection timed out" in lowered or "timed out" in lowered:
        return "连接超时，请检查网络、服务器地址或端口"
    if "no route to host" in lowered or "network is unreachable" in lowered:
        return "网络不可达，请检查本机网络连接"
    if "host key verification failed" in lowered:
        return "服务器主机密钥校验失败，请先断开云服务器再重新连接"
    if "too many authentication failures" in lowered:
        return "认证尝试次数过多，请检查密码或私钥是否正确"
    last_line = next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")
    return f"SSH 连接失败：{last_line[:180]}" if last_line else "SSH 连接失败，请检查连接信息"


def validate_connection(host: str, port: int, username: str, password: str | None, private_key: str | None, remote_dir: str | None) -> dict[str, Any]:
    host = (host or "").strip()
    username = (username or "").strip()
    remote_dir = (remote_dir or "").strip() or "~/opa-cloud"
    if not HOST_RE.match(host):
        raise CloudSSHError("服务器地址格式不正确，应类似 s1.serv00.com 或 203.0.113.10")
    if not isinstance(port, int) or port < 1 or port > 65535:
        raise CloudSSHError("SSH 端口应在 1 到 65535 之间，默认是 22")
    if not USER_RE.match(username):
        raise CloudSSHError("用户名格式不正确，只能包含字母、数字、点、下划线和短横线")
    if password:
        if len(password) > 300:
            raise CloudSSHError("密码过长")
    elif private_key:
        if "BEGIN" not in private_key or "PRIVATE KEY" not in private_key or len(private_key) > 20000:
            raise CloudSSHError("私钥格式不正确，请粘贴完整的 PEM/OpenSSH 私钥")
    else:
        raise CloudSSHError("请填写服务器密码，或粘贴 SSH 私钥")
    if not REMOTE_DIR_RE.match(remote_dir) or ".." in remote_dir:
        raise CloudSSHError("远程工作目录只能是普通路径（例如 ~/opa-cloud），不能包含 .. 或特殊符号")
    return {"host": host, "port": port, "username": username, "password": password or "", "private_key": private_key or "", "remote_dir": remote_dir}


def load_config(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict) or not raw.get("host") or not raw.get("username"):
        return None
    return raw


def save_config(path: Path, config: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(config, stream, ensure_ascii=False, indent=2)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def delete_config(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def public_status(config: dict[str, Any] | None, connected: bool | None = None, error: str = "") -> dict[str, Any]:
    if not config:
        return {
            "configured": False,
            "connected": False,
            "host": "",
            "port": 22,
            "username": "",
            "remote_dir": "",
            "hostname": "",
            "os": "",
            "has_python": False,
            "has_docker": False,
            "checked_at": "",
            "deploy": {},
            "message": "还没有连接云服务器",
        }
    return {
        "configured": True,
        "connected": bool(config.get("connected")) if connected is None else connected,
        "host": config.get("host", ""),
        "port": int(config.get("port", 22) or 22),
        "username": config.get("username", ""),
        "remote_dir": config.get("remote_dir", "~/opa-cloud"),
        "hostname": config.get("hostname", ""),
        "os": config.get("os", ""),
        "has_python": bool(config.get("has_python")),
        "has_docker": bool(config.get("has_docker")),
        "checked_at": config.get("checked_at", ""),
        "deploy": dict(config.get("deploy") or {}),
        "message": error or (f"已连接 {config.get('host')}（{config.get('hostname') or config.get('os') or '云服务器'}）" if config.get("connected") else "云服务器上次连接失败，请检查后重试"),
    }


def _askpass_env(password: str) -> tuple[str, dict[str, str]]:
    directory = tempfile.mkdtemp(prefix="opa-ssh-")
    askpass = Path(directory) / "askpass.sh"
    askpass.write_text("#!/bin/sh\nprintf '%s\\n' \"$OPA_SSH_PASSWORD\"\n", encoding="utf-8")
    askpass.chmod(0o700)
    env = os.environ.copy()
    env.update({
        "SSH_ASKPASS": str(askpass),
        "SSH_ASKPASS_REQUIRE": "force",
        "DISPLAY": env.get("DISPLAY") or ":0",
        "OPA_SSH_PASSWORD": password,
    })
    return directory, env


def _ssh_argv(config: dict[str, Any], known_hosts: Path, key_file: Path | None) -> list[str]:
    argv = [
        "ssh",
        "-T",
        "-p", str(int(config.get("port", 22) or 22)),
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-o", "NumberOfPasswordPrompts=1",
        "-o", "LogLevel=ERROR",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=2",
    ]
    if key_file is not None:
        argv += ["-i", str(key_file), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "PreferredAuthentications=publickey"]
    else:
        argv += ["-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive"]
    argv.append(f"{config['username']}@{config['host']}")
    return argv


def run_ssh(config: dict[str, Any], command: str, timeout: float = 45, state_dir: Path | None = None, stdin_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """执行远程命令。返回 CompletedProcess（退出码 255 视为 SSH 连接/认证错误并抛出中文异常）。"""
    if shutil.which("ssh") is None:
        raise CloudSSHError("本机找不到 ssh 命令，无法连接云服务器")
    state_dir = state_dir or Path.home() / ".config" / "opaa"
    state_dir.mkdir(parents=True, exist_ok=True)
    known_hosts = state_dir / "known_hosts"
    askpass_dir: str | None = None
    key_dir: str | None = None
    key_file: Path | None = None
    env = os.environ.copy()
    try:
        private_key = str(config.get("private_key") or "")
        if private_key:
            key_dir = tempfile.mkdtemp(prefix="opa-ssh-key-")
            key_file = Path(key_dir) / "id_key"
            key_file.write_text(private_key if private_key.endswith("\n") else private_key + "\n", encoding="utf-8")
            key_file.chmod(0o600)
        else:
            askpass_dir, env = _askpass_env(str(config.get("password") or ""))
        argv = _ssh_argv(config, known_hosts, key_file) + [command]
        try:
            if stdin_bytes is None:
                proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=env)
            else:
                proc = subprocess.run(argv, input=stdin_bytes, capture_output=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as exc:
            raise CloudSSHError("云服务器响应超时，请检查服务器是否在线或稍后再试") from exc
        except OSError as exc:
            raise CloudSSHError(f"无法启动 SSH 连接：{exc}") from exc
        if proc.returncode == 255:
            stderr = proc.stderr.decode("utf-8", "replace")
            raise CloudSSHError(_friendly_ssh_error(stderr))
        return proc
    finally:
        if askpass_dir:
            shutil.rmtree(askpass_dir, ignore_errors=True)
        if key_dir:
            shutil.rmtree(key_dir, ignore_errors=True)


def remote_path_expr(path: str | None) -> str:
    """把远程路径转成 shell 安全表达式；~ 和 ~/xxx 必须展开成 $HOME 才能在 SSH 非交互 shell 里生效。"""
    text = str(path or "").strip()
    if text == "~":
        return '"$HOME"'
    if text.startswith("~/"):
        return '"$HOME"/' + shlex.quote(text[2:])
    return shlex.quote(text)


def probe(config: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    """连接云服务器并读取环境信息，确认可正常执行命令。"""
    remote_dir = str(config.get("remote_dir") or "~/opa-cloud")
    quoted_dir = remote_path_expr(remote_dir)
    script = (
        "echo OPA_CLOUD_OK; "
        "uname -n 2>/dev/null || hostname 2>/dev/null || echo unknown; "
        "uname -sr 2>/dev/null || uname -a; "
        "printf 'HOME=%s\\n' \"$HOME\"; "
        "printf 'PYTHON=%s\\n' \"$(command -v python3 2>/dev/null || true)\"; "
        "printf 'DOCKER=%s\\n' \"$(command -v docker 2>/dev/null || true)\"; "
        f"mkdir -p {quoted_dir} 2>/dev/null && printf 'DIR_OK=%s\\n' \"$HOME\"/{shlex.quote(remote_dir[2:]) if remote_dir.startswith('~/') else quoted_dir} || echo DIR_FAIL"
    )
    proc = run_ssh(config, script, timeout=30, state_dir=state_dir)
    stdout = proc.stdout.decode("utf-8", "replace")
    if "OPA_CLOUD_OK" not in stdout:
        raise CloudSSHError("云服务器返回了异常内容，无法确认连接成功")
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    info: dict[str, Any] = {"hostname": "", "os": "", "home": "", "has_python": False, "has_docker": False, "dir_ok": False}
    plain = []
    for line in lines:
        if line.startswith("HOME="):
            info["home"] = line[5:]
        elif line.startswith("PYTHON="):
            info["has_python"] = bool(line[7:])
        elif line.startswith("DOCKER="):
            info["has_docker"] = bool(line[7:])
        elif line.startswith("DIR_OK="):
            info["dir_ok"] = True
        elif line.startswith("DIR_FAIL"):
            info["dir_ok"] = False
        elif line != "OPA_CLOUD_OK":
            plain.append(line)
    if plain:
        info["hostname"] = plain[0]
    if len(plain) > 1:
        info["os"] = plain[1]
    if not info["dir_ok"]:
        raise CloudSSHError("已连接云服务器，但无法创建远程工作目录，请检查目录权限或换一个可写目录（例如 ~/opa-cloud）")
    return info


def execute_command(config: dict[str, Any], command: str, timeout: float = 60, state_dir: Path | None = None) -> dict[str, Any]:
    command = str(command or "").strip()
    if not command:
        raise CloudSSHError("命令不能为空")
    remote_dir = str(config.get("remote_dir") or "~/opa-cloud")
    script = f"cd {remote_path_expr(remote_dir)} 2>/dev/null || cd \"$HOME\"; {command}"
    proc = run_ssh(config, script, timeout=max(5.0, min(float(timeout or 60), 300.0)), state_dir=state_dir)
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    return {
        "exit_code": proc.returncode,
        "stdout": stdout[:MAX_OUTPUT_CHARS] + ("\n…（输出过长，已截断）" if len(stdout) > MAX_OUTPUT_CHARS else ""),
        "stderr": stderr[:MAX_OUTPUT_CHARS] + ("\n…（输出过长，已截断）" if len(stderr) > MAX_OUTPUT_CHARS else ""),
    }


def upload_bytes(config: dict[str, Any], remote_path: str, data: bytes, state_dir: Path | None = None, timeout: float = 60) -> dict[str, Any]:
    remote_path = str(remote_path or "").strip()
    if not remote_path or ".." in remote_path or any(ch in remote_path for ch in "\r\n\0"):
        raise CloudSSHError("远程路径不安全：只允许普通目录与文件名，不能包含 .. 或特殊字符")
    quoted = remote_path_expr(remote_path)
    script = f"mkdir -p \"$(dirname {quoted})\" && cat > {quoted} && echo OPA_UPLOAD_OK"
    proc = run_ssh(config, script, timeout=timeout, state_dir=state_dir, stdin_bytes=data)
    if b"OPA_UPLOAD_OK" not in proc.stdout:
        raise CloudSSHError("上传到云服务器失败")
    return {"path": remote_path, "bytes": len(data), "status": "uploaded"}

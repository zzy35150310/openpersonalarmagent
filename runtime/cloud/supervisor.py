"""OPA 云端单实例监督进程：崩溃拉起、心跳和优雅停止。"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CloudSupervisor:
    def __init__(self, config_path: Path, worker_script: Path | None = None) -> None:
        self.config_path = config_path.resolve()
        self.base_dir = self.config_path.parent
        self.worker_script = worker_script or Path(__file__).resolve().with_name("agent_daemon.py")
        self.state_dir = self.base_dir / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.stop_path = self.base_dir / "STOP"
        self.pid_path = self.base_dir / "supervisor.pid"
        self.worker_pid_path = self.base_dir / "worker.pid"
        self.status_path = self.state_dir / "supervisor.status.json"
        self.lock_path = self.state_dir / "supervisor.lock"
        self.child: subprocess.Popen[bytes] | None = None
        self.running = True
        self.started_at = utc_now()
        self.restart_count = 0
        self.last_exit_code: int | None = None

    def write_status(self, state: str, **extra: Any) -> None:
        payload = {
            "state": state,
            "supervisor_online": self.running,
            "supervisor_pid": os.getpid(),
            "worker_pid": self.child.pid if self.child and self.child.poll() is None else "",
            "started_at": self.started_at,
            "heartbeat_at": utc_now(),
            "restart_count": self.restart_count,
            "last_exit_code": self.last_exit_code,
            **extra,
        }
        target = self.status_path.with_suffix(".tmp")
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        target.replace(self.status_path)

    def spawn_worker(self) -> None:
        environment = os.environ.copy()
        environment["PYTHONUNBUFFERED"] = "1"
        with (self.base_dir / "worker.log").open("ab", buffering=0) as log:
            self.child = subprocess.Popen(
                [sys.executable, str(self.worker_script), "--config", str(self.config_path)],
                cwd=str(self.base_dir),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=environment,
            )
        self.worker_pid_path.write_text(str(self.child.pid), encoding="ascii")

    def terminate_worker(self) -> None:
        child = self.child
        if not child or child.poll() is not None:
            return
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                child.kill()
            child.wait(timeout=3)

    def request_stop(self, *_args: Any) -> None:
        self.running = False

    def run(self) -> int:
        with self.lock_path.open("a+") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("OPA cloud supervisor is already running", flush=True)
                return 0
            self.pid_path.write_text(str(os.getpid()), encoding="ascii")
            signal.signal(signal.SIGTERM, self.request_stop)
            signal.signal(signal.SIGINT, self.request_stop)
            try:
                while self.running and not self.stop_path.exists():
                    self.spawn_worker()
                    self.write_status("running")
                    last_heartbeat = 0.0
                    while self.running and self.child and self.child.poll() is None and not self.stop_path.exists():
                        if time.monotonic() - last_heartbeat >= 10:
                            self.write_status("running")
                            last_heartbeat = time.monotonic()
                        time.sleep(1)
                    if not self.running or self.stop_path.exists():
                        self.terminate_worker()
                        break
                    self.last_exit_code = self.child.returncode if self.child else -1
                    self.restart_count += 1
                    delay = min(60, 2 ** min(self.restart_count, 5))
                    self.write_status("restarting", restart_delay_seconds=delay)
                    for _ in range(delay):
                        if not self.running or self.stop_path.exists():
                            break
                        time.sleep(1)
                self.terminate_worker()
                self.running = False
                self.write_status("stopped", supervisor_online=False, worker_pid="")
                return 0
            finally:
                try:
                    if self.pid_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                        self.pid_path.unlink(missing_ok=True)
                except OSError:
                    pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--worker-script", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    return CloudSupervisor(args.config, args.worker_script).run()


if __name__ == "__main__":
    raise SystemExit(main())

"""PyInstaller 打包入口：默认启动 OPAA 控制面，`node` 子命令启动本地节点连接器。"""

from __future__ import annotations

import multiprocessing
import os
import sys


def main() -> None:
    multiprocessing.freeze_support()
    args = sys.argv[1:]
    if args and args[0] == "node":
        from runtime.nodes import connector

        sys.argv = [f"{sys.argv[0]} node", *args[1:]]
        connector.main()
        return

    import uvicorn

    from apps.server.opaa.main import app

    host = os.getenv("OPAA_HOST", "127.0.0.1")
    port = int(os.getenv("OPAA_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level=os.getenv("OPAA_LOG_LEVEL", "info"), timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()

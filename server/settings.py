"""中心服务端运行时配置。

所有持久化文件默认存放在 D:/FreefallRemote/data 下，支持通过环境变量覆盖，
便于后续直接容器化部署到云服务器。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class ServerSettings:
    """服务端强类型运行配置。"""

    host: str
    port: int
    data_dir: Path
    db_path: Path
    master_key_path: Path
    web_dist_dir: Path
    token_ttl_seconds: int
    pairing_ttl_seconds: int
    heartbeat_timeout_seconds: int
    login_max_attempts: int
    login_lock_seconds: int


def load_settings() -> ServerSettings:
    """从环境变量加载配置并确保数据目录已就绪。"""
    data_dir = Path(os.environ.get("FFR_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return ServerSettings(
        host=os.environ.get("FFR_HOST", "0.0.0.0"),
        port=int(os.environ.get("FFR_PORT", "18765")),
        data_dir=data_dir,
        db_path=data_dir / "freefall_remote.sqlite3",
        master_key_path=data_dir / ".master.key",
        web_dist_dir=(PROJECT_ROOT / "web" / "dist").resolve(),
        token_ttl_seconds=int(os.environ.get("FFR_TOKEN_TTL", str(7 * 24 * 3600))),
        pairing_ttl_seconds=300,
        heartbeat_timeout_seconds=45,
        login_max_attempts=8,
        login_lock_seconds=300,
    )

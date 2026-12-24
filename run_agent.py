"""Freefall Remote 电脑端 Agent 独立启动入口。

解决 D:/Freefall/brain/python 嵌入式 Python（含 ._pth 文件）忽略当前目录与
PYTHONPATH 导致 `-m agent.main` 报 ModuleNotFoundError 的问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agent.main import main

if __name__ == "__main__":
    raise SystemExit(main())

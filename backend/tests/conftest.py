"""pytest 全局夹具：在导入 app 之前把数据仓库指到独立临时库，避免污染默认 runtime。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="crew-lock-pytest-"))
os.environ.setdefault("WORKBENCH_DB", str(_TMP_DIR / "workbench.sqlite3"))

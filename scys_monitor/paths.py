"""项目内统一路径定义。"""

from __future__ import annotations

from pathlib import Path

# scys_monitor/paths.py -> scys_monitor -> 项目根目录
ROOT = Path(__file__).resolve().parent.parent

CONFIG_FILE = ROOT / "config.json"
CONFIG_EXAMPLE = ROOT / "config.example.json"

DATA_DIR = ROOT / "data"
SEEN_FILE = DATA_DIR / "seen.json"

LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "monitor.log"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

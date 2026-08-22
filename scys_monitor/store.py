"""本地「已见过的聚会」记录与「每日推送额度」记录。

存储为 data/*.json，写入采用「先写临时文件再替换」，避免中途断电损坏。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List

from .paths import ROOT, SEEN_FILE, ensure_dirs


class DailyQuota:
    """每日推送额度（跨进程共享，供「早报」和「实时推送」共同消耗）。

    存储为 data/push_quota.json：{"date": "2026-08-11", "count": 0}。
    本地日期变化时自动清零，因此每天 0 点后额度重置。
    """

    def __init__(self, path=None):
        self.path = path or (ROOT / "data" / "push_quota.json")
        self.data: Dict[str, Any] = {"date": "", "count": 0}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict):
                    self.data = {
                        "date": str(raw.get("date", "")),
                        "count": int(raw.get("count", 0) or 0),
                    }
            except (json.JSONDecodeError, OSError, ValueError):
                self.data = {"date": "", "count": 0}

    def save(self) -> None:
        ensure_dirs()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
        tmp.replace(self.path)

    @staticmethod
    def _today() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _ensure_today(self) -> None:
        today = self._today()
        if self.data.get("date") != today:
            self.data = {"date": today, "count": 0}

    def used(self) -> int:
        self._ensure_today()
        return int(self.data.get("count", 0) or 0)

    def remaining(self, max_per_day: int) -> int:
        return max(0, int(max_per_day) - self.used())

    def can_push(self, max_per_day: int, n: int = 1) -> bool:
        return self.remaining(max_per_day) >= n

    def record(self, n: int = 1) -> None:
        self._ensure_today()
        self.data["count"] = self.used() + max(0, int(n))
        self.save()

SCHEMA_VERSION = 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class SeenStore:
    def __init__(self, path=None):
        self.path = path or SEEN_FILE
        self.data: Dict[str, Any] = {"version": SCHEMA_VERSION, "seen": {}}
        self.load()

    # ---------- 读写 ----------
    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (json.JSONDecodeError, OSError):
            # 记录损坏时不阻塞主流程，备份后重建
            backup = self.path.with_suffix(".corrupt.json")
            try:
                self.path.replace(backup)
            except OSError:
                pass
            return
        if isinstance(raw, dict) and isinstance(raw.get("seen"), dict):
            self.data = {"version": raw.get("version", SCHEMA_VERSION), "seen": raw["seen"]}
        elif isinstance(raw, list):  # 兼容极简格式：["123", "456"]
            self.data = {"version": SCHEMA_VERSION, "seen": {str(i): {} for i in raw}}

    def save(self) -> None:
        ensure_dirs()
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
        tmp.replace(self.path)

    # ---------- 业务 ----------
    @property
    def seen(self) -> Dict[str, Any]:
        return self.data["seen"]

    def is_empty(self) -> bool:
        return not self.seen

    def has(self, meeting_id: str) -> bool:
        return str(meeting_id) in self.seen

    def mark(self, meeting: Dict[str, Any], pushed: bool) -> None:
        mid = str(meeting["id"])
        record = self.seen.get(mid, {})
        record.setdefault("first_seen", _now_iso())
        record["name"] = meeting.get("name", "")
        record["start_ts"] = meeting.get("start_ts", 0)
        if pushed:
            record["pushed_at"] = _now_iso()
        self.seen[mid] = record

    def mark_many(self, meetings: Iterable[Dict[str, Any]], pushed: bool) -> None:
        for meeting in meetings:
            self.mark(meeting, pushed)

    def forget(self, meeting_ids: Iterable[str]) -> List[str]:
        removed = []
        for mid in meeting_ids:
            if str(mid) in self.seen:
                del self.seen[str(mid)]
                removed.append(str(mid))
        return removed

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = [{"id": k, **v} for k, v in self.seen.items()]
        rows.sort(key=lambda r: r.get("first_seen", ""), reverse=True)
        return rows[:limit]

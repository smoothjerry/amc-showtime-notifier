"""Persistent state: which showtimes we've already seen, and which rules have
already booked. Written atomically so a crash mid-write can't corrupt it."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path


class StateStore:
    def __init__(self, path: Path):
        self.path = path
        self._seen: dict[str, str] = {}  # showtime id -> first-seen ISO timestamp
        self._bookings: dict[str, list[int]] = {}  # rule name -> booked showtime ids
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
        except (json.JSONDecodeError, OSError):
            return
        self._seen = data.get("seen", {})
        self._bookings = data.get("bookings", {})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"seen": self._seen, "bookings": self._bookings}, indent=1)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".state-")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @property
    def is_empty(self) -> bool:
        """True on the very first run, before any showtime has been recorded."""
        return not self._seen

    def is_new(self, showtime_id: int) -> bool:
        return str(showtime_id) not in self._seen

    def mark_seen(self, showtime_id: int, when: datetime | None = None) -> None:
        self._seen[str(showtime_id)] = (when or datetime.now()).isoformat(timespec="seconds")

    def bookings_for(self, rule_name: str) -> list[int]:
        return list(self._bookings.get(rule_name, []))

    def record_booking(self, rule_name: str, showtime_id: int) -> None:
        self._bookings.setdefault(rule_name, []).append(showtime_id)

    def prune(self, older_than_days: int = 45) -> None:
        """Drop seen-entries older than the cutoff so the file doesn't grow forever."""
        cutoff = (date.today() - timedelta(days=older_than_days)).isoformat()
        self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}

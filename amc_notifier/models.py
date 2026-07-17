"""Showtime model and format normalization."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Maps normalized AMC attribute codes to the short format tags used in config
# files. Attribute codes are lowercased and stripped of non-alphanumerics
# before lookup, so "DOLBYCINEMAATAMCPRIME" and "dolbycinema" both hit "dolby".
_FORMAT_TAGS: dict[str, tuple[str, ...]] = {
    "imax": ("imax",),
    "imaxwithlaser": ("imax", "laser"),
    "imax70mm": ("imax", "70mm"),
    "imax3d": ("imax", "3d"),
    "dolbycinema": ("dolby",),
    "dolbycinemaatamcprime": ("dolby",),
    "primeatamc": ("prime",),
    "prime": ("prime",),
    "laseratamc": ("laser",),
    "reald3d": ("3d",),
    "real3d": ("3d",),
    "3d": ("3d",),
    "70mm": ("70mm",),
    "dbox": ("dbox",),
    "bigd": ("bigd",),
}

# Tags that make a showtime "premium"; a showtime with none of these is
# considered "standard".
_PREMIUM_TAGS = {"imax", "dolby", "prime", "laser", "3d", "70mm", "dbox", "bigd"}


def _normalize_code(code: str) -> str:
    return re.sub(r"[^a-z0-9]", "", code.lower())


@dataclass(frozen=True)
class Showtime:
    id: int
    theatre_id: int
    movie_name: str
    movie_id: int | None
    when_local: datetime  # theatre-local wall clock time
    auditorium: str | None
    formats: frozenset[str]  # normalized tags, e.g. {"imax", "laser"}
    is_sold_out: bool
    purchase_url: str | None
    raw: dict[str, Any] = field(compare=False, hash=False, repr=False, default_factory=dict)

    @property
    def date_key(self) -> str:
        return self.when_local.strftime("%Y-%m-%d")

    @property
    def time_str(self) -> str:
        return self.when_local.strftime("%H:%M")

    def format_label(self) -> str:
        if not self.formats:
            return "Standard"
        return "/".join(sorted(t.upper() for t in self.formats))

    def describe(self) -> str:
        parts = [
            self.movie_name,
            self.when_local.strftime("%a %Y-%m-%d %I:%M %p").replace(" 0", " "),
            self.format_label(),
        ]
        if self.auditorium:
            parts.append(f"aud {self.auditorium}")
        return " | ".join(parts)

    @classmethod
    def from_api(cls, record: dict[str, Any], theatre_id: int) -> Showtime | None:
        """Build a Showtime from a v2 API record. Returns None if the record
        is missing the fields we need to identify it."""
        st_id = record.get("id")
        when_raw = record.get("showDateTimeLocal") or ""
        if st_id is None or not when_raw:
            return None
        try:
            when_local = datetime.fromisoformat(when_raw.split(".")[0])
        except ValueError:
            return None

        tags: set[str] = set()
        for attr in record.get("attributes") or []:
            code = attr.get("code") if isinstance(attr, dict) else str(attr)
            if code:
                tags.update(_FORMAT_TAGS.get(_normalize_code(code), ()))
        premium = record.get("premiumFormat")
        if premium:
            tags.update(_FORMAT_TAGS.get(_normalize_code(str(premium)), ()))

        media = record.get("media") or {}
        purchase_url = (
            record.get("purchaseUrl")
            or record.get("wtsUrl")
            or (media.get("purchaseUrl") if isinstance(media, dict) else None)
        )

        return cls(
            id=int(st_id),
            theatre_id=theatre_id,
            movie_name=record.get("movieName") or "Unknown",
            movie_id=record.get("movieId"),
            when_local=when_local,
            auditorium=str(record["auditorium"]) if record.get("auditorium") is not None else None,
            formats=frozenset(tags),
            is_sold_out=bool(record.get("isSoldOut", False)),
            purchase_url=purchase_url,
            raw=record,
        )

    def is_standard(self) -> bool:
        return not (self.formats & _PREMIUM_TAGS)

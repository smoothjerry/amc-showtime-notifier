"""YAML config loading and validation.

Secrets (API key, notification tokens) come from environment variables so the
config file can be committed or shared safely. Everything else lives in
config.yaml — see config.example.yaml for a documented template.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Any

import yaml

DEFAULT_HOME = Path(os.environ.get("AMC_NOTIFIER_HOME", Path.home() / ".amc-notifier"))

BOOK_MODES = ("off", "confirm", "full")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Theatre:
    id: int
    name: str


@dataclass(frozen=True)
class TicketOrder:
    alist: int = 1
    adult: int = 0
    child: int = 0
    senior: int = 0

    @property
    def total(self) -> int:
        return self.alist + self.adult + self.child + self.senior


@dataclass(frozen=True)
class SeatPreference:
    # Fraction of the way from the front row (0.0) to the back row (1.0)
    # where you'd ideally sit.
    row_target: float = 0.65
    # Never sit in the first N rows even if that's all that fits the target.
    avoid_front_rows: int = 2
    # Require the whole party in one adjacent run. When False, falls back to
    # best-effort split across rows if no adjacent block exists.
    adjacent: bool = True


@dataclass(frozen=True)
class WatchRule:
    name: str
    movie: str  # substring (case-insensitive) or /regex/
    theatre_ids: frozenset[int] = frozenset()  # empty = all configured theatres
    formats: frozenset[str] = frozenset()  # empty = any; "standard" = non-premium only
    date_from: date | None = None
    date_to: date | None = None
    days: frozenset[int] = frozenset()  # 0=Mon .. 6=Sun; empty = any day
    time_after: time | None = None
    time_before: time | None = None
    tickets: TicketOrder = field(default_factory=TicketOrder)
    seats: SeatPreference = field(default_factory=SeatPreference)
    book: str = "off"  # off | confirm | full
    max_bookings: int = 1  # stop auto-booking for this rule after N successes

    _movie_re: re.Pattern | None = field(default=None, compare=False, repr=False)

    def movie_matches(self, title: str) -> bool:
        pattern = self.movie
        if pattern.startswith("/") and pattern.endswith("/") and len(pattern) > 2:
            return re.search(pattern[1:-1], title, re.IGNORECASE) is not None
        return pattern.lower() in title.lower()


@dataclass(frozen=True)
class BurstWindow:
    days: frozenset[int]  # 0=Mon .. 6=Sun; empty = every day
    start: time
    end: time
    interval: float  # seconds between polls inside the window

    def contains(self, now_day: int, now_time: time) -> bool:
        if self.days and now_day not in self.days:
            return False
        return self.start <= now_time <= self.end


@dataclass(frozen=True)
class PollConfig:
    interval: float = 300.0  # seconds, outside burst windows
    burst_windows: tuple[BurstWindow, ...] = ()
    concurrency: int = 8  # parallel theatre/date fetches
    days_ahead: int = 14


@dataclass(frozen=True)
class BrowserConfig:
    profile_dir: Path = DEFAULT_HOME / "profile"
    headless: bool = False  # headed is far less likely to trip bot detection
    # In confirm mode, how long to hold seats waiting for your go-ahead
    # before abandoning the checkout.
    confirm_timeout: float = 480.0
    # Keep a logged-in browser warm during burst windows so booking starts
    # instantly on detection.
    prewarm: bool = True


@dataclass(frozen=True)
class NotifyConfig:
    methods: tuple[str, ...] = ("stdout",)  # stdout | pushover | telegram | email


@dataclass(frozen=True)
class Config:
    vendor_key: str
    theatres: tuple[Theatre, ...]
    watches: tuple[WatchRule, ...]
    poll: PollConfig
    browser: BrowserConfig
    notify: NotifyConfig
    state_file: Path
    notify_unmatched: bool = False  # also send a digest of new showtimes no rule matched

    def theatre(self, theatre_id: int) -> Theatre | None:
        return next((t for t in self.theatres if t.id == theatre_id), None)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _parse_days(value: Any, context: str) -> frozenset[int]:
    if not value:
        return frozenset()
    full_names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    result = set()
    for d in value:
        key = str(d).lower()
        if key in WEEKDAYS:
            result.add(WEEKDAYS.index(key))
        elif key in full_names:
            result.add(full_names.index(key))
        else:
            raise ConfigError(f"{context}: unknown day {d!r} (use mon..sun)")
    return frozenset(result)


def _parse_time(value: Any, context: str) -> time | None:
    if value is None:
        return None
    try:
        return time.fromisoformat(str(value))
    except ValueError as e:
        raise ConfigError(f"{context}: bad time {value!r} (use HH:MM)") from e


def _parse_date(value: Any, context: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as e:
        raise ConfigError(f"{context}: bad date {value!r} (use YYYY-MM-DD)") from e


def _parse_watch(raw: dict[str, Any], theatre_ids: set[int]) -> WatchRule:
    name = raw.get("name") or raw.get("movie") or "unnamed"
    ctx = f"watch {name!r}"
    if not raw.get("movie"):
        raise ConfigError(f"{ctx}: 'movie' is required")

    rule_theatres = frozenset(int(t) for t in raw.get("theatres") or [])
    unknown = rule_theatres - theatre_ids
    if unknown:
        raise ConfigError(f"{ctx}: theatres {sorted(unknown)} are not in the top-level theatres list")

    dates = raw.get("dates") or {}
    tickets_raw = raw.get("tickets") or {}
    seats_raw = raw.get("seats") or {}
    book_raw = raw.get("book", "off")
    # YAML 1.1 parses a bare `off` as boolean False; map it back.
    book = "off" if book_raw is False else str(book_raw).lower()
    if book not in BOOK_MODES:
        raise ConfigError(f"{ctx}: book must be one of {BOOK_MODES}")

    tickets = TicketOrder(
        alist=int(tickets_raw.get("alist", 1)),
        adult=int(tickets_raw.get("adult", 0)),
        child=int(tickets_raw.get("child", 0)),
        senior=int(tickets_raw.get("senior", 0)),
    )
    if tickets.total < 1:
        raise ConfigError(f"{ctx}: at least one ticket required")
    if book != "off" and tickets.alist > 1:
        raise ConfigError(f"{ctx}: an A-List account can reserve only 1 A-List seat per showing")

    return WatchRule(
        name=str(name),
        movie=str(raw["movie"]),
        theatre_ids=rule_theatres,
        formats=frozenset(str(f).lower() for f in raw.get("formats") or []),
        date_from=_parse_date(dates.get("from"), ctx),
        date_to=_parse_date(dates.get("to"), ctx),
        days=_parse_days(raw.get("days"), ctx),
        time_after=_parse_time(raw.get("time_after"), ctx),
        time_before=_parse_time(raw.get("time_before"), ctx),
        tickets=tickets,
        seats=SeatPreference(
            row_target=float(seats_raw.get("row_target", 0.65)),
            avoid_front_rows=int(seats_raw.get("avoid_front_rows", 2)),
            adjacent=bool(seats_raw.get("adjacent", True)),
        ),
        book=book,
        max_bookings=int(raw.get("max_bookings", 1)),
    )


def _parse_burst(raw: dict[str, Any]) -> BurstWindow:
    ctx = "poll.burst_windows"
    start = _parse_time(raw.get("start"), ctx)
    end = _parse_time(raw.get("end"), ctx)
    if start is None or end is None:
        raise ConfigError(f"{ctx}: each window needs 'start' and 'end' (HH:MM)")
    return BurstWindow(
        days=_parse_days(raw.get("days"), ctx),
        start=start,
        end=end,
        interval=float(raw.get("interval", 1.0)),
    )


def load_config(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(
            f"Config file not found: {path}\n"
            "Copy config.example.yaml to config.yaml and edit it."
        )
    raw = yaml.safe_load(path.read_text()) or {}

    vendor_key = os.environ.get("AMC_VENDOR_KEY", "").strip()

    theatres_raw = raw.get("theatres") or []
    if not theatres_raw:
        raise ConfigError("config: at least one theatre is required")
    theatres = tuple(
        Theatre(id=int(t["id"]), name=str(t.get("name", f"AMC #{t['id']}")))
        for t in theatres_raw
    )
    theatre_ids = {t.id for t in theatres}

    watches = tuple(_parse_watch(w, theatre_ids) for w in raw.get("watches") or [])

    poll_raw = raw.get("poll") or {}
    poll = PollConfig(
        interval=float(poll_raw.get("interval", 300)),
        burst_windows=tuple(_parse_burst(b) for b in poll_raw.get("burst_windows") or []),
        concurrency=int(poll_raw.get("concurrency", 8)),
        days_ahead=int(poll_raw.get("days_ahead", 14)),
    )

    browser_raw = raw.get("browser") or {}
    browser = BrowserConfig(
        profile_dir=Path(browser_raw.get("profile_dir", DEFAULT_HOME / "profile")).expanduser(),
        headless=bool(browser_raw.get("headless", False)),
        confirm_timeout=float(browser_raw.get("confirm_timeout", 480)),
        prewarm=bool(browser_raw.get("prewarm", True)),
    )

    notify_raw = raw.get("notify") or {}
    methods = notify_raw.get("methods") or [notify_raw.get("method", "stdout")]
    notify = NotifyConfig(methods=tuple(str(m).lower() for m in methods))

    state_file = Path(raw.get("state_file", DEFAULT_HOME / "state.json")).expanduser()

    return Config(
        vendor_key=vendor_key,
        theatres=theatres,
        watches=watches,
        poll=poll,
        browser=browser,
        notify=notify,
        state_file=state_file,
        notify_unmatched=bool(raw.get("notify_unmatched", False)),
    )

"""The polling engine.

Fetches every (theatre, date) pair concurrently, diffs against the state
store, notifies on matches, and dispatches bookings. Inside a configured
burst window the poll interval drops (e.g. to 1s) and — when any rule has
booking enabled — a logged-in browser is kept warm so checkout starts the
instant a matching showtime appears.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta

from .api import AmcApi, AmcApiError
from .booking.booker import BookingResult, book
from .booking.browser import BrowserSession
from .config import Config, WatchRule
from .models import Showtime
from .notify import notify
from .rules import matching_rules
from .state import StateStore

log = logging.getLogger("amc.watcher")

MAX_ATTEMPTS_PER_SHOWTIME = 2


class Watcher:
    def __init__(self, config: Config, confirm_event: asyncio.Event | None = None):
        self.config = config
        self.api = AmcApi(config.vendor_key)
        self.state = StateStore(config.state_file)
        self.confirm_event = confirm_event
        self.session: BrowserSession | None = None
        self._booking_lock = asyncio.Lock()  # one checkout at a time
        self._attempts: dict[int, int] = {}  # showtime id -> booking attempts

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def run(self, once: bool = False, booking_enabled: bool = True) -> None:
        first_run = self.state.is_empty
        if first_run:
            log.info("first run: seeding state (no notifications for existing showtimes)")
        try:
            while True:
                cycle_start = asyncio.get_event_loop().time()
                try:
                    await self._cycle(quiet=first_run, booking_enabled=booking_enabled)
                except AmcApiError as e:
                    log.error("poll cycle failed: %s", e)
                first_run = False
                if once:
                    return
                interval = self._current_interval()
                await self._manage_prewarm(booking_enabled)
                elapsed = asyncio.get_event_loop().time() - cycle_start
                await asyncio.sleep(max(interval - elapsed, 0.05))
        finally:
            await self.api.close()
            if self.session is not None:
                await self.session.close()

    def _current_interval(self) -> float:
        now = datetime.now()
        for window in self.config.poll.burst_windows:
            if window.contains(now.weekday(), now.time()):
                return window.interval
        return self.config.poll.interval

    def _in_burst(self) -> bool:
        return self._current_interval() < self.config.poll.interval

    # ------------------------------------------------------------------
    # One poll cycle
    # ------------------------------------------------------------------

    async def _cycle(self, quiet: bool, booking_enabled: bool) -> None:
        showtimes = await self._fetch_all()
        new = [st for st in showtimes if self.state.is_new(st.id)]
        now = datetime.now()
        for st in new:
            self.state.mark_seen(st.id, now)

        if new and not quiet:
            log.info("detected %d new showtime(s)", len(new))
            await self._handle_new(new, booking_enabled)
        elif new:
            log.info("seeded %d existing showtime(s)", len(new))

        self.state.prune()
        self.state.save()

    async def _fetch_all(self) -> list[Showtime]:
        today = date.today()
        dates = [today + timedelta(days=i) for i in range(self.config.poll.days_ahead)]
        sem = asyncio.Semaphore(self.config.poll.concurrency)

        async def fetch(theatre_id: int, day: date) -> list[Showtime]:
            async with sem:
                try:
                    return await self.api.showtimes(theatre_id, day)
                except AmcApiError as e:
                    log.warning("fetch failed for theatre %s on %s: %s", theatre_id, day, e)
                    return []

        tasks = [fetch(t.id, d) for t in self.config.theatres for d in dates]
        results = await asyncio.gather(*tasks)
        return [st for batch in results for st in batch]

    # ------------------------------------------------------------------
    # New-showtime handling
    # ------------------------------------------------------------------

    async def _handle_new(self, new: list[Showtime], booking_enabled: bool) -> None:
        hits: dict[str, list[Showtime]] = {}  # rule name -> matches this cycle
        rules_by_name = {r.name: r for r in self.config.watches}
        unmatched: list[Showtime] = []

        for st in new:
            rules = matching_rules(self.config.watches, st)
            if rules:
                for rule in rules:
                    hits.setdefault(rule.name, []).append(st)
            else:
                unmatched.append(st)

        for rule_name, matches in hits.items():
            rule = rules_by_name[rule_name]
            matches.sort(key=lambda s: s.when_local)
            theatre_names = {
                s.theatre_id: (t.name if (t := self.config.theatre(s.theatre_id)) else f"#{s.theatre_id}")
                for s in matches
            }
            body = "\n".join(
                f"• [{theatre_names[s.theatre_id]}] {s.describe()}" for s in matches[:20]
            )
            await asyncio.to_thread(
                notify, self.config.notify,
                f"🍿 {rule.name}: {len(matches)} matching showtime(s)", body, True,
            )
            if booking_enabled and rule.book != "off":
                await self._book_best(rule, matches)

        if unmatched and self.config.notify_unmatched:
            body = "\n".join(f"• {s.describe()}" for s in unmatched[:30])
            await asyncio.to_thread(
                notify, self.config.notify,
                f"New AMC showtimes ({len(unmatched)} unmatched)", body, False,
            )

    async def _book_best(self, rule: WatchRule, matches: list[Showtime]) -> None:
        """Book the earliest matching showtime(s), up to the rule's budget."""
        remaining = rule.max_bookings - len(self.state.bookings_for(rule.name))
        if remaining <= 0:
            log.info("rule %r already at max_bookings, not booking", rule.name)
            return

        for st in matches:
            if remaining <= 0:
                return
            if self._attempts.get(st.id, 0) >= MAX_ATTEMPTS_PER_SHOWTIME:
                continue
            self._attempts[st.id] = self._attempts.get(st.id, 0) + 1
            result = await self._run_booking(st, rule)
            if result.ok:
                self.state.record_booking(rule.name, st.id)
                self.state.save()
                remaining -= 1

    async def _run_booking(self, st: Showtime, rule: WatchRule) -> BookingResult:
        async with self._booking_lock:
            if self.session is None:
                self.session = BrowserSession(self.config.browser)
            log.info("BOOKING [%s]: %s", rule.book, st.describe())
            result = await book(self.session, self.config, st, rule, self.confirm_event)

        title = (
            f"✅ Booked: {st.movie_name}" if result.ok
            else f"❌ Booking failed: {st.movie_name}"
        )
        body = f"{st.describe()}\nSeats: {', '.join(result.seats) or '—'}\n{result.detail}"
        if result.confirmation:
            body += f"\nConfirmation: {result.confirmation}"
        await asyncio.to_thread(notify, self.config.notify, title, body, True)
        return result

    # ------------------------------------------------------------------
    # Browser pre-warming
    # ------------------------------------------------------------------

    async def _manage_prewarm(self, booking_enabled: bool) -> None:
        wants_booking = booking_enabled and any(r.book != "off" for r in self.config.watches)
        should_warm = (
            wants_booking and self.config.browser.prewarm and self._in_burst()
        )
        if should_warm and (self.session is None or not self.session.started):
            log.info("burst window active — pre-warming browser session")
            self.session = self.session or BrowserSession(self.config.browser)
            try:
                await self.session.start()
            except Exception:
                log.exception("browser pre-warm failed (will retry on booking)")

"""The checkout flow: showtime page -> tickets -> seats -> purchase.

AMC's checkout is a React app without a stable public contract, so every step
here uses layered selector heuristics and fails loudly with a screenshot +
HTML dump rather than guessing. Expect to tune selectors after the first live
run; the artifacts in ~/.amc-notifier/screenshots make that quick.

Payment: `full` mode completes the order with whatever payment method is
already saved on the AMC account. This tool never handles card numbers.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from playwright.async_api import Page

from ..config import Config, TicketOrder, WatchRule
from ..models import Showtime
from .browser import AMC_HOME, SCREENSHOT_DIR, BrowserSession, screenshot
from .seats import Seat, pick_seats

log = logging.getLogger("amc.booker")


class BookingError(Exception):
    pass


@dataclass
class BookingResult:
    ok: bool
    showtime: Showtime
    rule_name: str
    seats: list[str]
    detail: str
    screenshot: Path | None = None
    confirmation: str | None = None


# Ticket-type rows on the ticket selection screen, matched by visible text.
_TICKET_LABELS = {
    "alist": re.compile(r"a[\s-]?list", re.I),
    "adult": re.compile(r"\badult\b", re.I),
    "child": re.compile(r"\bchild\b", re.I),
    "senior": re.compile(r"\bsenior\b", re.I),
}

_SEAT_LABEL_RE = re.compile(r"(?:row\s*)?([A-Z]{1,2})\s*[- ]?\s*(?:seat\s*)?(\d{1,2})", re.I)


async def book(
    session: BrowserSession,
    config: Config,
    showtime: Showtime,
    rule: WatchRule,
    confirm_event: asyncio.Event | None = None,
) -> BookingResult:
    """Run the full booking flow for one showtime under one rule."""
    started = datetime.now()
    page = await session.page()
    try:
        if not await session.is_logged_in(await _goto_home(page)):
            raise BookingError("Not signed in. Run `amc-notifier login` first.")

        await _open_showtime(page, showtime)
        await _select_tickets(page, rule.tickets)
        chosen = await _select_seats(page, rule)
        await _advance_to_review(page)

        if rule.book == "confirm":
            ok = await _hold_for_confirmation(page, config, confirm_event)
            if not ok:
                shot = await screenshot(page, f"abandoned-{showtime.id}")
                return BookingResult(
                    ok=False, showtime=showtime, rule_name=rule.name,
                    seats=[s.row + str(s.number) for s in chosen],
                    detail="Held seats but no confirmation arrived in time; checkout abandoned.",
                    screenshot=shot,
                )

        confirmation = await _complete_purchase(page)
        shot = await screenshot(page, f"confirmed-{showtime.id}")
        elapsed = (datetime.now() - started).total_seconds()
        return BookingResult(
            ok=True, showtime=showtime, rule_name=rule.name,
            seats=[s.row + str(s.number) for s in chosen],
            detail=f"Booked in {elapsed:.1f}s",
            screenshot=shot, confirmation=confirmation,
        )
    except BookingError as e:
        shot = await screenshot(page, f"failed-{showtime.id}")
        await _dump_html(page, showtime.id)
        return BookingResult(
            ok=False, showtime=showtime, rule_name=rule.name, seats=[],
            detail=str(e), screenshot=shot,
        )
    except Exception as e:
        shot = await screenshot(page, f"error-{showtime.id}")
        await _dump_html(page, showtime.id)
        log.exception("unexpected booking failure for showtime %s", showtime.id)
        return BookingResult(
            ok=False, showtime=showtime, rule_name=rule.name, seats=[],
            detail=f"Unexpected error: {e}", screenshot=shot,
        )
    finally:
        # Leave the page open in confirm mode so the user can inspect/finish
        # manually; close it otherwise.
        if rule.book != "confirm":
            await page.close()


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


async def _goto_home(page: Page) -> Page:
    if not page.url.startswith(AMC_HOME):
        await page.goto(AMC_HOME, wait_until="domcontentloaded")
    return page


async def _open_showtime(page: Page, showtime: Showtime) -> None:
    url = showtime.purchase_url or f"{AMC_HOME}/showtimes/{showtime.id}"
    log.info("opening showtime %s: %s", showtime.id, url)
    resp = await page.goto(url, wait_until="domcontentloaded")
    if resp is not None and resp.status >= 400:
        raise BookingError(f"Showtime page returned HTTP {resp.status} ({url})")
    await page.wait_for_load_state("networkidle")
    body = (await page.inner_text("body"))[:4000].lower()
    if "sold out" in body:
        raise BookingError("Showtime is sold out.")


async def _select_tickets(page: Page, tickets: TicketOrder) -> None:
    """Set quantities on the ticket-type screen. Each ticket row has +/-
    stepper buttons; we click '+' the required number of times per type."""
    wanted = {k: getattr(tickets, k) for k in _TICKET_LABELS if getattr(tickets, k) > 0}
    log.info("selecting tickets: %s", wanted)

    for kind, count in wanted.items():
        row = page.locator("li, div[class*='ticket'], [data-testid*='ticket']").filter(
            has_text=_TICKET_LABELS[kind]
        ).first
        try:
            await row.wait_for(state="visible", timeout=8000)
        except Exception:
            raise BookingError(
                f"Could not find the {kind!r} ticket type on the page. "
                f"(A-List rows only appear when signed in with an A-List account.)"
            )
        plus = row.locator(
            "button[aria-label*='crease' i], button[aria-label*='add' i], "
            "button:has-text('+')"
        ).last
        for _ in range(count):
            await plus.click()
            await page.wait_for_timeout(150)

    await _click_continue(page, "ticket selection")


async def _select_seats(page: Page, rule: WatchRule) -> list[Seat]:
    """Parse the seat map, score it, click the chosen seats."""
    await page.wait_for_load_state("networkidle")
    buttons = page.locator("button[aria-label]")
    n = await buttons.count()
    seats: list[Seat] = []
    handles: dict[tuple[str, int], int] = {}

    for i in range(n):
        label = (await buttons.nth(i).get_attribute("aria-label")) or ""
        m = _SEAT_LABEL_RE.search(label)
        if not m:
            continue
        row, num = m.group(1).upper(), int(m.group(2))
        lowered = label.lower()
        disabled = (
            await buttons.nth(i).is_disabled()
            or "unavailable" in lowered
            or "occupied" in lowered
            or "reserved" in lowered
        )
        kind = "wheelchair" if "wheelchair" in lowered else (
            "companion" if "companion" in lowered else "seat"
        )
        seats.append(Seat(row=row, number=num, available=not disabled, kind=kind))
        handles[(row, num)] = i

    if not seats:
        # Reserved-seating showtimes always have a map; its absence means the
        # page didn't render what we expected.
        raise BookingError("No seat map found on the page.")

    chosen = pick_seats(seats, rule.tickets.total, rule.seats)
    if not chosen:
        raise BookingError(
            f"No acceptable block of {rule.tickets.total} seats "
            f"({sum(s.available for s in seats)} seats still open)."
        )
    log.info("picking seats: %s", ", ".join(s.row + str(s.number) for s in chosen))

    for seat in chosen:
        await buttons.nth(handles[(seat.row, seat.number)]).click()
        await page.wait_for_timeout(150)

    await _click_continue(page, "seat selection")
    return chosen


async def _advance_to_review(page: Page) -> None:
    """Click through any interstitial screens (concessions upsell, etc.) until
    the order review / payment screen is visible."""
    for _ in range(4):
        await page.wait_for_load_state("networkidle")
        body = (await page.inner_text("body")).lower()
        if re.search(r"(order (summary|review)|purchase|place order|complete (my )?order)", body):
            return
        skipped = False
        for text in ("Skip", "No Thanks", "Continue to Payment", "Continue"):
            btn = page.locator(f"button:has-text('{text}'), a:has-text('{text}')").first
            try:
                if await btn.is_visible(timeout=1500):
                    await btn.click()
                    skipped = True
                    break
            except Exception:
                continue
        if not skipped:
            break
    raise BookingError("Never reached the order review screen.")


async def _hold_for_confirmation(
    page: Page, config: Config, confirm_event: asyncio.Event | None
) -> bool:
    """Confirm mode: everything is staged; wait for the user's go-ahead.

    Returns True to proceed with the purchase. Also returns True-equivalent
    success if the user just completes the purchase manually in the open
    browser window (we detect the confirmation page and stop).
    """
    deadline = asyncio.get_event_loop().time() + config.confirm_timeout
    log.info(
        "holding at order review for up to %.0fs — confirm in the terminal "
        "or finish manually in the browser window", config.confirm_timeout,
    )
    while asyncio.get_event_loop().time() < deadline:
        if confirm_event is not None and confirm_event.is_set():
            confirm_event.clear()
            return True
        try:
            body = (await page.inner_text("body")).lower()
            if "confirmation" in body and "order" in body:
                return True  # user finished it manually
        except Exception:
            pass
        await asyncio.sleep(1)
    return False


async def _complete_purchase(page: Page) -> str | None:
    btn = page.locator(
        "button:has-text('Purchase'), button:has-text('Place Order'), "
        "button:has-text('Complete Order'), button:has-text('Complete Purchase')"
    ).first
    try:
        await btn.wait_for(state="visible", timeout=8000)
    except Exception:
        raise BookingError("Could not find the final purchase button.")
    await btn.click()

    try:
        await page.wait_for_url(re.compile(r"(confirmation|order-confirm|success)", re.I), timeout=30000)
    except Exception:
        body = (await page.inner_text("body")).lower()
        if "confirmation" not in body:
            raise BookingError("Clicked purchase but never saw a confirmation page.")

    m = re.search(r"(confirmation|order)\s*#?\s*:?\s*([A-Z0-9-]{6,})", await page.inner_text("body"), re.I)
    return m.group(2) if m else None


async def _click_continue(page: Page, step: str) -> None:
    btn = page.locator(
        "button:has-text('Continue'), button:has-text('Next'), "
        "button[data-testid*='continue']"
    ).first
    try:
        await btn.wait_for(state="visible", timeout=8000)
        await btn.click()
    except Exception:
        raise BookingError(f"Could not find the Continue button after {step}.")


async def _dump_html(page: Page, showtime_id: int) -> None:
    try:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SCREENSHOT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{showtime_id}.html"
        path.write_text(await page.content())
        log.info("page HTML dumped: %s", path)
    except Exception:
        pass

"""Command-line interface.

  amc-notifier login                      one-time interactive AMC sign-in
  amc-notifier watch [--once] [--no-book] run the watcher
  amc-notifier book SHOWTIME_ID --rule R  book one showtime immediately
  amc-notifier showtimes -t 610 [-d DATE] list showtimes (with IDs/formats)
  amc-notifier theatres --city ...        look up theatre IDs
  amc-notifier test-notify                exercise the notification config
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import threading
from datetime import date, datetime
from pathlib import Path

from .api import AmcApi, AmcApiError
from .config import Config, ConfigError, load_config
from .notify import notify

DEFAULT_CONFIG = Path("config.yaml")


def _load_env_file() -> None:
    """Minimal .env loader so `uv run amc-notifier` just works."""
    env_path = Path(".env")
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _config(args: argparse.Namespace) -> Config:
    try:
        return load_config(Path(args.config))
    except ConfigError as e:
        print(f"Config error: {e}", file=sys.stderr)
        sys.exit(1)


def _confirm_listener(event: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
    """Background thread: pressing Enter in the terminal fires the confirm
    event used by `book: confirm` rules holding at the order review screen."""
    while True:
        try:
            sys.stdin.readline()
        except Exception:
            return
        loop.call_soon_threadsafe(event.set)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


async def cmd_watch(args: argparse.Namespace) -> None:
    from .watcher import Watcher

    config = _config(args)
    confirm_event = asyncio.Event()
    if sys.stdin.isatty():
        threading.Thread(
            target=_confirm_listener,
            args=(confirm_event, asyncio.get_running_loop()),
            daemon=True,
        ).start()

    watcher = Watcher(config, confirm_event)
    booking = not args.no_book
    modes = {r.name: r.book for r in config.watches if r.book != "off"}
    print(f"Watching {len(config.theatres)} theatre(s), {len(config.watches)} rule(s).")
    if booking and modes:
        print(f"Booking enabled: {modes}")
        print("(rules in 'confirm' mode hold seats and wait — press Enter here to approve)")
    await watcher.run(once=args.once, booking_enabled=booking)


async def cmd_login(args: argparse.Namespace) -> None:
    from .booking.browser import interactive_login

    config = _config(args)
    await interactive_login(config.browser)


async def cmd_book(args: argparse.Namespace) -> None:
    from .booking.booker import book
    from .booking.browser import BrowserSession

    config = _config(args)
    rule = next((r for r in config.watches if r.name == args.rule), None)
    if rule is None:
        names = ", ".join(r.name for r in config.watches) or "(none defined)"
        print(f"No watch rule named {args.rule!r}. Available: {names}", file=sys.stderr)
        sys.exit(1)
    if rule.book == "off":
        # Manual booking implies intent; treat 'off' rules as confirm mode.
        from dataclasses import replace
        rule = replace(rule, book="confirm")

    api = AmcApi(config.vendor_key)
    try:
        st = await api.showtime(int(args.showtime_id))
    finally:
        await api.close()
    if st is None:
        print(f"Showtime {args.showtime_id} not found.", file=sys.stderr)
        sys.exit(1)

    confirm_event = asyncio.Event()
    if sys.stdin.isatty():
        threading.Thread(
            target=_confirm_listener,
            args=(confirm_event, asyncio.get_running_loop()),
            daemon=True,
        ).start()
        if rule.book == "confirm":
            print("Rule is in confirm mode: press Enter when asked to finalize the purchase.")

    session = BrowserSession(config.browser)
    try:
        print(f"Booking: {st.describe()}")
        result = await book(session, config, st, rule, confirm_event)
        print(f"{'OK' if result.ok else 'FAILED'}: {result.detail}")
        if result.seats:
            print(f"Seats: {', '.join(result.seats)}")
        if result.screenshot:
            print(f"Screenshot: {result.screenshot}")
        if not result.ok:
            sys.exit(2)
    finally:
        await session.close()


async def cmd_showtimes(args: argparse.Namespace) -> None:
    config = _config(args)
    day = date.fromisoformat(args.date) if args.date else date.today()
    theatre_ids = [args.theatre] if args.theatre else [t.id for t in config.theatres]

    api = AmcApi(config.vendor_key)
    try:
        for tid in theatre_ids:
            theatre = config.theatre(tid)
            name = theatre.name if theatre else f"AMC #{tid}"
            showtimes = await api.showtimes(tid, day)
            print(f"\n{name} — {day} — {len(showtimes)} showtime(s)")
            for st in sorted(showtimes, key=lambda s: (s.movie_name, s.when_local)):
                sold = "  [SOLD OUT]" if st.is_sold_out else ""
                print(f"  {st.id:>10}  {st.time_str}  {st.format_label():<14} {st.movie_name}{sold}")
    finally:
        await api.close()


async def cmd_theatres(args: argparse.Namespace) -> None:
    _load_env_file()
    api = AmcApi(os.environ.get("AMC_VENDOR_KEY", ""))
    params: dict[str, str] = {}
    if args.city:
        params["city"] = args.city
    if args.state:
        params["state"] = args.state
    try:
        theatres = await api.find_theatres(**params)
        for t in theatres:
            loc = (t.get("location") or {})
            print(f"  {t.get('id'):>6}  {t.get('name')}  ({loc.get('city', '?')}, {loc.get('state', '?')})")
        if not theatres:
            print("No theatres found for that search.")
    finally:
        await api.close()


async def cmd_test_notify(args: argparse.Namespace) -> None:
    config = _config(args)
    notify(
        config.notify,
        "🍿 AMC Notifier test",
        f"Notifications are working. Sent {datetime.now():%Y-%m-%d %H:%M:%S} "
        f"via: {', '.join(config.notify.methods)}",
    )
    print(f"Test notification dispatched via: {', '.join(config.notify.methods)}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(prog="amc-notifier", description=__doc__)
    parser.add_argument("-c", "--config", default=str(DEFAULT_CONFIG), help="path to config.yaml")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("watch", help="poll for new showtimes and act on watch rules")
    p.add_argument("--once", action="store_true", help="run a single poll cycle and exit")
    p.add_argument("--no-book", action="store_true", help="notify only, never open the browser")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("login", help="open a browser to sign in to your AMC account")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("book", help="book a specific showtime now")
    p.add_argument("showtime_id", help="AMC showtime ID (see `amc-notifier showtimes`)")
    p.add_argument("--rule", required=True, help="watch rule whose tickets/seats settings to use")
    p.set_defaults(func=cmd_book)

    p = sub.add_parser("showtimes", help="list showtimes with their IDs")
    p.add_argument("-t", "--theatre", type=int, help="theatre ID (default: all configured)")
    p.add_argument("-d", "--date", help="date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_showtimes)

    p = sub.add_parser("theatres", help="search for theatre IDs")
    p.add_argument("--city")
    p.add_argument("--state")
    p.set_defaults(func=cmd_theatres)

    p = sub.add_parser("test-notify", help="send a test notification")
    p.set_defaults(func=cmd_test_notify)

    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    _load_env_file()
    try:
        asyncio.run(args.func(args))
    except KeyboardInterrupt:
        print("\nStopped.")
    except AmcApiError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

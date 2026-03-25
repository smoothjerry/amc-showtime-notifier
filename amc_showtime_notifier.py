#!/usr/bin/env python3
"""
AMC Showtime Notifier
=====================
Polls the AMC API for new showtimes at a given theater and sends
notifications when new dates or movies appear.

Setup:
  1. Register at https://developers.amctheatres.com/ to get an API key.
  2. Set the environment variable AMC_VENDOR_KEY to your key.
  3. (Optional) Set NOTIFICATION_METHOD to one of: pushover, telegram, email, stdout
     and configure the matching env vars (see NOTIFICATION SETTINGS below).
  4. Run manually or schedule with cron (see examples at bottom of file).

Lincoln Square 13 theatre ID: 610
"""

import os
import sys
import json
import time
import logging
import smtplib
import hashlib
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

# ---------------------------------------------------------------------------
# CONFIGURATION — edit these or set via environment variables
# ---------------------------------------------------------------------------

THEATRE_ID = int(os.environ.get("AMC_THEATRE_ID", "610"))  # AMC Lincoln Square 13
THEATRE_NAME = os.environ.get("AMC_THEATRE_NAME", "AMC Lincoln Square 13")

AMC_API_BASE = "https://api.amctheatres.com"
AMC_VENDOR_KEY = os.environ.get("AMC_VENDOR_KEY", "")

# How many days ahead to check (showtimes usually drop ~5-7 days out)
DAYS_AHEAD = int(os.environ.get("DAYS_AHEAD", "10"))

# Where we persist the last-known state so we can diff
STATE_FILE = Path(os.environ.get("STATE_FILE", Path.home() / ".amc_showtimes_state.json"))

# Notification method: pushover | telegram | email | stdout
NOTIFICATION_METHOD = os.environ.get("NOTIFICATION_METHOD", "stdout")

# --- Pushover (https://pushover.net) ---
PUSHOVER_USER_KEY = os.environ.get("PUSHOVER_USER_KEY", "")
PUSHOVER_APP_TOKEN = os.environ.get("PUSHOVER_APP_TOKEN", "")

# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# --- Email (SMTP) ---
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
EMAIL_TO = os.environ.get("EMAIL_TO", "")

# ---------------------------------------------------------------------------
# LOGGING
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("amc_notifier")

# ---------------------------------------------------------------------------
# AMC API HELPERS
# ---------------------------------------------------------------------------


def amc_request(path: str, params: dict | None = None) -> dict:
    """Make an authenticated GET request to the AMC API."""
    if not AMC_VENDOR_KEY:
        log.error("AMC_VENDOR_KEY is not set. Register at https://developers.amctheatres.com/")
        sys.exit(1)

    url = f"{AMC_API_BASE}{path}"
    if params:
        url += "?" + urlencode(params)

    req = Request(url)
    req.add_header("X-AMC-Vendor-Key", AMC_VENDOR_KEY)
    req.add_header("Accept", "application/json")

    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as e:
        log.error("AMC API error %s for %s: %s", e.code, url, e.read().decode()[:200])
        raise
    except URLError as e:
        log.error("Network error reaching AMC API: %s", e.reason)
        raise


def fetch_showtimes_for_date(date_str: str) -> list[dict]:
    """
    Fetch all showtimes for THEATRE_ID on a given date (M-D-YYYY).
    Handles pagination automatically.
    """
    all_showtimes = []
    page = 1

    while True:
        data = amc_request(
            f"/v2/theatres/{THEATRE_ID}/showtimes/{date_str}",
            params={"page-number": page, "page-size": 50},
        )

        embedded = data.get("_embedded", {})
        showtimes = embedded.get("showtimes", [])
        all_showtimes.extend(showtimes)

        # Check if there's a next page
        links = data.get("_links", {})
        if "next" in links and showtimes:
            page += 1
            time.sleep(0.3)  # be polite
        else:
            break

    return all_showtimes


def fetch_all_upcoming_showtimes() -> dict[str, list[dict]]:
    """
    Fetch showtimes for the next DAYS_AHEAD days.
    Returns {date_str: [showtime_records]}.
    """
    results = {}
    today = datetime.now()

    for offset in range(DAYS_AHEAD):
        day = today + timedelta(days=offset)
        date_str = day.strftime("%-m-%-d-%Y")  # AMC expects M-D-YYYY
        date_key = day.strftime("%Y-%m-%d")     # normalized for our state file

        log.info("Fetching showtimes for %s ...", date_key)

        try:
            showtimes = fetch_showtimes_for_date(date_str)
            if showtimes:
                results[date_key] = showtimes
                log.info("  Found %d showtime(s)", len(showtimes))
            else:
                log.info("  No showtimes yet")
        except HTTPError:
            log.warning("  Could not fetch showtimes for %s", date_key)

        time.sleep(0.5)  # rate-limit courtesy

    return results


# ---------------------------------------------------------------------------
# STATE MANAGEMENT — detect what's new
# ---------------------------------------------------------------------------


def simplify_showtime(st: dict) -> dict:
    """Extract the fields we care about for diffing."""
    return {
        "id": st.get("id"),
        "movie": st.get("movieName", "Unknown"),
        "movie_id": st.get("movieId"),
        "time_local": st.get("showDateTimeLocal", ""),
        "auditorium": st.get("auditorium"),
        "is_sold_out": st.get("isSoldOut", False),
    }


def build_fingerprint(showtimes_by_date: dict[str, list[dict]]) -> dict:
    """
    Build a compact representation we can persist and diff against.
    Returns: {date: {movie_name: [sorted local times]}}
    """
    result = {}
    for date_key, showtimes in showtimes_by_date.items():
        movies: dict[str, list[str]] = {}
        for st in showtimes:
            name = st.get("movieName", "Unknown")
            local_time = st.get("showDateTimeLocal", "")
            movies.setdefault(name, []).append(local_time)
        # Sort times for stable comparison
        for name in movies:
            movies[name] = sorted(movies[name])
        result[date_key] = movies
    return result


def load_previous_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))
    log.info("State saved to %s", STATE_FILE)


def diff_states(old: dict, new: dict) -> list[str]:
    """
    Compare old and new fingerprints.
    Returns a list of human-readable change descriptions.
    """
    changes = []

    for date_key in sorted(new.keys()):
        old_movies = old.get(date_key, {})
        new_movies = new[date_key]

        # Brand new date with showtimes
        if date_key not in old:
            movie_count = len(new_movies)
            showtime_count = sum(len(times) for times in new_movies.values())
            changes.append(
                f"🆕 NEW DATE: {date_key} — "
                f"{movie_count} movie(s), {showtime_count} showtime(s)"
            )
            for movie, times in sorted(new_movies.items()):
                formatted = [t.split("T")[1][:5] if "T" in t else t for t in times]
                changes.append(f"    🎬 {movie}: {', '.join(formatted)}")
            continue

        # Check for new movies on an existing date
        for movie, times in sorted(new_movies.items()):
            if movie not in old_movies:
                formatted = [t.split("T")[1][:5] if "T" in t else t for t in times]
                changes.append(
                    f"🎬 NEW MOVIE on {date_key}: {movie} — {', '.join(formatted)}"
                )
            else:
                # Check for new showtimes for an existing movie
                old_times = set(old_movies[movie])
                new_times = set(times)
                added = sorted(new_times - old_times)
                if added:
                    formatted = [t.split("T")[1][:5] if "T" in t else t for t in added]
                    changes.append(
                        f"⏰ NEW TIMES on {date_key} for {movie}: {', '.join(formatted)}"
                    )

    return changes


# ---------------------------------------------------------------------------
# NOTIFICATIONS
# ---------------------------------------------------------------------------


def send_notification(title: str, body: str) -> None:
    """Dispatch notification via the configured method."""
    method = NOTIFICATION_METHOD.lower()

    if method == "stdout":
        print(f"\n{'='*60}")
        print(f"  {title}")
        print(f"{'='*60}")
        print(body)
        print(f"{'='*60}\n")

    elif method == "pushover":
        _send_pushover(title, body)

    elif method == "telegram":
        _send_telegram(title, body)

    elif method == "email":
        _send_email(title, body)

    else:
        log.warning("Unknown NOTIFICATION_METHOD '%s', falling back to stdout", method)
        send_notification.__wrapped__ = True  # prevent recursion
        print(f"\n{title}\n{body}")


def _send_pushover(title: str, body: str) -> None:
    data = urlencode({
        "token": PUSHOVER_APP_TOKEN,
        "user": PUSHOVER_USER_KEY,
        "title": title,
        "message": body,
    }).encode()

    req = Request("https://api.pushover.net/1/messages.json", data=data, method="POST")
    try:
        with urlopen(req, timeout=15) as resp:
            log.info("Pushover notification sent (%s)", resp.status)
    except Exception as e:
        log.error("Pushover notification failed: %s", e)


def _send_telegram(title: str, body: str) -> None:
    text = f"*{title}*\n\n{body}"
    data = json.dumps({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
    }).encode()

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    req = Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=15) as resp:
            log.info("Telegram notification sent (%s)", resp.status)
    except Exception as e:
        log.error("Telegram notification failed: %s", e)


def _send_email(title: str, body: str) -> None:
    msg = MIMEText(body)
    msg["Subject"] = title
    msg["From"] = SMTP_USER
    msg["To"] = EMAIL_TO

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
            log.info("Email notification sent to %s", EMAIL_TO)
    except Exception as e:
        log.error("Email notification failed: %s", e)


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------


def main():
    log.info("AMC Showtime Notifier — checking %s (ID: %d)", THEATRE_NAME, THEATRE_ID)
    log.info("Looking %d days ahead...", DAYS_AHEAD)

    # 1. Fetch current showtimes
    current = fetch_all_upcoming_showtimes()

    if not current:
        log.info("No showtimes found for any upcoming dates.")
        return

    # 2. Build fingerprint for comparison
    new_state = build_fingerprint(current)

    # 3. Load previous state and diff
    old_state = load_previous_state()
    changes = diff_states(old_state, new_state)

    # 4. Notify if there are changes
    if changes:
        log.info("Detected %d change(s)!", len(changes))
        title = f"🍿 New AMC Showtimes — {THEATRE_NAME}"
        body = "\n".join(changes)
        send_notification(title, body)
    else:
        log.info("No new showtimes detected since last check.")

    # 5. Save new state
    save_state(new_state)
    log.info("Done.")


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------------------
# CRON EXAMPLES
# ---------------------------------------------------------------------------
#
# Check every 30 minutes on Wednesdays (when AMC typically drops new times):
#   */30 * * * 3 cd /path/to/this && python3 amc_showtime_notifier.py
#
# Check once daily at noon every day:
#   0 12 * * * cd /path/to/this && python3 amc_showtime_notifier.py
#
# Check every 2 hours on Wed-Fri:
#   0 */2 * * 3-5 cd /path/to/this && python3 amc_showtime_notifier.py
#
# ---------------------------------------------------------------------------

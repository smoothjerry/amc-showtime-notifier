# AMC Notifier

Survey AMC theatres for new showtimes and — when a showing matches one of your watch rules — book it automatically with your AMC A-List account, plus a configurable number of additional paid tickets.

Two halves:

1. **Watcher** — polls the [AMC Developer API](https://developers.amctheatres.com/) across any number of theatres and dates, filtered by movie, format (IMAX, Dolby, etc.), date, weekday, and time window. Normal cadence is gentle; inside configurable **burst windows** (e.g. Wednesday afternoons when AMC drops the next week's showtimes) it polls every second or faster, so detection latency is effectively your poll interval.
2. **Booker** — a Playwright-driven checkout using a persistent, real-Chrome profile you've signed into once. On detection it selects tickets (1 A-List reservation + N adult/child/senior), picks the best adjacent seats by your preferences, and either holds at the order review for your go-ahead (`confirm`) or completes the purchase with the payment method already saved on your AMC account (`full`). It never touches your password or card numbers.

## Quick start

```bash
# 1. Install (requires uv: https://docs.astral.sh/uv/)
uv sync

# 2. Secrets: API key + notification tokens
cp .env.example .env      # set AMC_VENDOR_KEY (register at developers.amctheatres.com)

# 3. Config: theatres, watch rules, polling, booking
cp config.example.yaml config.yaml

# 4. Sign in to AMC once (interactive browser window; session persists)
uv run amc-notifier login

# 5. Run the watcher
uv run amc-notifier watch
```

## Commands

| Command | What it does |
|---|---|
| `amc-notifier watch` | Poll continuously; notify and book per your rules. `--once` for a single cycle, `--no-book` to never open the browser. |
| `amc-notifier login` | One-time interactive AMC sign-in (you type credentials in the browser yourself, 2FA included). |
| `amc-notifier book <showtime-id> --rule <name>` | Book a specific showtime right now using a rule's ticket/seat settings. |
| `amc-notifier showtimes -t 610 -d 2026-12-18` | List showtimes with their IDs and formats. |
| `amc-notifier theatres --city "New York" --state NY` | Look up theatre IDs. |
| `amc-notifier test-notify` | Exercise your notification config. |

## Watch rules

Each rule in `config.yaml` is a filter plus an action:

```yaml
watches:
  - name: opening-night
    movie: "Avengers"          # substring, or /regex/
    theatres: [610]            # subset of your configured theatres (omit = all)
    formats: [imax, dolby]     # imax | dolby | prime | laser | 3d | 70mm | dbox | bigd | standard
    dates: {from: 2026-12-17, to: 2026-12-19}
    days: [fri, sat]
    time_after: "18:00"
    time_before: "22:30"
    tickets: {alist: 1, adult: 2}
    seats: {row_target: 0.65, avoid_front_rows: 2, adjacent: true}
    book: confirm              # off | confirm | full
    max_bookings: 1
```

Booking modes:

- **`off`** — notify only.
- **`confirm`** — the tool runs the whole checkout and stops at the final purchase button with your seats held. You get an urgent notification; press **Enter** in the watcher terminal to complete it, or just finish it yourself in the open browser window. If you do nothing for `confirm_timeout` seconds, the checkout is abandoned.
- **`full`** — completes the purchase automatically using the payment method already saved on your AMC account. Use this when you know exactly what you want (e.g. opening-night IMAX with a tight date/time filter).

When a drop produces multiple matching showtimes, the rule books the earliest one first, up to `max_bookings`.

## Detection latency, honestly

- **Detection**: inside a burst window the watcher hits every configured theatre/date pair concurrently on each tick (default 1s, configurable lower). A new showtime is detected within roughly one tick of AMC's API serving it.
- **Booking**: checkout is a real browser flow — ticket selection, seat map, payment review. With the browser pre-warmed (automatic during burst windows) expect **~10–30 seconds** end-to-end. That's plenty for AMC: unlike concert sales, movie seat maps don't sell out in seconds, and your seats are held the moment they're selected.

## Notifications

`stdout`, `pushover`, `telegram`, and `email` — enable any combination in `config.yaml` (`notify.methods`), credentials in `.env`. Booking successes/failures and rule matches send as high priority.

## Running it long-term

The watcher is a long-lived process (it needs to be, for burst polling and the pre-warmed browser). Run it under `tmux`, a launchd agent, or:

```bash
nohup uv run amc-notifier watch >> ~/.amc-notifier/watch.log 2>&1 &
```

State (seen showtimes, completed bookings) persists in `~/.amc-notifier/state.json`, so restarts don't re-notify or double-book. The first run seeds silently.

## Troubleshooting

- **Booking failed with a screenshot path** — AMC's checkout is a React app with no stable contract; when a selector misses, the tool saves a screenshot and HTML dump to `~/.amc-notifier/screenshots/`. Open them to see where it stopped, and adjust the selectors in `amc_notifier/booking/booker.py`.
- **"Not signed in"** — run `uv run amc-notifier login` again; AMC sessions do expire.
- **Bot checks** — keep `headless: false` (default). The tool prefers your installed Google Chrome over bundled Chromium for the same reason.
- **No API key** — the vendor API requires a key from [developers.amctheatres.com](https://developers.amctheatres.com/).

## Caveats

- Automated purchasing is against AMC's website terms of service. This is a personal-use tool for your own account; use judgment.
- A-List allows **one** A-List reservation per showing (and 3 per week) — additional seats are regular paid tickets.
- `full` mode spends real money with no human in the loop. Start with `confirm` until you trust your rules.

## Development

```bash
uv run pytest        # unit tests: rule matching, seat scoring, config, state, models
```

Layout: `amc_notifier/` — `watcher.py` (poll engine), `api.py` (vendor API client), `rules.py` / `models.py` (matching), `state.py` (dedupe/persistence), `notify.py`, `booking/` (`browser.py` persistent session, `seats.py` seat scoring, `booker.py` checkout flow), `cli.py`.

## License

MIT

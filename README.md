# AMC Showtime Notifier

Get notified when AMC drops new showtimes for your theater. AMC typically publishes showtimes for the upcoming Friday–Thursday window on Wednesday afternoons — this tool polls their API and alerts you the moment new dates or movies appear.

Currently configured for **AMC Lincoln Square 13** (New York City), but easily pointed at any AMC theater by changing the theater ID.

## How it works

1. Polls the [AMC Developer API](https://developers.amctheatres.com/) for showtimes over the next 10 days
2. Compares results against the last known state (stored in a local JSON file)
3. Sends a notification when it detects:
   - A brand new date with showtimes
   - A new movie added to an existing date
   - New showtimes added for an already-listed movie

## Prerequisites

- Python 3.10+
- An AMC Developer API key ([register here](https://developers.amctheatres.com/))

No external Python packages are required — the script uses only the standard library.

## Quick start

```bash
# Clone the repo
git clone https://github.com/YOUR_USERNAME/amc-showtime-notifier.git
cd amc-showtime-notifier

# Copy the example env file and add your API key
cp .env.example .env
# Edit .env and set AMC_VENDOR_KEY

# Run it (with env vars loaded)
export $(grep -v '^#' .env | xargs)
python3 amc_showtime_notifier.py
```

## Configuration

All configuration is via environment variables. See [`.env.example`](.env.example) for the full list.

| Variable | Default | Description |
|---|---|---|
| `AMC_VENDOR_KEY` | *(required)* | Your API key from the AMC Developer Portal |
| `AMC_THEATRE_ID` | `610` | Theater ID (610 = AMC Lincoln Square 13) |
| `AMC_THEATRE_NAME` | `AMC Lincoln Square 13` | Display name for notifications |
| `DAYS_AHEAD` | `10` | How many days ahead to check |
| `STATE_FILE` | `~/.amc_showtimes_state.json` | Where to persist state between runs |
| `NOTIFICATION_METHOD` | `stdout` | One of: `stdout`, `pushover`, `telegram`, `email` |

### Notification setup

**Pushover** (recommended for phone push notifications):
- `PUSHOVER_USER_KEY` — your Pushover user key
- `PUSHOVER_APP_TOKEN` — create an app at [pushover.net](https://pushover.net)

**Telegram**:
- `TELEGRAM_BOT_TOKEN` — token from [@BotFather](https://t.me/BotFather)
- `TELEGRAM_CHAT_ID` — your chat ID

**Email (SMTP)**:
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `EMAIL_TO`

## Scheduling with cron

```bash
# Every 30 minutes on Wednesdays (when AMC typically drops new showtimes)
*/30 * * * 3 cd /path/to/amc-showtime-notifier && export $(grep -v '^#' .env | xargs) && python3 amc_showtime_notifier.py

# Once daily at noon
0 12 * * * cd /path/to/amc-showtime-notifier && export $(grep -v '^#' .env | xargs) && python3 amc_showtime_notifier.py

# Every 2 hours on Wed–Fri
0 */2 * * 3-5 cd /path/to/amc-showtime-notifier && export $(grep -v '^#' .env | xargs) && python3 amc_showtime_notifier.py
```

## Finding your theater ID

You can look up any AMC theater's ID via the API:

```bash
curl -H "X-AMC-Vendor-Key: YOUR_KEY" \
  "https://api.amctheatres.com/v2/theatres?city=New+York&state=NY"
```

Some common NYC theaters:
- **610** — AMC Lincoln Square 13
- **2310** — AMC Empire 25
- **348** — AMC 34th Street 14

## License

MIT

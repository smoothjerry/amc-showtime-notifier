"""Notification dispatch: stdout, Pushover, Telegram, email (SMTP).

Secrets come from environment variables (see .env.example). All senders are
synchronous; the watcher calls notify() via asyncio.to_thread so a slow SMTP
server can't stall polling.
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
from email.mime.text import MIMEText

import httpx

from .config import NotifyConfig

log = logging.getLogger("amc.notify")


def notify(config: NotifyConfig, title: str, body: str, urgent: bool = False) -> None:
    for method in config.methods:
        try:
            _SENDERS.get(method, _send_stdout)(title, body, urgent)
        except Exception:
            log.exception("notification via %s failed", method)


def _send_stdout(title: str, body: str, urgent: bool) -> None:
    bar = "=" * 60
    print(f"\n{bar}\n  {title}\n{bar}\n{body}\n{bar}\n", flush=True)


def _send_pushover(title: str, body: str, urgent: bool) -> None:
    resp = httpx.post(
        "https://api.pushover.net/1/messages.json",
        data={
            "token": os.environ.get("PUSHOVER_APP_TOKEN", ""),
            "user": os.environ.get("PUSHOVER_USER_KEY", ""),
            "title": title,
            "message": body,
            "priority": 1 if urgent else 0,
        },
        timeout=15,
    )
    resp.raise_for_status()
    log.info("pushover notification sent")


def _send_telegram(title: str, body: str, urgent: bool) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    resp = httpx.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        content=json.dumps({
            "chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
            "text": f"*{title}*\n\n{body}",
            "parse_mode": "Markdown",
        }),
        headers={"Content-Type": "application/json"},
        timeout=15,
    )
    resp.raise_for_status()
    log.info("telegram notification sent")


def _send_email(title: str, body: str, urgent: bool) -> None:
    user = os.environ.get("SMTP_USER", "")
    msg = MIMEText(body)
    msg["Subject"] = title
    msg["From"] = user
    msg["To"] = os.environ.get("EMAIL_TO", "")
    with smtplib.SMTP(
        os.environ.get("SMTP_HOST", "smtp.gmail.com"),
        int(os.environ.get("SMTP_PORT", "587")),
    ) as server:
        server.starttls()
        server.login(user, os.environ.get("SMTP_PASS", ""))
        server.send_message(msg)
    log.info("email notification sent")


_SENDERS = {
    "stdout": _send_stdout,
    "pushover": _send_pushover,
    "telegram": _send_telegram,
    "email": _send_email,
}

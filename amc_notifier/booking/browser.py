"""Persistent Playwright browser session for amctheatres.com.

Uses a persistent Chromium profile so you sign in once (interactively, via
`amc-notifier login`) and every later booking reuses that session — including
whatever 2FA / bot-check state the site set. Headed mode is the default
because AMC sits behind bot protection that flags headless browsers.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from ..config import BrowserConfig, DEFAULT_HOME

log = logging.getLogger("amc.browser")

AMC_HOME = "https://www.amctheatres.com"
SCREENSHOT_DIR = DEFAULT_HOME / "screenshots"


class BrowserSession:
    """Owns the Playwright lifecycle around one persistent context."""

    def __init__(self, config: BrowserConfig):
        self.config = config
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None

    @property
    def started(self) -> bool:
        return self._context is not None

    async def start(self) -> BrowserContext:
        if self._context is not None:
            return self._context
        self.config.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        launch_kwargs = dict(
            user_data_dir=str(self.config.profile_dir),
            headless=self.config.headless,
            viewport={"width": 1440, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            # Real Chrome beats bundled Chromium against bot checks.
            self._context = await self._pw.chromium.launch_persistent_context(
                channel="chrome", **launch_kwargs
            )
        except Exception:
            log.warning("system Chrome not available, falling back to bundled Chromium "
                        "(run `uv run playwright install chromium` if this fails too)")
            self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)
        log.info("browser started (profile: %s)", self.config.profile_dir)
        return self._context

    async def page(self) -> Page:
        context = await self.start()
        return await context.new_page()

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    async def is_logged_in(self, page: Page) -> bool:
        """Heuristic: the account menu is only rendered for signed-in users."""
        for pattern in ("a[href*='/account']", "[data-testid*='account']", "text=/sign out/i"):
            try:
                if await page.locator(pattern).first.is_visible(timeout=2000):
                    return True
            except Exception:
                continue
        return False


async def screenshot(page: Page, label: str) -> Path | None:
    """Best-effort screenshot into ~/.amc-notifier/screenshots for debugging."""
    try:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SCREENSHOT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{label}.png"
        await page.screenshot(path=str(path), full_page=True)
        log.info("screenshot saved: %s", path)
        return path
    except Exception:
        log.exception("screenshot failed")
        return None


async def interactive_login(config: BrowserConfig) -> None:
    """Open a headed browser on the AMC sign-in page and wait for the user to
    finish signing in themselves. We never touch credentials."""
    headed_config = BrowserConfig(
        profile_dir=config.profile_dir,
        headless=False,
        confirm_timeout=config.confirm_timeout,
        prewarm=config.prewarm,
    )
    session = BrowserSession(headed_config)
    try:
        page = await session.page()
        await page.goto(f"{AMC_HOME}/account/sign-in", wait_until="domcontentloaded")
        print(
            "\nA browser window is open. Sign in to your AMC account there\n"
            "(including any 2FA). This tool never sees your password — the\n"
            "session is saved in the browser profile.\n"
        )
        for _ in range(600):  # up to 10 minutes
            await page.wait_for_timeout(1000)
            if await session.is_logged_in(page):
                print("Signed in. Session saved — you're ready to book.")
                return
        print("Timed out waiting for sign-in. Run `amc-notifier login` again.")
    finally:
        await session.close()

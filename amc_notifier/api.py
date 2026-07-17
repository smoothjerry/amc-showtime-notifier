"""Async client for the AMC v2 vendor API (api.amctheatres.com)."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any

import httpx

from .models import Showtime

log = logging.getLogger("amc.api")

BASE_URL = "https://api.amctheatres.com"


class AmcApiError(Exception):
    pass


class AmcApi:
    def __init__(self, vendor_key: str, timeout: float = 10.0):
        if not vendor_key:
            raise AmcApiError(
                "AMC_VENDOR_KEY is not set. Register at https://developers.amctheatres.com/ "
                "and export AMC_VENDOR_KEY (or put it in .env)."
            )
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"X-AMC-Vendor-Key": vendor_key, "Accept": "application/json"},
            timeout=timeout,
            http2=True,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(3):
            try:
                resp = await self._client.get(path, params=params)
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise AmcApiError(f"network error for {path}: {e}") from e
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                log.warning("rate limited on %s, sleeping %.1fs", path, retry_after)
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code >= 400:
                raise AmcApiError(f"AMC API {resp.status_code} for {path}: {resp.text[:200]}")
            return resp.json()
        raise AmcApiError(f"giving up on {path} after retries")

    async def showtimes(self, theatre_id: int, day: date) -> list[Showtime]:
        """All showtimes for a theatre on a date, following pagination."""
        date_str = f"{day.month}-{day.day}-{day.year}"  # AMC expects M-D-YYYY
        results: list[Showtime] = []
        page = 1
        while True:
            data = await self._get(
                f"/v2/theatres/{theatre_id}/showtimes/{date_str}",
                params={"page-number": page, "page-size": 100},
            )
            records = (data.get("_embedded") or {}).get("showtimes") or []
            for rec in records:
                st = Showtime.from_api(rec, theatre_id)
                if st is not None:
                    results.append(st)
            if "next" in (data.get("_links") or {}) and records:
                page += 1
            else:
                return results

    async def find_theatres(self, **params: Any) -> list[dict[str, Any]]:
        """Search theatres, e.g. find_theatres(city="New York", state="NY")."""
        data = await self._get("/v2/theatres", params={k.replace("_", "-"): v for k, v in params.items()})
        return (data.get("_embedded") or {}).get("theatres") or []

    async def showtime(self, showtime_id: int) -> Showtime | None:
        data = await self._get(f"/v2/showtimes/{showtime_id}")
        theatre_id = data.get("theatreId") or 0
        return Showtime.from_api(data, int(theatre_id))

"""Matching showtimes against watch rules."""

from __future__ import annotations

from .config import WatchRule
from .models import Showtime


def matches(rule: WatchRule, showtime: Showtime) -> bool:
    if showtime.is_sold_out:
        return False
    if not rule.movie_matches(showtime.movie_name):
        return False
    if rule.theatre_ids and showtime.theatre_id not in rule.theatre_ids:
        return False

    if rule.formats:
        wanted = set(rule.formats)
        want_standard = "standard" in wanted
        wanted.discard("standard")
        has_wanted_premium = bool(wanted & showtime.formats)
        if not has_wanted_premium and not (want_standard and showtime.is_standard()):
            return False

    d = showtime.when_local.date()
    if rule.date_from and d < rule.date_from:
        return False
    if rule.date_to and d > rule.date_to:
        return False
    if rule.days and showtime.when_local.weekday() not in rule.days:
        return False

    t = showtime.when_local.time()
    if rule.time_after and t < rule.time_after:
        return False
    if rule.time_before and t > rule.time_before:
        return False

    return True


def matching_rules(rules: tuple[WatchRule, ...], showtime: Showtime) -> list[WatchRule]:
    return [r for r in rules if matches(r, showtime)]

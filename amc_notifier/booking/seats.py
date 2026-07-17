"""Seat selection: pure scoring logic over a parsed seat map.

The browser layer parses the seat map into Seat objects; this module decides
which ones to take. Kept free of Playwright so it can be unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import SeatPreference


@dataclass(frozen=True)
class Seat:
    row: str  # row label, e.g. "F"
    number: int  # seat number within the row
    available: bool
    kind: str = "seat"  # "seat" | "wheelchair" | "companion"


def pick_seats(seats: list[Seat], count: int, pref: SeatPreference) -> list[Seat]:
    """Choose `count` seats. Returns [] if nothing acceptable exists.

    Rows are ordered front-to-back by their label (AMC rows are lettered from
    the screen). Preference: an adjacent run of `count` standard seats, in a
    row near pref.row_target, centered within the row.
    """
    rows: dict[str, list[Seat]] = {}
    for s in seats:
        rows.setdefault(s.row, []).append(s)
    row_labels = sorted(rows.keys())
    if not row_labels:
        return []

    n_rows = len(row_labels)
    candidates: list[tuple[float, list[Seat]]] = []

    for row_idx, label in enumerate(row_labels):
        # Skip the front rows unless the auditorium is so small that doing so
        # would leave nothing to choose from.
        if row_idx < pref.avoid_front_rows and n_rows > pref.avoid_front_rows:
            continue
        row_seats = sorted(rows[label], key=lambda s: s.number)
        numbers = [s.number for s in row_seats]
        row_center = (min(numbers) + max(numbers)) / 2

        # Row score: distance from the target depth, 0 = perfect.
        row_frac = row_idx / max(n_rows - 1, 1)
        row_penalty = abs(row_frac - pref.row_target)

        for run in _adjacent_runs(row_seats):
            if len(run) < count:
                continue
            # Slide a window of `count` over the run; prefer centered windows.
            for start in range(len(run) - count + 1):
                window = run[start : start + count]
                window_center = (window[0].number + window[-1].number) / 2
                span = max(max(numbers) - min(numbers), 1)
                center_penalty = abs(window_center - row_center) / span
                candidates.append((row_penalty * 2.0 + center_penalty, window))

    if candidates:
        candidates.sort(key=lambda c: c[0])
        return candidates[0][1]

    if pref.adjacent:
        return []

    # Fallback: best individual seats anywhere, party may be split.
    scored: list[tuple[float, Seat]] = []
    for row_idx, label in enumerate(row_labels):
        row_frac = row_idx / max(n_rows - 1, 1)
        row_penalty = abs(row_frac - pref.row_target)
        for s in rows[label]:
            if s.available and s.kind == "seat":
                scored.append((row_penalty, s))
    scored.sort(key=lambda c: c[0])
    picked = [s for _, s in scored[:count]]
    return picked if len(picked) == count else []


def _adjacent_runs(row_seats: list[Seat]) -> list[list[Seat]]:
    """Split a sorted row into runs of consecutively-numbered available seats."""
    runs: list[list[Seat]] = []
    current: list[Seat] = []
    for s in row_seats:
        usable = s.available and s.kind == "seat"
        if usable and (not current or s.number == current[-1].number + 1):
            current.append(s)
        else:
            if current:
                runs.append(current)
            current = [s] if usable else []
    if current:
        runs.append(current)
    return runs

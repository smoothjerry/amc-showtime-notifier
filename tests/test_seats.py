from amc_notifier.booking.seats import Seat, pick_seats
from amc_notifier.config import SeatPreference


def grid(rows: str, cols: int, taken: set[tuple[str, int]] = frozenset()) -> list[Seat]:
    return [
        Seat(row=r, number=c, available=(r, c) not in taken)
        for r in rows
        for c in range(1, cols + 1)
    ]


def test_picks_adjacent_centered_block():
    seats = grid("ABCDEFGH", 10)
    picked = pick_seats(seats, 3, SeatPreference())
    assert len(picked) == 3
    rows = {s.row for s in picked}
    assert len(rows) == 1  # same row
    nums = sorted(s.number for s in picked)
    assert nums == list(range(nums[0], nums[0] + 3))  # adjacent
    # centered-ish in a 10-wide row and near 65% depth in 8 rows (row F, idx 5)
    assert picked[0].row == "F"
    assert 4 <= nums[0] <= 5


def test_avoids_front_rows():
    # Only rows A and B exist beyond the block in row A
    seats = grid("ABC", 6)
    picked = pick_seats(seats, 2, SeatPreference(avoid_front_rows=2))
    assert picked and picked[0].row == "C"


def test_respects_taken_seats():
    taken = {("F", n) for n in range(3, 9)}  # break up row F
    seats = grid("ABCDEFGH", 10, taken)
    picked = pick_seats(seats, 3, SeatPreference())
    assert len(picked) == 3
    assert all(s.available for s in picked)
    assert not any((s.row, s.number) in taken for s in picked)


def test_no_adjacent_block_returns_empty_when_required():
    # every other seat taken -> no runs of 2
    taken = {(r, c) for r in "ABCD" for c in range(1, 9, 2)}
    seats = grid("ABCD", 8, taken)
    assert pick_seats(seats, 2, SeatPreference(adjacent=True, avoid_front_rows=0)) == []


def test_split_fallback_when_adjacent_not_required():
    taken = {(r, c) for r in "ABCD" for c in range(1, 9, 2)}
    seats = grid("ABCD", 8, taken)
    picked = pick_seats(seats, 2, SeatPreference(adjacent=False, avoid_front_rows=0))
    assert len(picked) == 2
    assert all(s.available for s in picked)


def test_wheelchair_seats_not_taken():
    seats = [
        Seat(row="C", number=n, available=True, kind="wheelchair" if n <= 4 else "seat")
        for n in range(1, 9)
    ]
    picked = pick_seats(seats, 2, SeatPreference(avoid_front_rows=0))
    assert picked
    assert all(s.kind == "seat" for s in picked)


def test_not_enough_seats():
    seats = grid("A", 2)
    assert pick_seats(seats, 3, SeatPreference(avoid_front_rows=0)) == []

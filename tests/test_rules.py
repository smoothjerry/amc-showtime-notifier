from datetime import date, datetime, time

from amc_notifier.config import TicketOrder, WatchRule
from amc_notifier.models import Showtime
from amc_notifier.rules import matches


def make_showtime(**overrides) -> Showtime:
    defaults = dict(
        id=1,
        theatre_id=610,
        movie_name="Dune: Part Three",
        movie_id=99,
        when_local=datetime(2026, 12, 18, 19, 30),  # a Friday
        auditorium="7",
        formats=frozenset({"imax", "laser"}),
        is_sold_out=False,
        purchase_url=None,
    )
    defaults.update(overrides)
    return Showtime(**defaults)


def make_rule(**overrides) -> WatchRule:
    defaults = dict(name="test", movie="dune", tickets=TicketOrder())
    defaults.update(overrides)
    return WatchRule(**defaults)


def test_substring_match_case_insensitive():
    assert matches(make_rule(movie="DUNE"), make_showtime())
    assert not matches(make_rule(movie="wicked"), make_showtime())


def test_regex_match():
    rule = make_rule(movie=r"/dune.*(three|3)/")
    assert matches(rule, make_showtime())
    assert not matches(rule, make_showtime(movie_name="Dune: Part Two"))


def test_sold_out_never_matches():
    assert not matches(make_rule(), make_showtime(is_sold_out=True))


def test_theatre_filter():
    rule = make_rule(theatre_ids=frozenset({2310}))
    assert not matches(rule, make_showtime(theatre_id=610))
    assert matches(rule, make_showtime(theatre_id=2310))


def test_format_filter():
    assert matches(make_rule(formats=frozenset({"imax"})), make_showtime())
    assert not matches(make_rule(formats=frozenset({"dolby"})), make_showtime())
    # any-of semantics
    assert matches(make_rule(formats=frozenset({"dolby", "imax"})), make_showtime())


def test_standard_format():
    plain = make_showtime(formats=frozenset())
    assert matches(make_rule(formats=frozenset({"standard"})), plain)
    assert not matches(make_rule(formats=frozenset({"standard"})), make_showtime())
    # standard-or-imax accepts both
    either = make_rule(formats=frozenset({"standard", "imax"}))
    assert matches(either, plain)
    assert matches(either, make_showtime())


def test_date_window():
    rule = make_rule(date_from=date(2026, 12, 17), date_to=date(2026, 12, 19))
    assert matches(rule, make_showtime())
    assert not matches(rule, make_showtime(when_local=datetime(2026, 12, 20, 19, 0)))


def test_weekday_filter():
    assert matches(make_rule(days=frozenset({4})), make_showtime())  # Friday
    assert not matches(make_rule(days=frozenset({5})), make_showtime())


def test_time_window():
    rule = make_rule(time_after=time(18, 0), time_before=time(22, 0))
    assert matches(rule, make_showtime())
    assert not matches(rule, make_showtime(when_local=datetime(2026, 12, 18, 23, 0)))
    assert not matches(rule, make_showtime(when_local=datetime(2026, 12, 18, 11, 0)))

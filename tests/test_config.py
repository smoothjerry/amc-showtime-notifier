from datetime import date, time
from pathlib import Path

import pytest

from amc_notifier.config import ConfigError, load_config

GOOD = """
theatres:
  - id: 610
    name: AMC Lincoln Square 13
poll:
  interval: 120
  days_ahead: 7
  burst_windows:
    - days: [wed]
      start: "10:00"
      end: "17:00"
      interval: 1.5
watches:
  - name: imax-dune
    movie: dune
    formats: [IMAX]
    days: [Fri, sat]
    time_after: "18:00"
    dates: {from: 2026-12-17, to: 2026-12-19}
    tickets: {alist: 1, adult: 2}
    book: confirm
notify:
  methods: [stdout, pushover]
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(text)
    return p


def test_load_good_config(tmp_path):
    cfg = load_config(write(tmp_path, GOOD))
    assert cfg.theatres[0].id == 610
    assert cfg.poll.interval == 120
    w = cfg.poll.burst_windows[0]
    assert w.days == frozenset({2}) and w.interval == 1.5
    assert w.contains(2, time(12, 0))
    assert not w.contains(3, time(12, 0))
    rule = cfg.watches[0]
    assert rule.formats == frozenset({"imax"})
    assert rule.days == frozenset({4, 5})
    assert rule.date_from == date(2026, 12, 17)
    assert rule.tickets.total == 3
    assert rule.book == "confirm"
    assert cfg.notify.methods == ("stdout", "pushover")


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")


def test_requires_theatres(tmp_path):
    with pytest.raises(ConfigError, match="theatre"):
        load_config(write(tmp_path, "watches: []"))


def test_rejects_unknown_rule_theatre(tmp_path):
    bad = GOOD + "\n"
    bad = bad.replace("movie: dune", "movie: dune\n    theatres: [9999]")
    with pytest.raises(ConfigError, match="9999"):
        load_config(write(tmp_path, bad))


def test_rejects_bad_book_mode(tmp_path):
    with pytest.raises(ConfigError, match="book"):
        load_config(write(tmp_path, GOOD.replace("book: confirm", "book: yolo")))


def test_rejects_multiple_alist_when_booking(tmp_path):
    with pytest.raises(ConfigError, match="A-List"):
        load_config(write(tmp_path, GOOD.replace("{alist: 1, adult: 2}", "{alist: 2}")))


def test_rejects_bad_day(tmp_path):
    with pytest.raises(ConfigError, match="unknown day"):
        load_config(write(tmp_path, GOOD.replace("[Fri, sat]", "[frizday]")))

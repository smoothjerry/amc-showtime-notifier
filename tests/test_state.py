from datetime import datetime, timedelta

from amc_notifier.state import StateStore


def test_roundtrip(tmp_path):
    path = tmp_path / "state.json"
    store = StateStore(path)
    assert store.is_empty
    assert store.is_new(111)

    store.mark_seen(111)
    store.record_booking("rule-a", 111)
    store.save()

    reloaded = StateStore(path)
    assert not reloaded.is_empty
    assert not reloaded.is_new(111)
    assert reloaded.is_new(222)
    assert reloaded.bookings_for("rule-a") == [111]
    assert reloaded.bookings_for("rule-b") == []


def test_prune_drops_old_entries(tmp_path):
    store = StateStore(tmp_path / "state.json")
    store.mark_seen(1, datetime.now() - timedelta(days=90))
    store.mark_seen(2)
    store.prune(older_than_days=45)
    assert store.is_new(1)
    assert not store.is_new(2)


def test_corrupt_file_starts_fresh(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json")
    store = StateStore(path)
    assert store.is_empty
    store.mark_seen(5)
    store.save()
    assert not StateStore(path).is_new(5)

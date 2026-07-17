from amc_notifier.models import Showtime


def test_from_api_full_record():
    record = {
        "id": 123456,
        "movieId": 42,
        "movieName": "Dune: Part Three",
        "showDateTimeLocal": "2026-12-18T19:30:00",
        "auditorium": 7,
        "attributes": [
            {"code": "IMAXWITHLASER", "name": "IMAX with Laser at AMC"},
            {"code": "RESERVEDSEATING", "name": "Reserved Seating"},
        ],
        "isSoldOut": False,
        "purchaseUrl": "https://www.amctheatres.com/x",
    }
    st = Showtime.from_api(record, theatre_id=610)
    assert st is not None
    assert st.id == 123456
    assert st.formats == frozenset({"imax", "laser"})
    assert st.date_key == "2026-12-18"
    assert st.time_str == "19:30"
    assert not st.is_standard()
    assert st.purchase_url == "https://www.amctheatres.com/x"


def test_from_api_minimal_and_broken_records():
    assert Showtime.from_api({}, 610) is None
    assert Showtime.from_api({"id": 1}, 610) is None
    assert Showtime.from_api({"id": 1, "showDateTimeLocal": "garbage"}, 610) is None

    st = Showtime.from_api({"id": 1, "showDateTimeLocal": "2026-01-02T10:00:00"}, 610)
    assert st is not None
    assert st.movie_name == "Unknown"
    assert st.is_standard()
    assert st.format_label() == "Standard"


def test_premium_format_field_fallback():
    st = Showtime.from_api(
        {"id": 1, "showDateTimeLocal": "2026-01-02T10:00:00", "premiumFormat": "Dolby Cinema"},
        610,
    )
    assert st is not None
    assert "dolby" in st.formats

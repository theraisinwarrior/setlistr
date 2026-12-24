import pandas as pd
import pytest

from scripts.refresh_attendance import build_attendance, check_not_shrunk
from services.setlistfm import SetlistFmError


def _setlist(date, artist, venue, city="New York", songs=("A",), url=None):
    return {
        "eventDate": date, "url": url or f"https://setlist.fm/{artist}-{date}",
        "artist": {"name": artist, "mbid": "m"},
        "venue": {"name": venue, "city": {"name": city, "stateCode": "NY",
                                          "coords": {"lat": 40.7, "long": -74.0},
                                          "country": {"code": "US"}}},
        "sets": {"set": [{"song": [{"name": s} for s in songs] + [{"name": "Intro", "tape": True}]}]},
    }


def test_build_keeps_hand_fixed_coords_and_sorts_newest_first():
    old = pd.DataFrame([{"venue": "Webster Hall", "city": "New York", "lat": 40.73, "long": -73.98}])
    coords = pd.DataFrame([{"venue": "Radio City Music Hall", "city": "New York",
                            "lat": 40.76, "long": -73.98}])
    df = build_attendance([_setlist("01-10-2026", "Buddy Guy", "Radio City Music Hall"),
                           _setlist("08-12-2026", "Jalen Ngonda", "Webster Hall", songs=("X", "Y"))],
                          old, coords)
    assert list(df["artist"]) == ["Jalen Ngonda", "Buddy Guy"]
    assert df.loc[0, ["lat", "long"]].tolist() == [40.73, -73.98]
    assert df.loc[1, ["lat", "long"]].tolist() == [40.76, -73.98]
    assert df.loc[0, "song_count"] == 2  # tape entry not counted
    assert "covers" in df.columns


def test_build_with_no_saved_files():
    df = build_attendance([_setlist("01-10-2026", "A", "Somewhere")], pd.DataFrame(), pd.DataFrame())
    assert len(df) == 1 and df.loc[0, "lat"] == 40.7


def test_refuses_to_overwrite_after_a_partial_pull():
    old = pd.DataFrame({"url": range(20)})
    check_not_shrunk(pd.DataFrame({"url": range(18)}), old)  # small drop is fine
    with pytest.raises(SetlistFmError):
        check_not_shrunk(pd.DataFrame({"url": range(10)}), old)

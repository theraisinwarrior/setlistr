"""Predict the Setlist. Runs from saved fixtures only (no network)."""
import csv
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from analytics import predict as P
from services.setlistfm import compact_setlist_detail_page

FIX = Path(__file__).parent / "fixtures"

# LCD Soundsystem, Knockdown Center, 2026-12-13. Not in the tuning CSV (it ends 2026-12-12).
LCD_2026_12_13 = [
    "Oh Baby", "Disco Infiltrator", "You Wanted a Hit", "Tribulations", "Tonite", "I Can Change",
    "new body rhumba", "x-ray eyes", "Yr City's a Sucker", "Time to Get Away", "Someone Great",
    "Losing My Edge", "Home", "North American Scum", "Pow Pow", "Dance Yrself Clean",
    "New York I Love You but You're Bringing Me Down", "O Superman", "All My Friends",
]


@pytest.fixture(scope="module")
def lcd():
    with open(FIX / "lcd_soundsystem_song_dates.csv", encoding="utf-8") as f:
        return P.shows_from_song_dates(csv.DictReader(f))


@pytest.fixture(scope="module")
def page():
    return compact_setlist_detail_page(json.loads((FIX / "setlistfm_artist_setlists_page.json").read_text()))


def _show(day, songs, encore=()):
    return {"date": day, "venue": "", "url": "",
            "songs": [(P.song_id(s), s, s in encore) for s in songs]}


# ---------------------------------------------------------------- names and cleaning

@pytest.mark.parametrize("raw, base", [
    ("45:33 Part One", "45:33"), ("45:33 Part Two", "45:33"), ("45:33 (Part One/Two)", "45:33"),
    ("45:33 Pt. 2", "45:33"), ("Smooth Operator, Part II", "Smooth Operator"),
    ("Part Time Lover", "Part Time Lover"), ("Party One", "Party One"), ("Part 2", "Part 2"),
])
def test_multi_part_songs_fold_into_one(raw, base):
    assert P.base_title(raw) == base


def test_name_variants_match():
    assert P.song_id("New York, I Love You but You're Bringing Me Down") == \
        P.song_id("New York I Love You But You're Bringing Me Down")
    assert P.song_id("Song C (Live)") == P.song_id("song c")


def test_compact_page_keeps_order_and_encores_and_drops_tape(page):
    show = page["shows"][1]
    assert show["date"] == "12-12-2026" and show["venue"] == "Test Hall"
    assert [s["encore"] for s in show["sets"]] == [False, True]
    assert show["sets"][0]["songs"][0]["name"] == "Opener"  # the tape intro is gone
    assert page["shows"][0]["sets"] == []                   # future show, no songs


def test_clean_shows_skips_future_empty_and_partial_and_counts_once(page):
    shows = P.clean_shows([page], before=date(2026, 12, 15))
    assert [s["date"].day for s in shows] == [12, 11, 10, 8]  # 20th is empty, 9th is a snippet
    dec10 = next(s for s in shows if s["date"].day == 10)
    assert [n for _, n, _ in dec10["songs"]] == ["Opener", "Song B", "Song D", "Song E", "Closer"]


def test_only_shows_before_the_target_date(page):
    shows = P.clean_shows([page], before=date(2026, 12, 11))
    assert all(s["date"] < date(2026, 12, 11) for s in shows)
    assert [s["date"].day for s in shows] == [10, 8]


def test_csv_fixture_merges_45_33(lcd):
    assert len(lcd) == 99
    ids = {sid for s in lcd for sid, _, _ in s["songs"]}
    assert P.song_id("45:33") in ids and "4533partone" not in ids


# ---------------------------------------------------------------- scoring

def test_streak_lifts_a_new_staple():
    # "New" joined 12 shows ago after 88 shows without it; "Old" is played 80% of the time.
    shows = []
    for i in range(100):
        songs = ["Old"] if i % 5 else []
        if i < 12:
            songs.append("New")
        shows.append(_show(date(2026, 1, 1).fromordinal(date(2026, 12, 1).toordinal() - i), songs + ["X", "Y"]))
    orig = {r["song"]: r for r in P.predict(shows, P.ORIGINAL)}
    tuned = {r["song"]: r for r in P.predict(shows, P.DEFAULT)}
    assert orig["New"]["streak"] == 12
    assert tuned["New"]["score"] > orig["New"]["score"]
    assert tuned["New"]["score"] >= 13 / 14 - 1e-9
    assert tuned["New"]["trend"] == "⬆️ Up"


def test_roles_from_song_order(page):
    rows = {r["song"]: r for r in P.predict(P.clean_shows([page], before=date(2026, 12, 13)))}
    assert rows["Opener"]["role"].startswith("Likely opener (3/4)")
    assert rows["Closer"]["role"] == "Likely closer (4/4), Encore (4/4)"
    assert rows["Song E"]["role"] == "Encore (3/4)"  # in the encore at 3 of the 4 shows
    assert rows["Song B"]["role"] == ""


def test_expected_song_count_is_recent_median(page):
    shows = P.clean_shows([page], before=date(2026, 12, 13))
    assert P.expected_song_count(shows) == 6  # 5, 6, 6, 7


# ---------------------------------------------------------------- backtest

def test_backtest_uses_only_earlier_dates():
    # Two sets on the same night: the early set must not leak into the late set's prediction.
    shows = [_show(date(2026, 3, 2), ["A", "Debut"]), _show(date(2026, 3, 2), ["A", "Debut"])]
    shows += [_show(date(2026, 3, 1).fromordinal(date(2026, 3, 1).toordinal() - i), ["A", "B"])
              for i in range(20)]
    result = P.backtest(shows, P.DEFAULT, targets=[0, 1])
    assert [r["hits"] for r in result["shows"]] == [1, 1]  # "Debut" was never seen before


def test_lcd_2026_12_13_holdout(lcd):
    """The real show, predicted from the 99 earlier shows (it isn't in the tuning data)."""
    assert all(s["date"] < date(2026, 12, 13) for s in lcd)
    rows = P.predict(lcd, P.DEFAULT)
    result = P.compare_actual(rows, LCD_2026_12_13)
    actual = {P.song_id(n) for n in LCD_2026_12_13}
    assert result["n"] == 19
    assert result["hits"] == len({r["id"] for r in rows[:19]} & actual)
    assert "Disco Infiltrator" in result["hit"]  # the new staple the streak rule is for
    original = P.compare_actual(P.predict(lcd, P.ORIGINAL), LCD_2026_12_13)
    assert result["hits"] >= original["hits"]


def test_tune_holds_out_newest_shows_and_beats_baseline(lcd):
    grid = [P.BASELINE, P.ORIGINAL, P.DEFAULT]
    r = P.tune(lcd, grid=grid)
    assert max(r["train"]) < min(r["test"])  # tuning only sees older shows
    assert r["chosen"] == P.DEFAULT
    assert r["test_rates"]["tuned"] > r["test_rates"]["baseline"]


def test_tune_falls_back_to_baseline_when_not_better(lcd):
    r = P.tune(lcd, grid=[P.BASELINE, P.Weights(0, 0, 1)])  # overall rate only, worse held out
    assert r["chosen"] == P.BASELINE


def test_calibration_is_monotone_and_needs_enough_shows(lcd):
    full = P.backtest(lcd, P.DEFAULT)
    points = P.calibrate(full)
    chances = [c for _, c in points]
    assert chances == sorted(chances)
    assert 0 <= P.apply_calibration(points, 0.5) <= 1
    few = dict(full, shows=full["shows"][:5])
    assert P.calibrate(few) is None


# ---------------------------------------------------------------- tour bias

def _tour_history():
    """46 shows, newest first: 6 on a new tour that rotates in new songs M-R (each played at
    4 of the 6, so no streak), then 40 on an old tour where G-L were staples."""
    shows, day = [], date(2026, 12, 1).toordinal()
    new = ["M", "N", "O", "P", "Q", "R"]
    for i in range(6):
        rotation = [s for k, s in enumerate(new) if (k + i) % 3 != 0]  # 4 of the 6 each night
        shows.append(dict(_show(date.fromordinal(day - i), list("ABCDEF") + rotation), tour="New Tour"))
    for i in range(6, 46):
        shows.append(dict(_show(date.fromordinal(day - i), list("ABCDEFGHIJKL")), tour="Old Tour"))
    return shows


def test_compact_page_keeps_tour_name(page):
    assert page["shows"][1]["tour"] == "Test Tour 2026"
    assert P.clean_shows([page], before=date(2026, 12, 13))[0]["tour"] == "Test Tour 2026"


def test_tour_weights():
    assert list(P.tour_weights(["A", "A", "B"], 0.25)) == [1, 1, 0.25]
    assert list(P.tour_weights(["", "A", "B"], 0.0)) == [1, 1, 1]  # no tour name: no bias
    assert list(P.tour_weights(["A", "B"], 1.0)) == [1, 1]


def test_tour_bias_ranks_new_tour_songs_higher():
    shows = _tour_history()
    def rank(rows, song):
        return [r["song"] for r in rows].index(song)
    equal = P.predict(shows, P.DEFAULT)
    lean = P.predict(shows, P.DEFAULT, tour_weight=P.TOUR_LEAN)
    only = P.predict(shows, P.DEFAULT, tour_weight=0.0)
    assert rank(equal, "M") > rank(equal, "G")   # old staples still win when all tours count
    assert rank(only, "M") < 12 and "G" not in [r["song"] for r in only]
    assert lean[rank(lean, "M")]["score"] > equal[rank(equal, "M")]["score"]
    assert only[0]["shows"] == 6                  # the table only counts this tour's shows


def test_tour_bias_in_backtest_uses_the_earlier_shows_tour():
    shows = _tour_history()
    targets = [0, 1, 2]  # new-tour shows that have earlier new-tour shows to learn from
    equal = P.backtest(shows, P.DEFAULT, targets=targets)
    only = P.backtest(shows, P.DEFAULT, targets=targets, tour_weight=0.0)
    assert only["hits"] > equal["hits"]
    # The first show of the new tour is predicted from the old tour (its own tour isn't known yet).
    first = P.backtest(shows, P.DEFAULT, targets=[5], tour_weight=0.0)
    assert first["hits"] == P.backtest(shows, P.DEFAULT, targets=[5])["hits"]


# ---------------------------------------------------------------- recent window (Auto)

@pytest.fixture(scope="module")
def joseph():
    """Joseph (band from Portland, OR): 8 compact API pages saved 2026-12-25. Sparse history:
    about 50 full setlists from 2022 to 2026."""
    data = json.loads((FIX / "joseph_setlists.json").read_text())
    return P.clean_shows(data["pages"])


def test_window_sets_the_recent_column(lcd):
    rows = P.predict(lcd, replace(P.DEFAULT, window=3))
    assert rows[0]["last12_n"] == 3
    assert P.predict(lcd)[0]["last12_n"] == 12


def test_auto_window_keeps_12_for_lcd(lcd):
    r = P.choose_window(lcd, targets=P.backtest_targets(lcd, P.LOOKBACK, 40))
    assert r["window"] == 12 and r["weights"].window == 12
    assert r["pick_n"] + r["test_n"] == 40


def test_auto_window_picks_3_for_joseph_and_it_holds_up(joseph):
    targets = P.backtest_targets(joseph, P.LOOKBACK, 40)
    r = P.choose_window(joseph, targets=targets)
    assert r["window"] == 3
    # The pick only used older shows; on the newest ones it still beats the old fixed 12.
    test, pick = targets[:r["test_n"]], targets[r["test_n"]:]
    assert min(joseph[t]["date"] for t in test) > max(joseph[t]["date"] for t in pick)
    assert r["test_rates"][3] > r["test_rates"][12]


def test_auto_window_ties_keep_the_first_option():
    shows = [_show(date.fromordinal(date(2026, 6, 1).toordinal() - i), ["A", "B", "C"]) for i in range(30)]
    assert P.choose_window(shows)["window"] == P.WINDOW_OPTIONS[0] == 12

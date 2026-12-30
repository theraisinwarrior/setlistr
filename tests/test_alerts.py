"""analytics/alerts.py: headline filtering, SeatGeek matching, what's new, pruning, the email. No network."""
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analytics.alerts import (CHECKED, PRESALE, SHOW, TOUR, artists_to_csv, build_email, found_to_csv,
                              headline_kind, mark_checked, new_finds, news_finds, news_query,
                              parse_artists, parse_found, parse_news_feed, prune, recent_finds,
                              show_finds)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
FEED = (Path(__file__).parent / "fixtures" / "google_news_u2.xml").read_text(encoding="utf-8")


def test_feed_parsing_moves_outlet_out_of_title():
    items = parse_news_feed(FEED)
    assert items[0]["source"] == "Rolling Stone"
    assert not items[0]["title"].endswith("Rolling Stone")
    assert items[0]["published"].year == 2026
    assert parse_news_feed("not xml") == []


def test_news_finds_keep_tour_and_presale_drop_noise_old_and_duplicates():
    rows = news_finds("U2", parse_news_feed(FEED), NOW)
    titles = [r["title"] for r in rows]
    assert len(titles) == 2  # duplicate headline, resale/price story, no-artist, old and non-ticket dropped
    kinds = {r["kind"] for r in rows}
    assert kinds == {PRESALE, TOUR}
    assert all("StubHub" not in t and "Baltimore" not in t for t in titles)


def test_presale_only_keeps_just_presale_headlines():
    rows = news_finds("U2", parse_news_feed(FEED), NOW, presale_only=True)
    assert [r["kind"] for r in rows] == [PRESALE]


def test_headline_must_name_the_artist_as_whole_words():
    assert headline_kind("Mt. Joy", "Mt Joy announce 2027 tour") == TOUR
    assert headline_kind("The Strokes", "Strokes add Forest Hills date to tour") == TOUR
    assert headline_kind("The Dip", "Spinach dip recipe for game day tickets") is None
    assert headline_kind("U2", "U2s tour") is None
    assert headline_kind("Taylor Swift", "Taylor Swift verified fan registration opens") == PRESALE
    assert headline_kind("Taylor Swift", "Taylor Swift tickets: how much they cost") is None


def test_news_query_uses_override_and_presale_terms():
    assert news_query("Goose", '"Goose" band').startswith('"Goose" band (')
    assert news_query("U2").startswith('"U2" (tour OR')
    assert "tour OR" not in news_query("Taylor Swift", presale_only=True)
    assert news_query("U2").endswith("when:3d")


def _event(id_, name, day="2027-06-12T19:30:00", status="normal", city="East Rutherford", state="NJ"):
    return {"id": id_, "title": f"{name} with Guests", "url": f"https://seatgeek.com/e/{id_}",
            "datetime_local": day, "status": status, "date_tbd": False,
            "performers": [{"name": name, "primary": True}],
            "venue": {"name": "MetLife Stadium", "city": city, "state": state}}


def test_show_finds_need_exact_act_and_skip_cancelled():
    events = [_event(1, "U2"), _event(2, "U2 Tribute Band"), _event(3, "U2", status="cancelled")]
    rows = show_finds("U2", events)
    assert [r["key"] for r in rows] == ["sg:1"]
    assert rows[0]["event_date"] == "2027-06-12"
    assert rows[0]["venue"] == "MetLife Stadium (East Rutherford, NJ)"
    assert rows[0]["kind"] == SHOW


def test_first_check_is_quiet_then_only_new_items_email():
    found = parse_found("")
    first = [{"artist": "U2", "kind": SHOW, "title": "t", "link": "l", "source": "SeatGeek",
              "event_date": "2027-06-12", "venue": "v", "key": "sg:1"}]
    add, email = new_finds(found, first, NOW)
    assert len(add) == 1 and email == []
    found = pd.DataFrame(add + mark_checked(["U2"], found, NOW))
    assert mark_checked(["U2"], found, NOW) == []

    second = first + [{**first[0], "key": "sg:2"}]
    add, email = new_finds(found, second, NOW)
    assert [r["key"] for r in add] == ["sg:2"] and [r["key"] for r in email] == ["sg:2"]


def test_prune_drops_old_news_keeps_upcoming_shows_and_tracked_markers():
    old = "2026-08-01T00:00:00Z"
    found = pd.DataFrame([
        {"found_at": old, "artist": "U2", "kind": TOUR, "title": "x", "link": "", "source": "",
         "event_date": "", "venue": "", "key": "news:1"},
        {"found_at": old, "artist": "U2", "kind": SHOW, "title": "x", "link": "", "source": "",
         "event_date": "2027-06-12", "venue": "", "key": "sg:1"},
        {"found_at": old, "artist": "U2", "kind": SHOW, "title": "x", "link": "", "source": "",
         "event_date": "2026-09-01", "venue": "", "key": "sg:0"},
        {"found_at": old, "artist": "U2", "kind": CHECKED, "title": "", "link": "", "source": "",
         "event_date": "", "venue": "", "key": "checked:u2"},
        {"found_at": old, "artist": "Gone", "kind": CHECKED, "title": "", "link": "", "source": "",
         "event_date": "", "venue": "", "key": "checked:gone"},
    ])
    out = prune(found, NOW, ["U2"])
    assert list(out["key"]) == ["sg:1", "checked:u2"]


def test_recent_finds_hide_markers_and_sort_newest_first():
    found = pd.DataFrame([
        {"found_at": "2026-12-10T00:00:00Z", "artist": "A", "kind": TOUR, "key": "a"},
        {"found_at": "2026-12-15T00:00:00Z", "artist": "B", "kind": PRESALE, "key": "b"},
        {"found_at": "2026-12-15T00:00:00Z", "artist": "B", "kind": CHECKED, "key": "c"},
    ])
    assert list(recent_finds(found, NOW)["key"]) == ["b", "a"]


def test_email_subject_prefix_and_headline_cap():
    rows = [{"artist": "U2", "kind": TOUR, "title": f"U2 tour story {i}", "link": f"https://x/{i}",
             "source": "Outlet", "event_date": "", "venue": "", "key": str(i)} for i in range(5)]
    rows.append({"artist": "U2", "kind": PRESALE, "title": "U2 presale signup open", "link": "https://p",
                 "source": "U2.com", "event_date": "", "venue": "", "key": "p"})
    subject, text, html = build_email(rows, "https://setlistr.streamlit.app/Alerts")
    assert subject == "Setlistr alert: U2 presale"
    assert "U2 presale signup open" in text and "and 3 more headlines" in text
    assert "<a href='https://p'>" in html


def test_csv_round_trips_and_dedupes_artists():
    df = parse_artists("artist,news_query,news,group\nU2,,,top\nu2,,,top\nGoose,\"\"\"Goose\"\" band\",,top\n")
    assert list(df["artist"]) == ["U2", "Goose"]
    assert parse_artists(artists_to_csv(df)).equals(df)
    assert list(parse_found(found_to_csv(pd.DataFrame())).columns)[0] == "found_at"


def test_seeded_artist_list_top_plus_songkick():
    from analytics.alerts import TOP
    text = (Path(__file__).parent.parent / "alerts_artists.csv").read_text(encoding="utf-8")
    df = parse_artists(text)
    assert (df["group"] == TOP).sum() >= 25  # Alex edits this list on the tab
    assert "The Marcus King Band" not in set(df["artist"])
    assert {"U2", "Queens of the Stone Age", "Foo Fighters", "Harry Styles", "Boston"} <= set(df["artist"])
    assert "Goose (USA)" not in set(df["artist"])
    assert df.loc[df["artist"] == "Boston", "news"].item() == "off"


def test_real_headlines_from_first_live_run():
    """Headlines from the first GitHub run (2026-12-17) that should and shouldn't count."""
    from analytics.alerts import exclusions
    keep = [("Lake Street Dive", "Lake Street Dive Philadelphia tickets on sale with Snacktime"),
            ("Noah Kahan", "Noah Kahan East Rutherford tickets on sale at MetLife Stadium"),
            ("U2", "U2 Reveal North American Dates For 2027 Greatest Show on Earth World Tour"),
            ("LCD Soundsystem", "LCD Soundsystem Announces 12-Show NYC Residency for 2026")]
    drop = [("Mt. Joy", "Noah Kahan's Out of the Blue Festival Returns to Cancún With Hayley Williams, Mt. Joy"),
            ("Foo Fighters", "Garbage announce 2027 UK headline tour around Foo Fighters support dates"),
            ("The Strokes", "The Strokes Set Four Australia Shows for February 2027"),
            ("Noah Kahan", "Noah Kahan Charlotte tickets on sale at Bank of America Stadium"),
            ("Noah Kahan", "L.L. Bean warns of fake Noah Kahan concert scam"),
            ("Queens of the Stone Age", "Photo Gallery: Queens Of The Stone Age (QOTSA) – Afterpay Arena"),
            ("Bruce Springsteen", "True Tickets Partners With Bruce Springsteen Center for American Music")]
    for artist, title in keep:
        assert headline_kind(artist, title) == TOUR, title
    for artist, title in drop:
        assert headline_kind(artist, title) is None, title
    silly = exclusions('"Goose" band -"Silly Goose"')
    assert headline_kind("Goose", "Silly Goose announce US tour", exclude=silly) is None
    assert headline_kind("Goose", "Goose Announces Seven-Date Spring 2027 Tour", exclude=silly) == TOUR


def test_real_headlines_from_songkick_run():
    """Second live run (2026-12-20, all 171 artists): history pieces, other people's stories, abroad."""
    drop = [("Bob Dylan", "Bob Dylan Ended a Long Live Break at George Harrison's 1971 Benefit Show"),
            ("Bruce Springsteen", "Bruce Springsteen's equestrian daughter shows off lavish holiday celebrations"),
            ("The Cure", 'Olivia Rodrigo\'s disappearing dress from her performance of "The Cure" during The Unraveled Tour'),
            ("Lorde", "Charli XCX, RÜFÜS DU SOL, Twenty One Pilots, Lorde Headline Austin City Limits Festival"),
            ("Queens of the Stone Age", "Queens Of The Stone Age - Spark Arena: December 20, 2026"),
            ("Queens of the Stone Age", "Queens of the Stone Age, Pixies Seattle tickets for May 7 show"),
            ("Noah Kahan", "Noah Kahan's Out of the Blue Festival Returns to Cancún With Hayley Williams"),
            ("U2", "U2 at San Siro, ticket rush: up to 1000 euros for VIP packages"),
            ("The Beach Boys", "Al Jardine, Last Surviving Beach Boys Founder, Cancels Tour Dates")]
    keep = [("Gary Clark Jr.", "Gary Clark Jr. Plots 2026 U.S. Headlining Tour"),
            ("John Mayer", "John Mayer Expands 2027 Sphere Residency to 18 Shows"),
            ("Death Cab for Cutie", "Death Cab for Cutie announce 2027 North American tour")]
    for artist, title in drop:
        assert headline_kind(artist, title) is None, title
    for artist, title in keep:
        assert headline_kind(artist, title) == TOUR, title


def test_aliases_and_billing_name_variants_match():
    from analytics.alerts import act_key, news_query, split_aliases
    assert act_key("The Marcus King Band") == act_key("Marcus King Band") == act_key("Marcus King")
    assert act_key("St. Paul & The Broken Bones") == act_key("St. Paul and The Broken Bones")
    assert act_key("Florence + The Machine") == act_key("Florence and the Machine")
    assert act_key("The Band") != act_key("")  # 'The Band' stays a name
    assert act_key("Queens of the Stone Age") != act_key("Queen")
    events = [_event(9, "Nathaniel Rateliff"), _event(8, "Marcus King Band")]
    assert [r["key"] for r in show_finds("Nathaniel Rateliff & The Night Sweats", events,
                                         split_aliases("Nathaniel Rateliff"))] == ["sg:9"]
    assert [r["key"] for r in show_finds("Marcus King", events)] == ["sg:8"]
    assert headline_kind("Nathaniel Rateliff & The Night Sweats", "Nathaniel Rateliff announces 2027 solo tour",
                         aliases=["Nathaniel Rateliff"]) == TOUR
    assert headline_kind("Mumford & Sons", "Mumford and Sons announce 2027 tour") == TOUR
    assert news_query("Nathaniel Rateliff & The Night Sweats", aliases=["Nathaniel Rateliff"]).startswith(
        '("Nathaniel Rateliff & The Night Sweats" OR "Nathaniel Rateliff") (')


def test_upcoming_shows_and_watchlist_row():
    from analytics.alerts import show_watch_row, upcoming_shows
    found = pd.DataFrame([
        {"found_at": "2026-10-01T00:00:00Z", "artist": "Marcus King", "kind": SHOW, "title": "Toy Factory Project",
         "link": "https://sg/1", "source": "SeatGeek", "event_date": "2027-04-16",
         "venue": "Beacon Theatre - New York (New York, NY)", "key": "sg:1"},
        {"found_at": "2026-12-01T00:00:00Z", "artist": "U2", "kind": SHOW, "title": "U2", "link": "",
         "source": "SeatGeek", "event_date": "2026-11-01", "venue": "Old (X, NJ)", "key": "sg:2"},
        {"found_at": "2026-12-01T00:00:00Z", "artist": "U2", "kind": TOUR, "title": "t", "link": "",
         "source": "", "event_date": "", "venue": "", "key": "n"},
    ])
    up = upcoming_shows(found, "2026-12-24")
    assert list(up["key"]) == ["sg:1"]  # found long ago still listed; past show and news left out
    row = show_watch_row(up.iloc[0].to_dict())
    assert row == {"artist": "Marcus King", "date": "2027-04-16", "venue": "Beacon Theatre - New York",
                   "city": "New York", "state": "NY", "on_sale": "", "link": "https://sg/1",
                   "notes": "Toy Factory Project", "status": ""}


def test_hidden_show_leaves_list_but_is_never_new_again():
    from datetime import datetime, timezone
    from analytics.alerts import (FOUND_FIELDS, hide_shows, new_finds, prune, recent_finds, unhide_shows,
                                  upcoming_shows)
    import pandas as pd
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    show = {"found_at": "2026-12-20T08:00:00Z", "artist": "U2", "kind": "show", "title": "U2",
            "link": "https://x", "source": "SeatGeek", "event_date": "2027-06-01", "venue": "MetLife", "key": "sg:1"}
    checked = {f: "" for f in FOUND_FIELDS} | {"artist": "U2", "kind": "checked", "key": "checked:u2"}
    found = pd.DataFrame([show, checked], columns=FOUND_FIELDS)
    found = hide_shows(found, [show], now)
    found = hide_shows(found, [show], now)  # twice is a no-op
    assert (found["kind"] == "hidden").sum() == 1
    assert upcoming_shows(found, "2026-12-24").empty
    assert list(upcoming_shows(found, "2026-12-24", hidden=True)["key"]) == ["sg:1"]
    assert "hidden" not in set(recent_finds(found, now)["kind"])
    # the nightly check sees it again: not added, not emailed
    add, email = new_finds(found, [dict(show)], now)
    assert add == [] and email == []
    # months later, both rows are kept until the show happens
    later = datetime(2027, 5, 1, tzinfo=timezone.utc)
    assert len(prune(found, later, ["U2"])) == 3
    back = unhide_shows(found, ["sg:1"])
    assert list(upcoming_shows(back, "2026-12-24")["key"]) == ["sg:1"]


def test_old_year_headlines_are_skipped():
    from datetime import datetime, timezone
    from analytics.alerts import news_finds, stale_year
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    assert stale_year("Grace Potter announces 2025 North American Tour – ABC22 & FOX44", 2026)
    assert not stale_year("Toy Factory Project Sets Spring 2027 Tour Dates", 2026)
    assert not stale_year("U2 announce 2026-2027 tour", 2026)
    assert not stale_year("Grace Potter announces tour", 2026)
    items = [{"title": "Grace Potter announces 2025 North American Tour – ABC22 & FOX44", "link": "x",
              "source": "ABC22", "published": now}]
    assert news_finds("Grace Potter", items, now) == []


def test_christmas_2026_noise_is_skipped():
    from analytics.alerts import headline_kind as h
    assert h("The Cure", "The Cure Announces Rock En Seine Live Concert Film") is None
    assert h("Elton John", "England: Elton John, baby Geoffrey Boycott and Mike Gatting's alarm clock - "
             "Christmas on tour") is None
    assert h("Kings of Leon", "Kings of Leon Seattle tickets available for September 2027 arena show") is None
    assert h("Leon Bridges", "Leon Bridges Seattle tickets available for August 2027 arena concert") is None
    assert h("Third Eye Blind", "Shaq, Third Eye Blind Headline Arizona Hoops' New Wildcats Live Perks Series") is None
    assert h("Third Eye Blind", "Shaq and Third Eye Blind to headline new Arizona men's basketball event series") is None
    # the real ones from that email still count
    assert h("Leon Bridges", "Leon Bridges New York tickets on sale at Madison Square Garden") == "tour"
    assert h("Lynyrd Skynyrd", "Lynyrd Skynyrd and Foreigner Confirm Co-Headline 2027 \u201cDouble Trouble "
             "Double Vision Tour\u201d") == "tour"
    assert h("Third Eye Blind", "311, Third Eye Blind Set Summer Gods Tour") == "tour"


def test_merge_found_adds_only_new_keys():
    import pandas as pd
    from analytics.alerts import FOUND_FIELDS, merge_found
    row = lambda k, kind="show": {f: "" for f in FOUND_FIELDS} | {"key": k, "kind": kind, "artist": "U2"}
    latest = pd.DataFrame([row("sg:1"), row("hidden:sg:1", "hidden"), row("news:a", "tour")], columns=FOUND_FIELDS)
    ours = pd.DataFrame([row("sg:1"), row("news:b", "tour")], columns=FOUND_FIELDS)
    out = merge_found(latest, ours)
    assert list(out["key"]) == ["sg:1", "hidden:sg:1", "news:a", "news:b"]


def test_past_seasons_and_months_are_stale():
    from analytics.alerts import stale_year as st
    assert st("Bob Dylan Adds Six East Coast Dates to 2026 Summer Tour", 2026, 12)
    assert not st("Bob Dylan Adds Six East Coast Dates to 2026 Summer Tour", 2026, 5)
    assert st("X announces tour starting March 2026", 2026, 12)
    assert not st("X announces tour starting March 2026", 2026, 2)
    assert not st("X sets fall 2026 and spring 2027 dates", 2026, 12)
    assert not st("Lynyrd Skynyrd and Foreigner Confirm Co-Headline 2027 Tour", 2026, 12)
    assert st("X announces 2026 tour", 2026, 12)  # late in the year: an old story
    assert not st("X announces 2026 tour", 2026, 6)  # mid-year: can't tell
    assert not st("X adds December 2026 shows", 2026, 12)
    assert not st("X winter 2026 tour", 2026, 12)


def test_billing_says_who_and_whether_headlining():
    import pandas as pd
    from analytics.alerts import FOUND_FIELDS, billing, fill_billing, merge_found, show_finds
    toy = {"id": 1, "title": "Toy Factory Project", "datetime_local": "2027-04-16T20:00:00",
           "venue": {"name": "Beacon Theatre", "city": "New York", "state": "NY"},
           "performers": [{"name": "Toy Factory Project", "primary": True}]}
    ella = {"id": 2, "title": "Ella Langley with Marcus King and Madeline Edwards",
            "datetime_local": "2027-04-09T19:00:00", "venue": {"name": "Xfinity Mobile Arena"},
            "performers": [{"name": "Ella Langley", "primary": True}, {"name": "Marcus King"},
                           {"name": "Madeline Edwards"}]}
    own = {**toy, "id": 3, "performers": [{"name": "The Marcus King Band", "primary": True}]}
    al = ["Marcus King Band", "Toy Factory Project"]
    assert billing("Marcus King", toy, al) == "as Toy Factory Project · headlining"
    assert billing("Marcus King", ella, al) == "opening for Ella Langley"
    assert billing("Marcus King", own, al) == "headlining"  # 'The ... Band' is the same act
    assert billing("Marcus King", {**ella, "performers": [{"name": "Marcus King"}]}, al) == ""
    rows = show_finds("Marcus King", [toy, ella], al)
    assert [r["billing"] for r in rows] == ["as Toy Factory Project · headlining", "opening for Ella Langley"]
    old = pd.DataFrame([{f: "" for f in FOUND_FIELDS} | {"key": "sg:2", "kind": "show"}], columns=FOUND_FIELDS)
    assert list(fill_billing(old, rows)["billing"]) == ["opening for Ella Langley"]
    ours = pd.DataFrame(rows, columns=FOUND_FIELDS).fillna("")
    assert list(merge_found(old, ours)["billing"]) == ["opening for Ella Langley", "as Toy Factory Project · headlining"]


def test_december_28_noise_is_skipped():
    from analytics.alerts import headline_kind as h
    assert h("U2", "Harry Styles and U2 among the big tours coming to Toronto in 2027") is None
    assert h("U2", "Bono Defends U2\u2019s Premium Ticket Pricing as 2027 Tour Goes on Sale") is None
    assert h("Bob Dylan", "BOB DYLAN FIRED HER BEFORE THE TOUR EVEN BEGAN(720P_HD)") is None
    assert h("Alabama Shakes", "Alabama Shakes Tour 2027: All 12 Listed Dates and Venues") == "tour"


def test_headline_rows_keep_everything_naming_the_artist_for_the_daily_check():
    from analytics.alerts import headline_rows, headlines_to_csv
    items = parse_news_feed(FEED)
    rows = headline_rows("U2", items, NOW)
    filtered = news_finds("U2", items, NOW)
    # a superset of what the keyword filter keeps, each marked with the filter's verdict
    assert len(rows) >= len(filtered)
    assert {r["title"] for r in filtered} <= {r["title"] for r in rows}
    assert {r["filter"] for r in rows} - {"", PRESALE, TOUR} == set()
    assert all("U2" in r["title"] for r in rows)
    assert len({r["title"] for r in rows}) == len(rows)  # duplicates dropped
    text = headlines_to_csv(rows)
    assert text.splitlines()[0] == "published,artist,news,title,source,link,filter"
    assert headlines_to_csv([]).strip() == "published,artist,news,title,source,link,filter"

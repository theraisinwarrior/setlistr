from analytics.paste_setlist import parse_pasted_setlist, parse_setlist_id, setlist_title, setlist_tracks


def songs(tracks):
    return [t["song"] for t in tracks]


def test_setlist_id_from_link_or_bare_id():
    url = "https://www.setlist.fm/setlist/phoebe-bridgers/2023/forest-hills-stadium-queens-ny-63a1b2c3.html"
    assert parse_setlist_id(url) == "63a1b2c3"
    assert parse_setlist_id("  3B5C6C3C ") == "3b5c6c3c"
    assert parse_setlist_id("https://www.setlist.fm/setlists/phoebe-bridgers-1bd6.html") == ""
    assert parse_setlist_id("Motion Sickness") == ""


def test_numbering_headers_and_notes_are_dropped():
    text = """1. Motion Sickness
    2) Kyoto  3:04

    Encore:
    Play Video
    - Garden Song (with Julien Baker)
    • I Know the End"""
    tracks = parse_pasted_setlist(text, "Phoebe Bridgers")
    assert songs(tracks) == ["Motion Sickness", "Kyoto", "Garden Song", "I Know the End"]
    assert {t["artist"] for t in tracks} == {"Phoebe Bridgers"}


def test_numbers_that_are_the_title_are_kept():
    assert songs(parse_pasted_setlist("7 Rings\n4:44\n22\n1. 99 Luftballons", "X")) == [
        "7 Rings", "4:44", "22", "99 Luftballons"]


def test_covers_and_tape():
    tracks = parse_pasted_setlist("Hallelujah (Leonard Cohen cover)\nDreams (Fleetwood Mac song)\n"
                                  "Walk-on (Tape)", "Artist")
    assert songs(tracks) == ["Hallelujah", "Dreams", "Walk-on"]
    assert [t["original"] for t in tracks] == ["Leonard Cohen", "Fleetwood Mac", ""]
    assert [t["tape"] for t in tracks] == [False, False, True]


def test_per_line_artist_formats():
    text = "Radiohead - Creep\nNo Separator Song"
    a = parse_pasted_setlist(text, "Fallback", "artist_song")
    assert [(t["artist"], t["song"]) for t in a] == [("Radiohead", "Creep"), ("Fallback", "No Separator Song")]
    b = parse_pasted_setlist("Creep – Radiohead", "", "song_artist")
    assert [(t["artist"], t["song"]) for t in b] == [("Radiohead", "Creep")]
    # hyphenated titles aren't split (no spaces around the dash)
    assert songs(parse_pasted_setlist("Walk-on", "X", "artist_song")) == ["Walk-on"]


def test_no_artist_means_no_tracks():
    assert parse_pasted_setlist("Creep", "") == []


def test_tracks_and_title_from_api_setlist():
    setlist = {
        "artist": {"name": "Buddy Guy"}, "venue": {"name": "Radio City Music Hall"}, "eventDate": "01-10-2026",
        "sets": {"set": [
            {"song": [{"name": "Intro", "tape": True}, {"name": "Damn Right"}, {"name": ""}]},
            {"encore": 1, "song": [{"name": "Voodoo Child", "cover": {"name": "Jimi Hendrix"}}]},
        ]},
    }
    tracks = setlist_tracks(setlist)
    assert songs(tracks) == ["Intro", "Damn Right", "Voodoo Child"]
    assert tracks[0]["tape"] and tracks[2]["original"] == "Jimi Hendrix"
    assert setlist_title(setlist) == "Buddy Guy · Radio City Music Hall · Oct 1, 2026"


def test_empty_setlist():
    assert setlist_tracks({"artist": {"name": "X"}, "sets": {"set": []}}) == []
    assert setlist_tracks({}) == []

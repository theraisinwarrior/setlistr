"""Data access for attended shows: live sync from setlist.fm, with the CSV as a fallback."""
import pandas as pd
import streamlit as st

from data.attendance import setlists_to_dataframe
from services.setlistfm import (fetch_artist_setlist_detail_page, fetch_artist_setlist_page,
                                fetch_artist_show_count, fetch_attended_setlists, fetch_setlist,
                                fetch_year_setlists, fetch_year_show_count)

ATTENDANCE_CSV = "attended_shows.csv"


@st.cache_data(ttl=86400, show_spinner=False)  # refreshed at most once a day
def sync_attended_shows(username: str, api_key: str) -> pd.DataFrame:
    """Pull a user's attended shows from setlist.fm as a raw attendance table."""
    return setlists_to_dataframe(fetch_attended_setlists(username, api_key))


@st.cache_data(ttl=7 * 86400, show_spinner=False)  # rarity changes slowly, so remember for a week
def get_artist_year_setlists(mbid: str, year: int, api_key: str) -> list:
    """Up to 20 of an artist's setlists from one year (used to judge how rare a song was).

    Failures raise SetlistFmError, so they are never cached.
    """
    return fetch_year_setlists(mbid, int(year), api_key)


@st.cache_data(ttl=7 * 86400, show_spinner=False)
def get_artist_show_count(mbid: str, api_key: str) -> int:
    """Number of an artist's concerts logged on setlist.fm. Failures raise and are never cached."""
    return fetch_artist_show_count(mbid, api_key)


@st.cache_data(ttl=7 * 86400, show_spinner=False)
def get_artist_year_show_count(mbid: str, year: int, api_key: str) -> int:
    """Number of an artist's concerts logged on setlist.fm for one year. Failures raise and aren't cached."""
    return fetch_year_show_count(mbid, int(year), api_key)


@st.cache_data(ttl=7 * 86400, show_spinner=False, max_entries=6000)
def get_artist_setlist_page(mbid: str, page: int, api_key: str) -> dict:
    """One compact page of an artist's setlist history. Failures raise and aren't cached."""
    return fetch_artist_setlist_page(mbid, int(page), api_key)


@st.cache_data(ttl=12 * 3600, show_spinner=False, max_entries=500)  # new shows get logged daily
def get_artist_setlist_detail_page(mbid: str, page: int, api_key: str) -> dict:
    """One page of an artist's setlists with set order and encores (Predict the Setlist).
    Failures raise SetlistFmError and aren't cached."""
    return fetch_artist_setlist_detail_page(mbid, int(page), api_key)


@st.cache_data(ttl=6 * 3600, show_spinner=False, max_entries=200)  # setlists get edited after the show
def get_setlist(setlist_id: str, api_key: str) -> dict:
    """One setlist by id (Paste a Setlist page). Failures raise SetlistFmError and aren't cached."""
    return fetch_setlist(setlist_id, api_key)


def clear_sync_cache() -> None:
    sync_attended_shows.clear()


UPCOMING_CSV = "upcoming_shows.csv"  # future shows: setlist.fm's API doesn't share them
VENUE_COORDS_CSV = "venue_coordinates.csv"  # optional: columns venue, lat, long (city optional)


def load_venue_overrides() -> pd.DataFrame:
    """Hand-corrected venue coordinates.

    Priority: venue_coordinates.csv first, then the coordinates already stored in
    attended_shows.csv. Missing files are simply skipped.
    """
    frames = []
    for path in (VENUE_COORDS_CSV, ATTENDANCE_CSV):
        try:
            df = pd.read_csv(path)
        except FileNotFoundError:
            continue
        if {"venue", "lat", "long"}.issubset(df.columns):
            cols = [c for c in ("venue", "city", "lat", "long") if c in df.columns]
            frames.append(df[cols])
    if not frames:
        return pd.DataFrame(columns=["venue", "city", "lat", "long"])
    return pd.concat(frames, ignore_index=True)


def load_upcoming_csv() -> pd.DataFrame:
    """Future shows typed into upcoming_shows.csv (date, artist, venue, city, state).

    setlist.fm keeps "Upcoming Shows" separate from attended ones and its API only returns
    attended shows, so the future ones live in this file (refresh it with
    `python scripts/sync_upcoming.py`). Returns the same column names as
    the synced data (eventDate, artist, venue, city, state). Empty if the file is missing.
    """
    cols = ["eventDate", "artist", "venue", "city", "state", "song_count"]
    try:
        df = pd.read_csv(UPCOMING_CSV, dtype=str)
    except FileNotFoundError:
        return pd.DataFrame(columns=cols)
    df.columns = [c.strip().lower() for c in df.columns]
    if not {"date", "artist", "venue"}.issubset(df.columns):
        return pd.DataFrame(columns=cols)
    df = df.rename(columns={"date": "eventDate"})
    for c in ("city", "state"):
        if c not in df.columns:
            df[c] = None
    df = df.dropna(subset=["eventDate", "artist", "venue"])
    df = df.apply(lambda col: col.str.strip() if col.dtype == object else col)
    df["song_count"] = 0
    return df[cols].reset_index(drop=True)


WATCHLIST_CSV = "watchlist.csv"  # shows you'd like to see; the My Shows page saves it to GitHub


def parse_watchlist(text: str) -> pd.DataFrame:
    """watchlist.csv text -> table (artist required; date, venue, city, state, on_sale,
    link, notes optional). Empty table for empty or unreadable text."""
    import io
    from analytics.watchlist import FIELDS
    try:
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    except (pd.errors.EmptyDataError, pd.errors.ParserError):
        return pd.DataFrame(columns=FIELDS)
    df.columns = [c.strip().lower() for c in df.columns]
    if "artist" not in df.columns:
        return pd.DataFrame(columns=FIELDS)
    for c in FIELDS:
        if c not in df.columns:
            df[c] = ""
    df = df[FIELDS].apply(lambda col: col.astype(str).str.strip())
    return df[df["artist"] != ""].reset_index(drop=True)


def watchlist_to_csv(df: pd.DataFrame) -> str:
    from analytics.watchlist import FIELDS
    out = df.reindex(columns=FIELDS).fillna("")
    out = out[out["artist"].astype(str).str.strip() != ""]
    return out.to_csv(index=False, lineterminator="\n")


def load_watchlist_csv() -> pd.DataFrame:
    """The watchlist.csv deployed with the app. Empty if the file is missing."""
    try:
        with open(WATCHLIST_CSV, encoding="utf-8") as f:
            return parse_watchlist(f.read())
    except FileNotFoundError:
        return parse_watchlist("")


@st.cache_data(ttl=300, show_spinner=False)
def get_watchlist(repo: str, token: str) -> pd.DataFrame:
    """The latest watchlist.csv on GitHub (so saves show up right away, before a redeploy).

    Cached 5 minutes and cleared after each save. Failures raise GitHubStoreError (not cached).
    """
    from services.github_store import read_file
    text, _ = read_file(repo, WATCHLIST_CSV, token)
    return parse_watchlist(text)


def save_watchlist(repo: str, token: str, change, message: str) -> None:
    """Re-read watchlist.csv from GitHub, apply change(df) -> df, and commit the result."""
    from services.github_store import read_file, write_file
    text, sha = read_file(repo, WATCHLIST_CSV, token)
    new_df = change(parse_watchlist(text))
    write_file(repo, WATCHLIST_CSV, token, watchlist_to_csv(new_df), sha, message)
    get_watchlist.clear()
    save_watchlist_calendar(repo, token, new_df)


WATCHLIST_ICS = "watchlist.ics"  # Apple Calendar subscribes to this file's raw GitHub URL


def save_watchlist_calendar(repo: str, token: str, df: pd.DataFrame) -> None:
    """Rewrite watchlist.ics to match the watchlist (skipped when nothing in it changed)."""
    from analytics.watchlist_calendar import watchlist_ics
    from services.github_store import GitHubStoreError, read_file, write_file

    def body(ics: str) -> str:  # DTSTAMP changes every time, so ignore it when comparing
        return "\n".join(ln for ln in ics.splitlines() if not ln.startswith("DTSTAMP:"))
    new = watchlist_ics(df)
    try:
        old, sha = read_file(repo, WATCHLIST_ICS, token)
        if body(old) != body(new):
            write_file(repo, WATCHLIST_ICS, token, new, sha, "Watchlist calendar: update")
    except GitHubStoreError as e:
        raise GitHubStoreError(f"Your watchlist was saved, but the calendar didn't update: {e}")


ALERT_ARTISTS_CSV = "alerts_artists.csv"  # artists the concert-alerts Action checks
ALERT_FOUND_CSV = "alerts_found.csv"      # what the Action has found (it commits this file)


def _local_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def load_alert_artists_csv() -> pd.DataFrame:
    from analytics.alerts import parse_artists
    return parse_artists(_local_text(ALERT_ARTISTS_CSV))


def load_alert_found_csv() -> pd.DataFrame:
    from analytics.alerts import parse_found
    return parse_found(_local_text(ALERT_FOUND_CSV))


@st.cache_data(ttl=300, show_spinner=False)
def get_alert_artists(repo: str, token: str) -> pd.DataFrame:
    """The latest alerts_artists.csv on GitHub. Cached 5 minutes, cleared after each save."""
    from analytics.alerts import parse_artists
    from services.github_store import read_file
    return parse_artists(read_file(repo, ALERT_ARTISTS_CSV, token)[0])


@st.cache_data(ttl=300, show_spinner=False)
def get_alert_found(repo: str, token: str) -> pd.DataFrame:
    """The latest alerts_found.csv on GitHub (the Action commits it between deploys)."""
    from analytics.alerts import parse_found
    from services.github_store import read_file
    return parse_found(read_file(repo, ALERT_FOUND_CSV, token)[0])


def save_alert_artists(repo: str, token: str, df: pd.DataFrame, message: str) -> None:
    """Commit a new alerts_artists.csv (the whole edited list replaces the old one)."""
    from analytics.alerts import artists_to_csv
    from services.github_store import read_file, write_file
    old, sha = read_file(repo, ALERT_ARTISTS_CSV, token)
    new = artists_to_csv(df)
    if new != old:
        write_file(repo, ALERT_ARTISTS_CSV, token, new, sha, message)
    get_alert_artists.clear()


def save_alert_found(repo: str, token: str, change, message: str) -> None:
    """Re-read alerts_found.csv from GitHub, apply change(df) -> df, and commit it.
    Reading first keeps anything the nightly Action committed in the meantime."""
    from analytics.alerts import found_to_csv, parse_found
    from services.github_store import read_file, write_file
    old, sha = read_file(repo, ALERT_FOUND_CSV, token)
    new = found_to_csv(change(parse_found(old)))
    if new != old:
        write_file(repo, ALERT_FOUND_CSV, token, new, sha, message)
    get_alert_found.clear()


@st.cache_data(ttl=3600, show_spinner=False)
def lookup_ticket_link(url: str, sg_client_id: str) -> dict:
    """Watchlist fields for a pasted ticket link. Failures raise LinkError (not cached)."""
    from services.ticket_links import lookup_link
    return lookup_link(url, sg_client_id)


@st.cache_data(ttl=3600, show_spinner=False)
def search_upcoming_shows(keyword: str, city: str, sg_client_id: str) -> list:
    """Upcoming concerts for an artist, from SeatGeek. Failures raise LinkError (not cached)."""
    from services.ticket_links import search_seatgeek
    return search_seatgeek(keyword, sg_client_id, city)


def load_csv_attendance() -> pd.DataFrame:
    """Fallback source. Raises FileNotFoundError if the CSV is missing."""
    return pd.read_csv(ATTENDANCE_CSV)

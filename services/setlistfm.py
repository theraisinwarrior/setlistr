"""Setlist.fm API access."""
import time

import requests

API_BASE = "https://api.setlist.fm/rest/1.0"
TIMEOUT = 10


def _headers(api_key: str) -> dict:
    return {"x-api-key": api_key, "Accept": "application/json"}


def _get(url: str, api_key: str, retries: int = 3):
    """GET with a timeout and simple backoff on HTTP 429."""
    resp = None
    for attempt in range(retries):
        resp = requests.get(url, headers=_headers(api_key), timeout=TIMEOUT)
        if resp.status_code != 429:
            return resp
        time.sleep(1.5 * (attempt + 1))
    return resp


class SetlistFmError(Exception):
    """A problem talking to setlist.fm, with a message that is safe to show the user."""


def fetch_attended_setlists(username: str, api_key: str, max_pages: int = 100) -> list:
    """Return every setlist the user has marked as attended on setlist.fm.

    Raises SetlistFmError with a friendly message on failure.
    """
    username = username.strip()
    if not username:
        raise SetlistFmError("Enter a setlist.fm username.")

    all_setlists, page = [], 1
    while page <= max_pages:
        url = f"{API_BASE}/user/{requests.utils.quote(username)}/attended?p={page}"
        try:
            resp = _get(url, api_key)
        except requests.RequestException:
            raise SetlistFmError("Couldn't reach setlist.fm. Try again in a minute.")

        if resp is None:
            raise SetlistFmError("Couldn't reach setlist.fm. Try again in a minute.")
        if resp.status_code == 404:
            raise SetlistFmError(f"No setlist.fm user named '{username}' was found.")
        if resp.status_code in (401, 403):
            raise SetlistFmError("setlist.fm rejected the API key.")
        if resp.status_code == 429:
            raise SetlistFmError("setlist.fm is rate-limiting requests. Try again in a minute.")
        if resp.status_code != 200:
            raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")

        data = resp.json()
        batch = data.get("setlist", [])
        if not batch:
            break
        all_setlists.extend(batch)

        per_page = data.get("itemsPerPage") or len(batch)
        total = data.get("total", 0)
        if page * per_page >= total:
            break

        page += 1
        time.sleep(0.6)  # stay under setlist.fm's 2 requests/second limit

    return all_setlists


def get_mbid_from_name(artist_query: str, api_key: str):
    """Resolve an artist name to (mbid, canonical name), or (None, None)."""
    clean_query = artist_query.strip().lower()
    url = f"{API_BASE}/search/artists?artistName={requests.utils.quote(artist_query)}&sort=relevance"

    response = _get(url, api_key)
    if response is not None and response.status_code == 200:
        artists = response.json().get("artist", [])
        if artists:
            for a in artists:
                if a.get("name", "").strip().lower() == clean_query:
                    return a["mbid"], a["name"]
            for a in artists:
                name_lower = a.get("name", "").lower()
                if "feat" not in name_lower and "with" not in name_lower:
                    return a["mbid"], a["name"]
            return artists[0]["mbid"], artists[0]["name"]
    return None, None


def fetch_setlists(artist_mbid: str, api_key: str, max_shows: int,
                   is_ytd: bool, target_year: int) -> list:
    """Page through setlists for an artist (recent shows, or a whole year)."""
    needed_raw = max(max_shows + 15, 40) if not is_ytd else 100
    fetched, page = [], 1

    while len(fetched) < needed_raw and page <= 10:
        if is_ytd:
            url = f"{API_BASE}/search/setlists?artistMbid={artist_mbid}&year={target_year}&p={page}"
        else:
            url = f"{API_BASE}/artist/{artist_mbid}/setlists?p={page}"

        response = _get(url, api_key)
        if response is None or response.status_code != 200:
            break
        batch = response.json().get("setlist", [])
        if not batch:
            break

        fetched.extend(batch)
        page += 1
        time.sleep(0.3)

    return fetched


def fetch_year_setlists(artist_mbid: str, year: int, api_key: str) -> list:
    """One page (up to 20, newest first) of an artist's setlists for a given year.

    Returns [] when setlist.fm has none. Raises SetlistFmError on rate limits or errors.
    """
    url = f"{API_BASE}/search/setlists?artistMbid={artist_mbid}&year={int(year)}&p=1"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    time.sleep(0.5)  # stay under setlist.fm's request-rate limit
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return []
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return resp.json().get("setlist", [])


def fetch_artist_show_count(artist_mbid: str, api_key: str) -> int:
    """How many of an artist's concerts are logged on setlist.fm (one API call).

    Used as a stand-in for popularity, since setlist.fm doesn't publish crowd sizes.
    """
    url = f"{API_BASE}/artist/{artist_mbid}/setlists?p=1"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    time.sleep(0.5)  # stay under setlist.fm's request-rate limit
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return 0
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return int(resp.json().get("total", 0))


def fetch_year_show_count(artist_mbid: str, year: int, api_key: str) -> int:
    """How many of an artist's concerts from one year are logged on setlist.fm (one API call)."""
    url = f"{API_BASE}/search/setlists?artistMbid={artist_mbid}&year={int(year)}&p=1"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    time.sleep(0.5)  # stay under setlist.fm's request-rate limit
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return 0
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return int(resp.json().get("total", 0))


def compact_setlist_page(data: dict) -> dict:
    """Shrink one API page to what the rarity and glow-up math needs: dates and song names."""
    shows = []
    for sl in data.get("setlist", []) or []:
        songs = []
        for s in (sl.get("sets") or {}).get("set", []) or []:
            for song in s.get("song", []) or []:
                if song.get("name") and not song.get("tape", False):
                    songs.append(song["name"])
        shows.append({"date": sl.get("eventDate", ""), "songs": songs})
    return {"total": int(data.get("total", 0) or 0),
            "per_page": int(data.get("itemsPerPage", 20) or 20), "shows": shows}


def fetch_artist_setlist_page(artist_mbid: str, page: int, api_key: str) -> dict:
    """One page (20 setlists, newest first) of an artist's whole setlist.fm history, compacted.

    Raises SetlistFmError on rate limits or errors, so failures are never cached.
    """
    url = f"{API_BASE}/artist/{artist_mbid}/setlists?p={int(page)}"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    time.sleep(0.5)  # stay under setlist.fm's request-rate limit
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return {"total": 0, "per_page": 20, "shows": []}
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return compact_setlist_page(resp.json())


def compact_setlist_detail_page(data: dict) -> dict:
    """Like compact_setlist_page, but keeps what Predict the Setlist needs: each set's songs
    in order, whether the set is an encore, the venue and the setlist link. Tape is dropped."""
    shows = []
    for sl in data.get("setlist", []) or []:
        sets = []
        for s in (sl.get("sets") or {}).get("set", []) or []:
            songs = [{"name": song["name"], "cover": (song.get("cover") or {}).get("name", "")}
                     for song in s.get("song", []) or []
                     if song.get("name") and not song.get("tape", False)]
            if songs:
                sets.append({"encore": bool(s.get("encore")), "songs": songs})
        venue = sl.get("venue") or {}
        city = venue.get("city") or {}
        shows.append({"date": sl.get("eventDate", ""), "venue": venue.get("name", ""),
                      "city": city.get("name", ""), "url": sl.get("url", ""),
                      "tour": (sl.get("tour") or {}).get("name", ""), "sets": sets})
    return {"total": int(data.get("total", 0) or 0),
            "per_page": int(data.get("itemsPerPage", 20) or 20), "shows": shows}


def fetch_artist_setlist_detail_page(artist_mbid: str, page: int, api_key: str) -> dict:
    """One page (20 setlists, newest first) with set structure kept. Raises SetlistFmError on
    rate limits or errors, so failures are never cached."""
    url = f"{API_BASE}/artist/{artist_mbid}/setlists?p={int(page)}"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    time.sleep(0.5)  # stay under setlist.fm's request-rate limit
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return {"total": 0, "per_page": 20, "shows": []}
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return compact_setlist_detail_page(resp.json())


def fetch_setlist(setlist_id: str, api_key: str) -> dict:
    """One setlist by its setlist.fm id (the hex code at the end of a setlist page's URL).

    Returns {} when setlist.fm has no setlist with that id. Raises SetlistFmError on rate limits or errors.
    """
    url = f"{API_BASE}/setlist/{requests.utils.quote(setlist_id)}"
    try:
        resp = _get(url, api_key)
    except requests.RequestException:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp is None:
        raise SetlistFmError("Couldn't reach setlist.fm.")
    if resp.status_code == 404:
        return {}
    if resp.status_code == 429:
        raise SetlistFmError("setlist.fm is rate-limiting requests.")
    if resp.status_code != 200:
        raise SetlistFmError(f"setlist.fm returned an error (HTTP {resp.status_code}).")
    return resp.json()

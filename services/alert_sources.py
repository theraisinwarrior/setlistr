"""Fetch alert sources: Google News RSS and SeatGeek events near NYC. No Streamlit imports.

Used by scripts/check_alerts.py. Each function raises AlertSourceError with a short message on
failure, so one bad artist or a source outage doesn't stop the whole check.
"""
import time

import requests

from analytics.alerts import NYC_LAT, NYC_LON, RANGE_MILES, news_url

TIMEOUT = 15
SG_API = "https://api.seatgeek.com/2"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; personal concert alerts)"}


class AlertSourceError(Exception):
    pass


def fetch_news_feed(query: str) -> str:
    """The Google News RSS text for a search."""
    for attempt in range(2):  # Google answers 429 to bursts; one polite retry
        try:
            resp = requests.get(news_url(query), headers=HEADERS, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise AlertSourceError(f"Google News unreachable ({type(e).__name__})")
        if resp.status_code != 429 or attempt:
            break
        time.sleep(20)
    if not resp.ok:
        raise AlertSourceError(f"Google News returned {resp.status_code}")
    return resp.text


def fetch_nearby_events(artist: str, client_id: str) -> list:
    """Upcoming SeatGeek concerts matching the artist within RANGE_MILES of Midtown Manhattan."""
    params = {"q": artist, "taxonomies.name": "concert", "lat": NYC_LAT, "lon": NYC_LON,
              "range": f"{RANGE_MILES}mi", "sort": "datetime_local.asc", "per_page": 50,
              "client_id": client_id}
    try:
        resp = requests.get(f"{SG_API}/events", params=params, headers=HEADERS, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise AlertSourceError(f"SeatGeek unreachable ({type(e).__name__})")
    if resp.status_code in (401, 403):
        raise AlertSourceError("SeatGeek rejected SEATGEEK_CLIENT_ID")
    if not resp.ok:
        raise AlertSourceError(f"SeatGeek returned {resp.status_code}")
    return resp.json().get("events", []) or []

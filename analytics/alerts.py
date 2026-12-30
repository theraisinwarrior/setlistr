"""Concert alerts: which news headlines and ticket listings count, and what's new. Pure, no Streamlit.

Used by pages/8_Alerts.py (the tab) and scripts/check_alerts.py (the GitHub Action that emails).

Files in the repo:
- alerts_artists.csv: artist, news_query, news, group. news_query replaces the quoted artist
  name in the Google News search (for names that are also everyday words, e.g. "Goose" band).
  news = "presale" keeps only presale/signup headlines (for huge acts whose "tickets" headlines
  are mostly resale and price stories); news = "off" skips Google News (names like Boston or
  Queen that headlines use for other things) and relies on SeatGeek. group = "top" (top Spotify
  artists) or "songkick" (Alex's other Songkick follows) is just a label; all are checked each run.
  aliases: other billing names, separated by ";" (e.g. "Nathaniel Rateliff" for Nathaniel Rateliff &
  The Night Sweats). Matching also ignores a leading "The", a trailing "Band", and & vs and.
- alerts_found.csv: everything the Action has found, so it never emails the same thing twice.
  billing (shows): how the act is billed, e.g. "as Toy Factory Project · headlining" or "opening for X".
  kind "checked" rows mark that an artist's first check is done (its first finds aren't emailed).
  kind "hidden" rows hide a show from the tab (key "hidden:<show key>"). The show's own row stays,
  so the nightly check still knows it and never emails it again.
- news_headlines.csv: every headline from the last few days that names a tracked artist, before the
  tour/presale filter (filter = what that filter said, "" if it dropped it). Rewritten each run.
  A daily Claude check reads it and decides what's really news (keyword rules can't).
"""
import io
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import pandas as pd

ARTIST_FIELDS = ["artist", "news_query", "news", "group", "aliases"]
NEWS_PRESALE, NEWS_OFF, TOP = "presale", "off", "top"
FOUND_FIELDS = ["found_at", "artist", "kind", "title", "link", "source", "event_date", "venue", "key", "billing"]

PRESALE, TOUR, SHOW, CHECKED, HIDDEN = "presale", "tour", "show", "checked", "hidden"
KIND_LABELS = {PRESALE: "Presale / signup", TOUR: "Tour announcement", SHOW: "Show listed near NYC"}

NEWS_DAYS = 3          # Google News lookback: the run is daily, and GitHub sometimes skips one
KEEP_DAYS = 90         # finds older than this are dropped from alerts_found.csv
PER_ARTIST_EMAIL = 3   # news headlines per artist per email (a big tour makes dozens)

# Midtown Manhattan, and a radius that reaches Philadelphia and Atlantic City (~100 mi)
NYC_LAT, NYC_LON, RANGE_MILES = 40.7549, -73.9840, 110

TICKET_TERMS = ('tour OR presale OR "pre-sale" OR "on sale" OR tickets OR "verified fan" '
                'OR "sign up" OR registration OR concert')
PRESALE_RE = re.compile(r"\b(pre-?sales?|verified fan|sign[- ]?ups?|register|registration|"
                        r"presale code|fan club|ticket lottery)\b", re.I)
# A strong word alone counts; a weak one needs an announcement word too, so "Dylan's Live Aid
# show" or "shows off" don't count but "announce three shows" does.
TOUR_RE = re.compile(r"\b(tours?|touring|tickets?|on sale|dates|residency|"
                     r"shows?|concerts?|headlin\w*|festival|stadiums?|arenas?)\b", re.I)
STRONG_RE = re.compile(r"\b(tours?|touring|tickets?|on sale|dates|residency)\b", re.I)
ANNOUNCE_RE = re.compile(r"\b(announc\w*|adds?|added|sets|plots?|expands?|new|reveals?|returns?|"
                         r"confirms?|books?|launch\w*|extends?)\b", re.I)
FIRST_WORDS = 6  # the artist must be named this early: later it's usually someone else's story
# "Tickets" headlines that are about resale, prices, scams or past shows, not new shows
NOISE_RE = re.compile(r"\b(resales?|resell\w*|cheapest|cheap|prices?|priced|how much|under \$|stubhub|"
                      r"vivid seats|seatgeek|discount|deals?|last[- ]minute|scalp\w*|lawsuit|sued|"
                      r"scams?|fake|review|setlist|recap|photos?|gallery|playing|give away|giveaway|"
                      r"partners?|revive\w*|still get|tribute|cancel\w*|watch|shows off|tiny desk|"
                      r"film|documentary|movie|pricing|fired|720p|1080p|basketball|hoops|football|nba|nfl|cricket|halftime)\b", re.I)
# Tour news only about far-away places (kept when it also mentions North America or nearby)
FAR_RE = re.compile(r"\b(australia\w*|new zealand|uk|u\.k\.|britain|british|europe\w*|ireland|dublin|"
                    r"england|london|canada|toronto|montreal|vancouver|japan\w*|tokyo|asia\w*|latin america\w*|mexico|canc[uú]n|brazil|"
                    r"sydney|melbourne|athens|paris|berlin|amsterdam|international|scot\w*|glasgow|edinburgh|"
                    r"hyde park|italy|milan|san siro|euros?|germany|spain|france|auckland)\b", re.I)
NEAR_RE = re.compile(r"\b(north america\w*|u\.?s\.?|united states|american|new york|nyc|brooklyn|"
                     r"queens|manhattan|new jersey|nj|east rutherford|newark|philadelphia|philly|"
                     r"atlantic city|long island|madison square garden|msg|metlife|forest hills)\b", re.I)
# TicketNews-style "Artist <City> tickets on sale at <Venue>": keep only cities near NYC
CITY_RE = re.compile(r"\btickets (on sale|for|available)\b", re.I)


def _norm(text) -> str:
    """Lowercase words separated by single spaces: 'Mt. Joy' -> 'mt joy', '&' and '+' -> 'and'."""
    text = re.sub(r"\s*[&+]\s*", " and ", str(text).lower())
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


def act_key(name) -> str:
    """Billing-name key: 'The Marcus King Band' and 'Marcus King' both -> 'marcusking'."""
    n = _norm(name)
    if n.startswith("the ") and len(n) > 8:
        n = n[4:]
    if n.endswith(" band"):
        n = n[:-5]
    return n.replace(" ", "")


def split_aliases(value) -> list:
    return [a.strip() for a in str(value or "").split(";") if a.strip()]


def _key(text) -> str:
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def news_mode(value) -> str:
    """'' (all ticket news), NEWS_PRESALE or NEWS_OFF from the news column."""
    v = str(value or "").strip().lower()
    return v if v in (NEWS_PRESALE, NEWS_OFF) else ""


# ---------- the two CSV files ----------

def _parse(text: str, fields: list) -> pd.DataFrame:
    try:
        df = pd.read_csv(io.StringIO(text or ""), dtype=str, keep_default_na=False)
    except (pd.errors.EmptyDataError, pd.errors.ParserError):
        return pd.DataFrame(columns=fields)
    df.columns = [c.strip().lower() for c in df.columns]
    for c in fields:
        if c not in df.columns:
            df[c] = ""
    df = df[fields].apply(lambda col: col.astype(str).str.strip())
    return df[df[fields[0]] != ""].reset_index(drop=True)


def parse_artists(text: str) -> pd.DataFrame:
    """alerts_artists.csv text -> table, one row per artist (first spelling wins)."""
    df = _parse(text, ARTIST_FIELDS)
    return df[~df["artist"].map(_key).duplicated()].reset_index(drop=True)


def artists_to_csv(df: pd.DataFrame) -> str:
    out = df.reindex(columns=ARTIST_FIELDS).fillna("").astype(str)
    out = out.apply(lambda col: col.str.strip())
    out = out[out["artist"] != ""]
    out = out[~out["artist"].map(_key).duplicated()]
    return out.to_csv(index=False, lineterminator="\n")


def parse_found(text: str) -> pd.DataFrame:
    return _parse(text, FOUND_FIELDS)


def found_to_csv(df: pd.DataFrame) -> str:
    return df.reindex(columns=FOUND_FIELDS).fillna("").to_csv(index=False, lineterminator="\n")


# ---------- Google News ----------

def news_query(artist: str, override: str = "", presale_only: bool = False, aliases=()) -> str:
    spellings = [artist.strip()] + [a for a in aliases if a]
    name = override.strip() or (f'"{spellings[0]}"' if len(spellings) == 1
                                else "(" + " OR ".join(f'"{s}"' for s in spellings) + ")")
    terms = ('presale OR "pre-sale" OR "verified fan" OR "sign up" OR registration'
             if presale_only else TICKET_TERMS)
    return f"{name} ({terms}) when:{NEWS_DAYS}d"


def news_url(query: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"


def parse_news_feed(xml_text: str) -> list:
    """Google News RSS -> [{title, link, source, published (aware datetime or None)}].

    Google appends ' - Outlet' to each title; that part is moved to source."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        source = (it.findtext("source") or "").strip()
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].strip()
        try:
            published = parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            published = None
        if title:
            items.append({"title": title, "link": (it.findtext("link") or "").strip(),
                          "source": source, "published": published})
    return items


def _names(artist: str) -> list:
    """Spellings that count as the artist in a headline: 'The Strokes' also matches 'Strokes'."""
    full = _norm(artist)
    names = [full]
    if full.startswith("the ") and len(full) > 8:  # keep 'the dip' whole: 'dip' alone is too common
        names.append(full[4:])
    return names


def exclusions(override: str) -> list:
    """Phrases a news_query rules out with -"...", e.g. '"Goose" band -"Silly Goose"'."""
    return [_norm(x) for x in re.findall(r'-"([^"]+)"', override or "")]


def headline_kind(artist: str, title: str, presale_only: bool = False, exclude: list = (),
                  aliases=()):
    """PRESALE, TOUR, or None.

    The headline must name the artist. Presale/signup words win. Otherwise it must be tour or
    ticket news where the artist comes before the first tour word (so "X announce tour with
    Artist" doesn't count), not resale/price/review noise, and not only about far-away places."""
    t = f" {_norm(title)} "
    names = _names(artist) + [n for a in aliases for n in _names(a)]
    if not any(f" {n} " in t for n in names) or any(f" {x} " in t for x in exclude):
        return None
    if PRESALE_RE.search(title):
        return PRESALE
    tour = TOUR_RE.search(title)
    if presale_only or not tour or NOISE_RE.search(title):
        return None
    if not STRONG_RE.search(title) and not ANNOUNCE_RE.search(title):
        return None
    early = f" {' '.join(_norm(title).split()[:FIRST_WORDS + 3])} "
    if not any(f" {n} " in early and early.index(f" {n} ") <= len(" ".join(_norm(title).split()[:FIRST_WORDS]))
               for n in names):
        return None
    before = f" {_norm(title[:tour.start()])} "
    if not any(f" {n} " in before for n in names):
        return None
    rest = t
    for n in names:  # so "Queens of the Stone Age" doesn't count as Queens, NY
        rest = rest.replace(f" {n} ", " ")
    near = NEAR_RE.search(rest)
    if (FAR_RE.search(rest) or FAR_RE.search(title)) and not near:
        return None
    if CITY_RE.search(title) and not near:
        return None
    return TOUR


YEAR_RE = re.compile(r"\b(20\d\d)\b")


MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                      "august", "september", "october", "november", "december"], 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
SEASON_END = {"spring": 5, "summer": 8, "fall": 11, "autumn": 11}  # winter spans the new year: never stale
WHEN_RE = re.compile(r"\b(" + "|".join(sorted([*MONTHS, *SEASON_END], key=len, reverse=True))
                     + r")\.?,? (20\d\d)\b|\b(20\d\d) (" + "|".join(SEASON_END) + r")\b", re.I)


def stale_year(title: str, year: int, month: int = 12) -> bool:
    """True when the headline is about the past: it names only past years (an old "2025 tour" story
    Google resurfaces), or every month/season it dates this year is over ("2026 Summer Tour" in December)."""
    years = [int(y) for y in YEAR_RE.findall(title)]
    if not years:
        return False
    if max(years) < year:
        return True
    if max(years) > year:
        return False
    # In Nov/Dec, "announces 2026 tour" with no later year is an old story resurfacing
    # (unless it's about this winter / December / New Year's)
    if month >= 11 and not re.search(r"\b(winter|december|dec|new year'?s?|nye|holiday)\b", title, re.I):
        return True
    ends = []
    for m in WHEN_RE.finditer(title):
        word, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        if int(y) == year:
            word = word.lower()
            ends.append(SEASON_END.get(word) or MONTHS[word])
    return bool(ends) and max(ends) < month


def news_finds(artist: str, items: list, now: datetime, presale_only: bool = False,
               override: str = "", aliases=()) -> list:
    """Found rows for the headlines that count, newest first, one per headline."""
    cutoff = now - timedelta(days=NEWS_DAYS + 1)
    rows, seen = [], set()
    for it in sorted(items, key=lambda i: i["published"] or now, reverse=True):
        if it["published"] and it["published"] < cutoff:
            continue
        kind = headline_kind(artist, it["title"], presale_only, exclusions(override), aliases)
        if stale_year(it["title"], now.year, now.month):
            kind = None
        k = f"news:{_key(artist)}:{_key(it['title'])[:80]}"
        if not kind or k in seen:
            continue
        seen.add(k)
        rows.append({"artist": artist, "kind": kind, "title": it["title"], "link": it["link"],
                     "source": it["source"], "event_date": "", "venue": "", "key": k})
    return rows


HEADLINE_FIELDS = ["published", "artist", "news", "title", "source", "link", "filter"]


def headline_rows(artist: str, items: list, now: datetime, presale_only: bool = False,
                  override: str = "", aliases=()) -> list:
    """news_headlines.csv rows: recent headlines that name the artist, whatever the filter says.

    Only drops what is plainly not this artist's news (name missing or excluded) or plainly old
    (outside the lookback, stale_year); judging the rest is left to the reader."""
    cutoff = now - timedelta(days=NEWS_DAYS + 1)
    exclude = exclusions(override)
    names = _names(artist) + [n for a in aliases for n in _names(a)]
    rows, seen = [], set()
    for it in sorted(items, key=lambda i: i["published"] or now, reverse=True):
        if it["published"] and it["published"] < cutoff:
            continue
        t = f" {_norm(it['title'])} "
        if not any(f" {n} " in t for n in names) or any(f" {x} " in t for x in exclude):
            continue
        if stale_year(it["title"], now.year, now.month):
            continue
        k = _key(it["title"])[:80]
        if k in seen:
            continue
        seen.add(k)
        kind = headline_kind(artist, it["title"], presale_only, exclude, aliases) or ""
        when = it["published"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ") if it["published"] else ""
        rows.append({"published": when, "artist": artist, "news": NEWS_PRESALE if presale_only else "",
                     "title": it["title"], "source": it["source"], "link": it["link"], "filter": kind})
    return rows


def headlines_to_csv(rows: list) -> str:
    df = pd.DataFrame(rows, columns=HEADLINE_FIELDS)
    df = df.sort_values(["artist", "published"], ascending=[True, False], kind="stable")
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


# ---------- SeatGeek ----------

def billing(artist: str, ev: dict, aliases=()) -> str:
    """How the tracked act appears on a SeatGeek event: 'as Toy Factory Project · headlining',
    'opening for Ella Langley', or '' when SeatGeek doesn't say who headlines."""
    want = {act_key(n) for n in [artist, *aliases]}
    performers = ev.get("performers") or []
    mine = next((p for p in performers if act_key(p.get("name", "")) in want), None)
    if not mine:
        return ""
    parts = []
    if act_key(mine.get("name", "")) != act_key(artist):
        parts.append(f"as {mine['name']}")
    head = next((p for p in performers if p.get("primary")), None)
    if head is mine:
        parts.append("headlining")
    elif head and head.get("name"):
        parts.append(f"opening for {head['name']}")
    return " · ".join(parts)


def fill_billing(found: pd.DataFrame, candidates: list) -> pd.DataFrame:
    """Add billing to already-found shows that don't have it yet (rows from before it existed)."""
    if found is None or found.empty:
        return found
    by_key = {c["key"]: c.get("billing", "") for c in candidates if c.get("billing")}
    blank = (found["billing"] == "") & found["key"].isin(by_key)
    found = found.copy()
    found.loc[blank, "billing"] = found.loc[blank, "key"].map(by_key)
    return found


def show_finds(artist: str, events: list, aliases=()) -> list:
    """Found rows for SeatGeek events where this exact act performs (not cancelled)."""
    want, rows = {act_key(n) for n in [artist, *aliases]}, []
    for ev in events or []:
        if not any(act_key(p.get("name", "")) in want for p in ev.get("performers") or []):
            continue
        if any(w in str(ev.get("status") or "").lower() for w in ("cancel", "postpone")):
            continue
        venue = ev.get("venue") or {}
        place = ", ".join(x for x in (venue.get("city"), venue.get("state")) if x)
        day = "" if ev.get("date_tbd") else str(ev.get("datetime_local") or "")[:10]
        rows.append({"artist": artist, "kind": SHOW,
                     "title": ev.get("title") or ev.get("short_title") or artist,
                     "link": ev.get("url", ""), "source": "SeatGeek", "event_date": day,
                     "venue": f"{venue.get('name', '')}" + (f" ({place})" if place else ""),
                     "key": f"sg:{ev.get('id')}", "billing": billing(artist, ev, aliases)})
    return rows


# ---------- what's new ----------

def checked_artists(found: pd.DataFrame) -> set:
    if found is None or found.empty:
        return set()
    return set(found.loc[found["kind"] == CHECKED, "artist"].map(_key))


def new_finds(found: pd.DataFrame, candidates: list, now: datetime):
    """(rows to add to alerts_found.csv, rows to email).

    A key already in found is never repeated. An artist's very first check is recorded
    quietly (shown on the tab, not emailed) so adding someone doesn't flood the inbox."""
    known = set(found["key"]) if found is not None and not found.empty else set()
    done = checked_artists(found)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    add, email = [], []
    for row in candidates:
        if row["key"] in known:
            continue
        known.add(row["key"])
        row = {**row, "found_at": stamp}
        add.append(row)
        if _key(row["artist"]) in done:
            email.append(row)
    return add, email


def mark_checked(artists: list, found: pd.DataFrame, now: datetime) -> list:
    """'checked' rows for artists whose first check just finished."""
    done = checked_artists(found)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [{"found_at": stamp, "artist": a, "kind": CHECKED, "title": "", "link": "", "source": "",
             "event_date": "", "venue": "", "key": f"checked:{_key(a)}"}
            for a in artists if _key(a) not in done]


def merge_found(latest: pd.DataFrame, ours: pd.DataFrame) -> pd.DataFrame:
    """latest plus the rows of ours whose key latest doesn't have (for saving after someone else did)."""
    if ours is None or ours.empty:
        return latest
    have = set(latest["key"]) if latest is not None and not latest.empty else set()
    new = ours[~ours["key"].isin(have)]
    latest = fill_billing(latest, ours.to_dict("records"))  # billing this run added to older shows
    return pd.concat([latest, new], ignore_index=True)


def prune(found: pd.DataFrame, now: datetime, artists: list = None) -> pd.DataFrame:
    """Drop finds older than KEEP_DAYS, except shows that haven't happened yet. 'checked' rows stay while the artist is still tracked."""
    if found is None or found.empty:
        return pd.DataFrame(columns=FOUND_FIELDS)
    when = pd.to_datetime(found["found_at"], errors="coerce", utc=True)
    fresh = when >= pd.Timestamp(now - timedelta(days=KEEP_DAYS))
    # a listed show stays until it has happened, so SeatGeek doesn't make it look new again
    upcoming = found["kind"].isin([SHOW, HIDDEN]) & ((found["event_date"] >= now.strftime("%Y-%m-%d")) | (found["event_date"] == ""))
    keep = fresh | when.isna() | upcoming
    is_checked = found["kind"] == CHECKED
    if artists is not None:
        tracked = {_key(a) for a in artists}
        keep = (keep & ~is_checked) | (is_checked & found["artist"].map(_key).isin(tracked))
    else:
        keep = keep | is_checked
    return found[keep].reset_index(drop=True)


# ---------- the tab and the email ----------

def recent_finds(found: pd.DataFrame, now: datetime, days: int = 30) -> pd.DataFrame:
    """Finds from the last `days` days, newest first, without the bookkeeping rows."""
    if found is None or found.empty:
        return pd.DataFrame(columns=FOUND_FIELDS)
    df = found[~found["kind"].isin([CHECKED, HIDDEN])].copy()
    when = pd.to_datetime(df["found_at"], errors="coerce", utc=True)
    df = df[when >= pd.Timestamp(now - timedelta(days=days))]
    return df.assign(_w=when).sort_values("_w", ascending=False).drop(columns="_w").reset_index(drop=True)


def hidden_keys(found: pd.DataFrame) -> set:
    """Keys of shows hidden from the tab."""
    if found is None or found.empty:
        return set()
    return {k[len("hidden:"):] for k in found.loc[found["kind"] == HIDDEN, "key"]}


def hide_rows(shows: list, now: datetime) -> list:
    """'hidden' rows for shows picked on the tab."""
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [{**{f: r.get(f, "") for f in FOUND_FIELDS}, "found_at": stamp, "kind": HIDDEN,
             "key": f"hidden:{r['key']}"} for r in shows]


def hide_shows(found: pd.DataFrame, shows: list, now: datetime) -> pd.DataFrame:
    """found plus hidden rows for shows not hidden yet."""
    done = hidden_keys(found)
    rows = [r for r in hide_rows(shows, now) if r["key"][len("hidden:"):] not in done]
    return pd.concat([found, pd.DataFrame(rows, columns=FOUND_FIELDS)], ignore_index=True)


def unhide_shows(found: pd.DataFrame, keys: list) -> pd.DataFrame:
    """found without the hidden rows for these show keys."""
    drop = {f"hidden:{k}" for k in keys}
    return found[~((found["kind"] == HIDDEN) & found["key"].isin(drop))].reset_index(drop=True)


def upcoming_shows(found: pd.DataFrame, today: str, hidden: bool = False) -> pd.DataFrame:
    """Every SeatGeek show still to come (or date TBA), soonest first, however long ago it was found.
    Shows hidden on the tab are left out (or, with hidden=True, they're the only ones returned)."""
    if found is None or found.empty:
        return pd.DataFrame(columns=FOUND_FIELDS)
    gone = found["key"].isin(hidden_keys(found))
    df = found[(found["kind"] == SHOW) & (gone if hidden else ~gone)
               & ((found["event_date"] >= today) | (found["event_date"] == ""))]
    return df.assign(_d=df["event_date"].replace("", "9999")).sort_values(["_d", "artist"]) \
             .drop(columns="_d").reset_index(drop=True)


def show_watch_row(row: dict) -> dict:
    """watchlist.csv fields (My Shows' Want to See) for a found SeatGeek show."""
    import re as _re
    venue, city, state = str(row.get("venue", "")), "", ""
    m = _re.match(r"^(.*) \((.*?)(?:, ([A-Z]{2}))?\)$", venue)
    if m:
        venue, city, state = m.group(1), m.group(2), m.group(3) or ""
    title = str(row.get("title", ""))
    notes = title if title and _key(title) != _key(row.get("artist", "")) else ""
    return {"artist": row.get("artist", ""), "date": row.get("event_date", ""), "venue": venue.strip(),
            "city": city.strip(), "state": state, "on_sale": "", "link": row.get("link", ""),
            "notes": notes, "status": ""}


def _line(r: dict) -> str:
    if r["kind"] == SHOW:
        bill = f" ({r['billing']})" if r.get("billing") else ""
        return f"{r['event_date'] or 'Date TBA'} at {r['venue']}{bill}"
    return f"{r['title']} ({r['source']})" if r["source"] else r["title"]


def build_email(rows: list, app_url: str = "") -> tuple:
    """(subject, plain text, html) for one digest. Subject always starts 'Setlistr alert:'
    so a Gmail filter can keep these out of Promotions and Spam."""
    by_artist = {}
    for r in rows:
        by_artist.setdefault(r["artist"], []).append(r)
    order = {PRESALE: 0, TOUR: 1, SHOW: 2}
    bits = []
    for artist, rs in by_artist.items():
        kinds = sorted({r["kind"] for r in rs}, key=order.get)
        bits.append(f"{artist} {KIND_LABELS[kinds[0]].split(' /')[0].lower()}")
    subject = "Setlistr alert: " + ", ".join(bits[:3]) + (f" +{len(bits) - 3} more" if len(bits) > 3 else "")

    text, html = [], []
    for artist, rs in by_artist.items():
        text.append(artist.upper())
        html.append(f"<h3 style='margin:16px 0 4px'>{_esc(artist)}</h3><ul style='margin:0'>")
        rs = sorted(rs, key=lambda r: order[r["kind"]])
        news = [r for r in rs if r["kind"] != SHOW]
        shown = [r for r in rs if r["kind"] == SHOW] + news[:PER_ARTIST_EMAIL]
        for r in sorted(shown, key=lambda r: order[r["kind"]]):
            label = KIND_LABELS[r["kind"]]
            text.append(f"- {label}: {_line(r)}\n  {r['link']}")
            html.append(f"<li><b>{label}:</b> <a href='{_esc(r['link'])}'>{_esc(_line(r))}</a></li>")
        extra = len(news) - PER_ARTIST_EMAIL
        if extra > 0:
            text.append(f"- and {extra} more headline{'s' if extra > 1 else ''} on the Alerts tab")
            html.append(f"<li>and {extra} more headline{'s' if extra > 1 else ''} on the Alerts tab</li>")
        text.append("")
        html.append("</ul>")
    if app_url:
        text.append(f"All recent finds: {app_url}")
        html.append(f"<p><a href='{_esc(app_url)}'>All recent finds on the Alerts tab</a></p>")
    return subject, "\n".join(text), "<div style='font-family:sans-serif'>" + "".join(html) + "</div>"


def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("'", "&#39;").replace('"', "&quot;"))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)

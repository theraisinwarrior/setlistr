"""Concert Wrapped: a year-in-review summary. Pure pandas, no Streamlit."""
import pandas as pd

from analytics.early_fans import _roles
from analytics.passport_stats import MINUTES_PER_SONG, haversine_miles
from data.attendance import process_attendance

SKIP_ARTISTS = {"various artists"}


def leader_label(counts: pd.Series, noun: str) -> str:
    """'Name · 3×' for a clear leader; otherwise say it's a tie.

    2-3 tied: 'A, B & C tied at 2×'. More than that: '43 artists tied at 1×'.
    """
    if counts is None or counts.empty:
        return ""
    top = int(counts.max())
    tied = sorted(str(n) for n in counts[counts == top].index)
    if len(tied) == 1:
        return f"{tied[0]} · {top}×"
    if len(tied) <= 3:
        names = ", ".join(tied[:-1]) + f" & {tied[-1]}"
        return f"{names} tied at {top}×"
    return f"{len(tied)} {noun} tied at {top}×"


def available_years(df_att: pd.DataFrame) -> list:
    years = df_att["eventDate_dt"].dropna().dt.year.astype(int).unique().tolist()
    return sorted(years, reverse=True)


def _home(df_concerts: pd.DataFrame):
    geo = df_concerts.dropna(subset=["lat", "long"])
    if geo.empty:
        return None
    city, state = geo.groupby(["city", "state"], dropna=False).size().idxmax()
    home = geo[(geo["city"] == city) & (geo["state"] == state)]
    return home["lat"].mean(), home["long"].mean(), (f"{city}, {state}" if pd.notna(state) and state else city)


def _span(start, end) -> str:
    """'Jun 5–7' or 'Jun 30–Jul 2'."""
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def longest_streak(dates):
    """(nights in a row, first night, last night) for the longest run of back-to-back concert nights."""
    days = sorted(set(pd.to_datetime(pd.Series(dates)).dropna().dt.normalize()))
    if not days:
        return 0, None, None
    best, start, run_start = (1, days[0], days[0]), days[0], days[0]
    for prev, cur in zip(days, days[1:]):
        if (cur - prev).days != 1:
            run_start = cur
        n = (cur - run_start).days + 1
        if n > best[0]:
            best = (n, run_start, cur)
    return best


def busiest_week(dates):
    """(concerts, first, last) for the 7-day window with the most concert nights."""
    days = sorted(set(pd.to_datetime(pd.Series(dates)).dropna().dt.normalize()))
    best = (0, None, None)
    for i, start in enumerate(days):
        inside = [d for d in days[i:] if (d - start).days < 7]
        if len(inside) > best[0]:
            best = (len(inside), start, inside[-1])
    return best


def concert_personality(w: dict):
    """(title, reason) picked from whichever trait stands out most. Each score is trait / threshold."""
    traits = []
    if w.get("sets") and w.get("openers"):
        share = w["openers"] / w["sets"]
        traits.append((share / 0.4, "The Opener Hunter", f"{w['openers']} opening sets caught"))
    if w.get("top_venue_count", 0) >= 3:
        share = w["top_venue_count"] / w["concerts"]
        traits.append((share / 0.3, "The Venue Loyalist", f"{w['top_venue']} {w['top_venue_count']}×"))
    if w.get("top_artist_count", 0) >= 3:
        traits.append((w["top_artist_count"] / 3, "The Superfan", f"{w['top_artist']} {w['top_artist_count']}×"))
    if w.get("farthest_miles", 0) >= 100:
        traits.append((w["farthest_miles"] / 150, "The Road Tripper",
                       f"went all the way to {w['farthest_city']}"))
    if w.get("year") is not None and w.get("artists"):
        share = w.get("new_artists", 0) / w["artists"]
        traits.append((share / 0.75, "The Explorer", f"{w['new_artists']} of {w['artists']} artists were new to you"))
        traits.append((w["concerts"] / 24, "The Regular", f"a show every {max(1, round(365 / w['concerts']))} days"))
    if w.get("marathon_songs", 0) >= 30:
        traits.append((w["marathon_songs"] / 35, "The Marathoner", f"stayed for a {w['marathon_songs']}-song set"))
    traits = [t for t in traits if t[0] >= 1]
    if not traits:
        return "The Music Lover", f"{w['concerts']} night{'' if w['concerts'] == 1 else 's'} of live music"
    _, title, reason = max(traits, key=lambda t: t[0])
    return title, reason


def wrapped_summary(df_att: pd.DataFrame, year=None, rare_table=None, pop_table=None, early_table=None) -> dict:
    """Headline facts for one year (or all time when year is None). Empty dict if no shows."""
    d_all = df_att.dropna(subset=["eventDate_dt"])
    d_all = d_all[~d_all["artist"].str.lower().str.strip().isin(SKIP_ARTISTS)]
    d = d_all if year is None else d_all[d_all["eventDate_dt"].dt.year == year]
    if d.empty:
        return {}
    a, c, s = process_attendance(d.drop(columns=["eventDate_dt", "Date", "year"], errors="ignore"))
    _, c_all, _ = process_attendance(d_all.drop(columns=["eventDate_dt", "Date", "year"], errors="ignore"))

    w = {"year": year, "label": str(year) if year else "All Time"}
    w["concerts"] = int(len(c))
    w["sets"] = int(len(a[["eventDate_dt", "venue", "artist"]].drop_duplicates()))
    w["artists"] = int(a["artist"].nunique())
    w["venues"] = int(c["venue"].nunique())
    w["cities"] = int(c["city"].nunique())
    w["songs"] = int(pd.to_numeric(a["song_count"], errors="coerce").fillna(0).sum())
    w["hours"] = round(w["songs"] * MINUTES_PER_SONG / 60, 1)

    if year is not None:
        first_year = d_all.groupby("artist")["eventDate_dt"].min().dt.year
        w["new_artists"] = int((first_year == year).sum())
        prev = d_all[d_all["eventDate_dt"].dt.year == year - 1]
        w["prev_concerts"] = int(prev[["eventDate_dt", "venue"]].drop_duplicates().shape[0]) if not prev.empty else 0

    counts = a.groupby("artist")["eventDate_dt"].nunique().sort_values(ascending=False)
    w["top_artist"], w["top_artist_count"] = counts.index[0], int(counts.iloc[0])
    w["top_artist_label"] = leader_label(counts, "artists")
    top_n = int(counts.iloc[0])
    tied = counts[counts == top_n]
    if top_n > 1 and len(tied) > 1 and pop_table is not None and not pop_table.empty:
        # Tie above 1x: the biggest act (most shows logged on setlist.fm) takes it
        size = pop_table.set_index("Artist")["Shows Tracked"]
        ranked = sorted(tied.index, key=lambda n: -int(size.get(n, -1)))
        if int(size.get(ranked[0], -1)) >= 0:
            w["top_artist"], w["top_artist_count"] = ranked[0], top_n
            w["top_artist_label"] = f"{ranked[0]} · {top_n}×"
            w["top_artist_tied"] = len(tied) - 1
    venues = c["venue"].value_counts()
    w["top_venue"], w["top_venue_count"] = venues.index[0], int(venues.iloc[0])
    w["top_venue_label"] = leader_label(venues, "venues")
    months = c["eventDate_dt"].dt.strftime("%B %Y" if year is None else "%B").value_counts()
    w["busiest_month"], w["busiest_month_count"] = months.index[0], int(months.iloc[0])

    first, last = c.sort_values("eventDate_dt").iloc[0], c.sort_values("eventDate_dt").iloc[-1]
    fmt = "%b %d" if year is not None else "%b %d, %Y"

    def headliner(night):
        acts = a[(a["eventDate_dt"] == night["eventDate_dt"]) & (a["venue"] == night["venue"])]
        acts = acts.assign(n=pd.to_numeric(acts["song_count"], errors="coerce").fillna(0))
        return acts.sort_values("n", ascending=False)["artist"].iloc[0] if not acts.empty else night["artist"]

    w["first_show"] = f"{headliner(first)} at {first['venue']} ({first['eventDate_dt'].strftime(fmt)})"
    w["last_show"] = f"{headliner(last)} at {last['venue']} ({last['eventDate_dt'].strftime(fmt)})"

    a_n = a.assign(n=pd.to_numeric(a["song_count"], errors="coerce").fillna(0))
    if not a_n.empty and a_n["n"].max() > 0:
        m = a_n.sort_values(["n", "eventDate_dt"], ascending=[False, True]).iloc[0]
        w["marathon_songs"] = int(m["n"])
        w["marathon"] = f"{m['artist']} · {int(m['n'])} songs ({m['venue']}, {m['eventDate_dt'].strftime(fmt)})"

    streak, s0, s1 = longest_streak(c["eventDate_dt"])
    week, w0, w1 = busiest_week(c["eventDate_dt"])
    if streak >= 2:
        w["streak"] = f"{streak} nights in a row ({_span(s0, s1)}{'' if year else f', {s1.year}'})"
    elif week >= 2:
        w["streak"] = f"{week} shows in one week ({_span(w0, w1)}{'' if year else f', {w1.year}'})"

    roles = _roles(d)
    if not roles.empty:
        w["openers"] = int((roles["role"] == "support").sum())

    if not s.empty:
        top_song = s["track_artist"].value_counts()
        if top_song.iloc[0] >= 2:
            w["top_song"], w["top_song_count"] = top_song.index[0], int(top_song.iloc[0])

    home = _home(c_all)
    geo = c.dropna(subset=["lat", "long"])
    if home and not geo.empty:
        miles = geo.apply(lambda r: haversine_miles(home[0], home[1], r["lat"], r["long"]), axis=1)
        far = geo.loc[miles.idxmax()]
        if miles.max() >= 25:
            w["farthest"] = f"{far['city']} ({round(miles.max()):,} miles from {home[2]})"
            w["farthest_miles"], w["farthest_city"] = int(round(miles.max())), str(far["city"])
        round_trip = int(round(2 * miles.sum()))
        if round_trip >= 50:
            w["miles"] = round_trip

    if rare_table is not None and not rare_table.empty:
        r = rare_table
        if year is not None:
            r = r[r["Heard On"].astype(str).str[-4:] == str(year)]
        if not r.empty:
            top = r.iloc[0]
            w["rarest_song"] = f"{top['Song']} by {top['Artist']}"
            w["rarest_detail"] = str(top["Played In"])

    if pop_table is not None and not pop_table.empty:
        seen = set(a["artist"])
        p = pop_table[pop_table["Artist"].isin(seen)].sort_values("Shows Tracked", ascending=False)
        if len(p) >= 2:
            def logged(row):
                n = int(row["Shows Tracked"])
                return f"{row['Artist']} ({n:,} show{'' if n == 1 else 's'} logged)"
            w["biggest_act"], w["smallest_act"] = logged(p.iloc[0]), logged(p.iloc[-1])

    if early_table is not None and not early_table.empty:
        e = early_table.copy()  # already ranked by rank_early_table, biggest glow-up first
        before = pd.to_numeric(e["Shows Before"], errors="coerce")
        since = pd.to_numeric(e["Shows Since"], errors="coerce")
        e = e[(before > 0) & (since >= 2 * before) & e["Glow-up"].astype(str).str.startswith("×")]
        if year is not None:
            e = e[e["Date"].astype(str).str[-4:] == str(year)]
        if not e.empty:
            top = e.iloc[0]
            w["glow_up"] = (f"{top['Artist']}, opening for {top['Opened For']} ({int(top['Shows Before']):,} "
                            f"shows before you saw them, {int(top['Shows Since']):,} since)")

    w["personality"], w["personality_reason"] = concert_personality(w)
    return w


def highlight_lines(w: dict) -> list:
    """[(label, value)] shown on the card and in the downloadable image, in order."""
    out = [("Top artist", w["top_artist_label"]), ("Top venue", w["top_venue_label"])]
    if "biggest_act" in w:
        out.append(("Biggest act", w["biggest_act"]))
    if "smallest_act" in w:
        out.append(("Smallest act you caught", w["smallest_act"]))
    if "rarest_song" in w:
        out.append(("Rarest song you heard", f"{w['rarest_song']} ({w['rarest_detail']})"))
    if "top_song" in w:
        out.append(("Most heard song", f"{w['top_song']} · {w['top_song_count']}×"))
    if "marathon" in w:
        out.append(("Marathon set", w["marathon"]))
    if "glow_up" in w:
        out.append(("Saw them before they blew up", w["glow_up"]))
    return out  # farthest trip is shown below the card, to keep the image phone-sized

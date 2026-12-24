"""Concert Alerts: the artists the alerts Action watches, and what it has found lately.

The checking and emailing happen in .github/workflows/concert-alerts.yml (scripts/check_alerts.py),
not here. This page only shows alerts_found.csv and edits alerts_artists.csv (owner only).
"""
import pandas as pd
import streamlit as st

from analytics.alerts import (KIND_LABELS, NEWS_OFF, NEWS_PRESALE, PRESALE, SHOW, TOP, TOUR, news_mode,
                              now_utc, recent_finds, show_watch_row, upcoming_shows)
from analytics.watchlist import FIELDS
from data.store import (get_alert_artists, get_alert_found, get_watchlist, load_alert_artists_csv,
                        load_alert_found_csv, save_alert_artists, save_watchlist)
from services.auth import get_github_token, is_owner
from services.github_store import GitHubStoreError

REPO = st.secrets.get("GITHUB_REPO", "theraisinwarrior/setlistr")

st.title("🔔 Concert Alerts")
st.caption("Tour announcements, presale signups and shows near NYC for the artists below. "
           "Checked once a day overnight; new finds are emailed.")

owner, token = is_owner(), get_github_token()
can_save = owner and bool(token)

# Read from GitHub when possible: the Action commits new finds between app deploys.
artists, found = load_alert_artists_csv(), load_alert_found_csv()
if token:
    try:
        artists, found = get_alert_artists(REPO, token), get_alert_found(REPO, token)
    except GitHubStoreError as e:
        st.warning(f"{e} Showing the lists from the last deploy.")

if msg := st.session_state.pop("alerts_saved", ""):
    st.success(msg)

# ---------- recent finds ----------
def _k(text) -> str:
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def add_to_watchlist(rows: list) -> None:
    """Commit the picked shows to watchlist.csv (My Shows → Want to See), skipping ones already there."""
    new = [show_watch_row(r) for r in rows]

    def change(df):
        have = {(_k(a), str(d)) for a, d in zip(df["artist"], df["date"])}
        add = [r for r in new if (_k(r["artist"]), r["date"]) not in have]
        return pd.concat([df, pd.DataFrame(add, columns=FIELDS)], ignore_index=True)
    try:
        with st.spinner("Saving..."):
            save_watchlist(REPO, token, change, f"Watchlist: add {len(new)} show(s) from Concert Alerts")
    except GitHubStoreError as e:
        st.error(str(e))
        return
    st.session_state["alerts_saved"] = f"Added {len(new)} show(s) to Want to See on My Shows."
    st.rerun()


st.subheader("Recent finds")
now = now_utc()
today = pd.Timestamp(now).tz_convert("America/New_York").strftime("%Y-%m-%d")
recent = recent_finds(found, now, days=30)
shows = upcoming_shows(found, today)
counts = {PRESALE: (recent["kind"] == PRESALE).sum(), TOUR: (recent["kind"] == TOUR).sum(), SHOW: len(shows)}
labels = {PRESALE: KIND_LABELS[PRESALE], TOUR: KIND_LABELS[TOUR], SHOW: "Upcoming shows near NYC"}
if recent.empty and shows.empty:
    st.info("Nothing found yet. The first check records what's already out there without emailing, "
            "so it may take a day or two to fill in.")
else:
    tabs = st.tabs([f"{labels[k]} ({counts[k]})" for k in (PRESALE, TOUR, SHOW)])
    for tab, kind in zip(tabs, (PRESALE, TOUR)):
        part = recent[recent["kind"] == kind]
        with tab:
            if part.empty:
                st.caption("None in the last 30 days.")
                continue
            when = pd.to_datetime(part["found_at"], utc=True).dt.tz_convert("America/New_York")
            table = part.assign(Found=when.dt.strftime("%b %-d, %-I:%M %p")).rename(
                columns={"artist": "Artist", "title": "Headline", "source": "Source", "link": "Link"}
            )[["Artist", "Headline", "Source", "Found", "Link"]]
            st.dataframe(table, hide_index=True, use_container_width=True,
                         column_config={"Link": st.column_config.LinkColumn("Link", display_text="Read")})
    with tabs[2]:
        if shows.empty:
            st.caption("No upcoming shows found.")
        else:
            listed = set()
            if can_save:
                try:
                    w = get_watchlist(REPO, token)
                    listed = {(_k(a), str(d)) for a, d in zip(w["artist"], w["date"])}
                except GitHubStoreError:
                    pass
            table = shows.rename(columns={"artist": "Artist", "event_date": "Date", "venue": "Venue",
                                          "link": "Link"})[["Artist", "Date", "Venue", "Link"]]
            table.insert(0, "On list", [("⭐" if (_k(a), d) in listed else "")
                                        for a, d in zip(shows["artist"], shows["event_date"])])
            config = {"Link": st.column_config.LinkColumn("Link", display_text="Tickets"),
                      "On list": st.column_config.TextColumn("On list", width="small")}
            if can_save:
                st.caption("Tick shows on the left, then add them to Want to See on My Shows. "
                           "⭐ = already on your list.")
                pick = st.dataframe(table, hide_index=True, use_container_width=True, column_config=config,
                                    on_select="rerun", selection_mode="multi-row", key="show_pick")
                rows = [shows.iloc[i].to_dict() for i in pick.selection.rows]
                if st.button(f"➕ Add {len(rows)} to Want to See" if rows else "➕ Add to Want to See",
                             disabled=not rows):
                    add_to_watchlist(rows)
            else:
                st.dataframe(table.drop(columns="On list"), hide_index=True, use_container_width=True,
                             column_config=config)

# ---------- tracked artists ----------
st.subheader(f"Tracked artists ({len(artists)})")
if can_save:
    st.caption("Add a row at the bottom, or select rows and press the trash icon to remove them, then "
               "save. **news_query** is optional: a tighter search for names that are everyday words "
               "(like `\"Goose\" band`). **news**: blank = all ticket news, presale = only presale and signup "
               "news, off = SeatGeek only (for names like Boston). **group** is just a label "
               "(top Spotify artists or Songkick follows). **aliases**: other names the act is billed as, "
               "separated by `;` (like `Nathaniel Rateliff` for Nathaniel Rateliff & The Night Sweats). "
               "\"The\", \"Band\" and & vs and are already handled.")
    edited = st.data_editor(
        artists, num_rows="dynamic", use_container_width=True, hide_index=True, key="alerts_editor",
        column_config={
            "artist": st.column_config.TextColumn("artist", required=True),
            "news_query": st.column_config.TextColumn("news_query"),
            "news": st.column_config.SelectboxColumn("news", options=["", NEWS_PRESALE, NEWS_OFF]),
            "group": st.column_config.SelectboxColumn("group", options=[TOP, "songkick"], default="songkick"),
            "aliases": st.column_config.TextColumn("aliases"),
        })
    edited = edited.fillna("")
    if st.button("💾 Save artists", disabled=edited.equals(artists)):
        before = set(artists["artist"].str.lower())
        after = set(edited["artist"].astype(str).str.strip().str.lower()) - {""}
        added, removed = len(after - before), len(before - after)
        try:
            with st.spinner("Saving..."):
                save_alert_artists(REPO, token, edited,
                                   f"Alerts: {added} added, {removed} removed" if added or removed
                                   else "Alerts: edit artists")
        except GitHubStoreError as e:
            st.error(str(e))
        else:
            st.session_state["alerts_saved"] = ("Saved. New artists are checked on the next run; their "
                                                "first finds show here without an email.")
            st.rerun()
else:
    notes = {NEWS_PRESALE: "Presale news only", NEWS_OFF: "Shows only (no news)", "": ""}
    view = pd.DataFrame({"Artist": artists["artist"],
                         "From": artists["group"].map(lambda g: "Top Spotify" if g in ("", TOP) else "Songkick"),
                         "Note": artists["news"].map(lambda v: notes[news_mode(v)])})
    st.dataframe(view, hide_index=True, use_container_width=True)
    if owner and not token:
        st.caption("Add GITHUB_TOKEN to the app's secrets to edit this list here.")

"""Concert Alerts: the artists the alerts Action watches, and what it has found lately.

The checking and emailing happen in .github/workflows/concert-alerts.yml (scripts/check_alerts.py),
not here. This page only shows alerts_found.csv and edits alerts_artists.csv (owner only).
"""
import pandas as pd
import streamlit as st

from analytics.alerts import KIND_LABELS, PRESALE, SHOW, TOUR, now_utc, recent_finds, yes
from data.store import (get_alert_artists, get_alert_found, load_alert_artists_csv,
                        load_alert_found_csv, save_alert_artists)
from services.auth import get_github_token, is_owner
from services.github_store import GitHubStoreError

REPO = st.secrets.get("GITHUB_REPO", "theraisinwarrior/setlistr")

st.title("🔔 Concert Alerts")
st.caption("Tour announcements, presale signups and shows near NYC for the artists below. "
           "Checked about every hour; new finds are emailed.")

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
st.subheader("Recent finds")
recent = recent_finds(found, now_utc(), days=30)
if recent.empty:
    st.info("Nothing found in the last 30 days yet. The first check records what's already out "
            "there without emailing, so it may take a day or two to fill in.")
else:
    when = pd.to_datetime(recent["found_at"], utc=True).dt.tz_convert("America/New_York")
    recent = recent.assign(Found=when.dt.strftime("%b %-d, %-I:%M %p"))
    tabs = st.tabs([f"{KIND_LABELS[k]} ({(recent['kind'] == k).sum()})" for k in (PRESALE, TOUR, SHOW)])
    for tab, kind in zip(tabs, (PRESALE, TOUR, SHOW)):
        part = recent[recent["kind"] == kind]
        with tab:
            if part.empty:
                st.caption("None in the last 30 days.")
                continue
            if kind == SHOW:
                table = part.rename(columns={"artist": "Artist", "event_date": "Date", "venue": "Venue",
                                             "link": "Link"})[["Artist", "Date", "Venue", "Found", "Link"]]
                label = "Tickets"
            else:
                table = part.rename(columns={"artist": "Artist", "title": "Headline", "source": "Source",
                                             "link": "Link"})[["Artist", "Headline", "Source", "Found", "Link"]]
                label = "Read"
            st.dataframe(table, hide_index=True, use_container_width=True,
                         column_config={"Link": st.column_config.LinkColumn("Link", display_text=label)})

# ---------- tracked artists ----------
st.subheader(f"Tracked artists ({len(artists)})")
if can_save:
    st.caption("Add a row at the bottom, or select rows and press the trash icon to remove them, then "
               "save. **news_query** is optional: a tighter search for names that are everyday words "
               "(like `\"Goose\" band`). **presale_only** = yes keeps only presale and signup news.")
    edited = st.data_editor(
        artists, num_rows="dynamic", use_container_width=True, hide_index=True, key="alerts_editor",
        column_config={
            "artist": st.column_config.TextColumn("artist", required=True),
            "news_query": st.column_config.TextColumn("news_query"),
            "presale_only": st.column_config.SelectboxColumn("presale_only", options=["", "yes"]),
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
    view = artists.assign(presale_only=artists["presale_only"].map(lambda v: "Presale news only" if yes(v) else ""))
    st.dataframe(view.rename(columns={"artist": "Artist", "presale_only": "Note"})[["Artist", "Note"]],
                 hide_index=True, use_container_width=True)
    if owner and not token:
        st.caption("Add GITHUB_TOKEN to the app's secrets to edit this list here.")

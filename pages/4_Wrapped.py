"""Concert Wrapped: a shareable year-in-review of anyone's setlist.fm concerts."""
from datetime import datetime
from html import escape

import pandas as pd
import streamlit as st

from analytics.career import drop_covers, floor_by_times_heard
from analytics.early_fans import rank_early_table
from analytics.popularity import artists_to_scan, rank_artists_by_popularity
from analytics.wrapped import SKIP_ARTISTS, available_years, highlight_lines, wrapped_summary
from analytics.wrapped_image import render_wrapped_png
from data.attendance import apply_venue_overrides, process_attendance, split_upcoming
from data.snapshots import load_snapshot
from data.store import get_artist_show_count, load_csv_attendance, load_venue_overrides, sync_attended_shows
from services.auth import get_setlist_api_key
from services.setlistfm import SetlistFmError

st.title("🎁 Concert Wrapped")
st.caption("A year in live music for any setlist.fm user. Download the card to share it.")

api_key = get_setlist_api_key()
owner = st.secrets.get("SETLISTFM_USERNAME", "raisinwarrior")
username = st.text_input("setlist.fm username", value=owner, key="wrapped_user",
                         help="Anyone who marks concerts as \"I was there\" on setlist.fm.").strip() or owner
is_owner = username.lower() == owner.lower()

raw = None
if api_key:
    try:
        with st.spinner(f"Loading concerts for {username} from setlist.fm..."):
            raw = sync_attended_shows(username, api_key)
        if raw is not None and not raw.empty:
            raw, _ = apply_venue_overrides(raw, load_venue_overrides())
    except SetlistFmError as e:
        if not is_owner:
            st.error(str(e))
            st.stop()
        st.warning(f"{e} Showing the saved CSV instead.")
elif not is_owner:
    st.warning("Add a Setlist.fm API key to look up other users.")
    st.stop()

if raw is None or raw.empty:
    if not is_owner:
        st.info(f"{username} hasn't marked any concerts as attended on setlist.fm yet.")
        st.stop()
    try:
        raw = load_csv_attendance()
    except FileNotFoundError:
        st.info("No concert data yet. Mark shows as attended on setlist.fm.")
        st.stop()

raw, _ = split_upcoming(raw)  # upcoming shows haven't happened yet, so they don't count
if raw.empty:
    st.info("No past concerts yet.")
    st.stop()
df_att, _, _ = process_attendance(raw)
years = available_years(df_att)
if not years:
    st.info("No dated concerts found.")
    st.stop()

choices = [str(y) for y in years] + ["All Time"]
pick = st.segmented_control("Year", choices, default=choices[0], key=f"wrapped_year_{username.lower()}")
if pick not in choices:
    pick = choices[0]
year = None if pick == "All Time" else int(pick)


def _table(state_key, snap_kind):
    """Rarest-song and popularity results are the owner's scans, so only use them for the owner."""
    if not is_owner:
        return None
    need = "Times Played" if snap_kind == "rare_songs" else "Shows Tracked"
    res = st.session_state.get(state_key)
    if res and not res["table"].empty and need in res["table"].columns:
        return res["table"]
    snap = load_snapshot(snap_kind)
    return snap["table"] if snap and need in snap["table"].columns else None


MAX_GAP_LOOKUPS = 20  # new artists to look up per view; each count is cached for a week


def _fill_pop_gaps(pop_table):
    """Look up artists the saved popularity scan doesn't know yet (seen after it was made)."""
    if pop_table is None or not api_key:
        return pop_table
    d = df_att if year is None else df_att[df_att["eventDate_dt"].dt.year == year]
    known = set(pop_table["Artist"])
    plan = [(a, m) for a, m in artists_to_scan(d)
            if a not in known and a.lower().strip() not in SKIP_ARTISTS][:MAX_GAP_LOOKUPS]
    counts = {}
    if plan:
        with st.spinner(f"Checking {len(plan)} newer artist{'s' if len(plan) > 1 else ''} on setlist.fm..."):
            for _, mbid in plan:
                try:
                    counts[mbid] = get_artist_show_count(mbid, api_key)
                except SetlistFmError:
                    break  # rate-limited: show what we have, failures aren't cached
    if not counts:
        return pop_table
    extra = rank_artists_by_popularity(d, counts)
    return pd.concat([pop_table, extra[pop_table.columns.intersection(extra.columns)]], ignore_index=True)


rare_table = _table("rare_result", "rare_songs")
if rare_table is not None:
    rare_table = drop_covers(floor_by_times_heard(rare_table, df_att), df_att)  # covers: one-off tributes
pop_table = _fill_pop_gaps(_table("pop_result", "artist_popularity"))
early_snap = load_snapshot("early_fans") if is_owner else None
early_table = rank_early_table(early_snap["table"]) if early_snap else None
w = wrapped_summary(df_att, year, rare_table, pop_table, early_table)
if not w:
    st.info(f"No concerts in {pick}.")
    st.stop()

highlights = highlight_lines(w)


def stat(value, label):
    return (f'<div style="flex:1 1 120px;min-width:110px;">'
            f'<div style="font-size:2.4rem;font-weight:800;line-height:1.1;">{escape(str(value))}</div>'
            f'<div style="font-size:0.85rem;opacity:0.85;text-transform:uppercase;letter-spacing:0.06em;">{label}</div></div>')


def line(label, value):
    return (f'<div style="margin-top:0.9rem;"><div style="font-size:0.8rem;opacity:0.8;text-transform:uppercase;'
            f'letter-spacing:0.06em;">{escape(label)}</div><div style="font-size:1.25rem;font-weight:700;">'
            f'{escape(value)}</div></div>')


card = f"""
<div style="background:linear-gradient(135deg,#1DB954 0%,#0f6b8f 55%,#5b2a86 100%);color:#fff;
            border-radius:18px;padding:28px 30px;margin:8px 0 12px 0;box-shadow:0 6px 24px rgba(0,0,0,0.18);">
  <div style="font-size:0.9rem;letter-spacing:0.12em;text-transform:uppercase;opacity:0.9;">Setlistr · {escape(username)}</div>
  <div style="font-size:2.2rem;font-weight:800;margin:4px 0 6px 0;">{escape(w['label'])} Concert Wrapped 🎁</div>
  <div style="display:inline-block;background:rgba(255,255,255,0.18);border-radius:999px;padding:6px 16px;margin:0 0 18px 0;">
    <span style="font-weight:800;">{escape(w['personality'])}</span>
    <span style="opacity:0.9;"> · {escape(w['personality_reason'])}</span>
  </div>
  <div style="display:flex;flex-wrap:wrap;gap:18px;">
    {stat(w['concerts'], 'concerts')}{stat(w['artists'], 'artists')}{stat(f"{w['songs']:,}", 'songs heard')}{stat(w['hours'], 'hours of music')}
  </div>
  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 28px;">
    {''.join(line(lbl, val) for lbl, val in highlights)}
  </div>
</div>
"""
# one line, so Markdown never mistakes indented HTML for a code block
st.markdown("".join(part.strip() for part in card.splitlines()), unsafe_allow_html=True)

st.download_button(
    "📸 Download as image", mime="image/png", use_container_width=True,
    file_name=f"concert-wrapped-{username}-{w['label'].replace(' ', '-').lower()}.png",
    data=render_wrapped_png(w, username, highlights),
    help="A 1080-pixel-wide PNG, sized for sharing on a phone.")

m1, m2, m3, m4 = st.columns(4)
if year is not None:
    delta = w["concerts"] - w.get("prev_concerts", 0)
    m1.metric("Concerts", w["concerts"], f"{delta:+d} vs {year - 1}" if w.get("prev_concerts") else None)
    m2.metric("New artists", w["new_artists"], help="Artists seen live for the first time that year.")
else:
    m1.metric("Concerts", w["concerts"])
    m2.metric("Sets seen", w["sets"])
m3.metric("Venues", w["venues"])
m4.metric("Cities", w["cities"])

d1, d2 = st.columns(2)
with d1:
    st.markdown(f"**🗓️ Busiest month:** {w['busiest_month']} ({w['busiest_month_count']} concerts)")
    if "streak" in w:
        st.markdown(f"**🔥 Longest streak:** {w['streak']}")
    st.markdown(f"**🎬 First show:** {w['first_show']}")
    st.markdown(f"**🎬 Last show:** {w['last_show']}")
with d2:
    if "miles" in w:
        st.markdown(f"**🚗 Miles traveled:** about {w['miles']:,} round trip from home")
    st.markdown(f"**🎤 Sets seen:** {w['sets']} (openers and headliners)")
    if w.get("openers"):
        st.markdown(f"**🌱 Opening sets caught:** {w['openers']}")
    if "biggest_act" in w:
        st.markdown(f"**🏟️ Biggest act:** {w['biggest_act']}")
    if year is not None and year == datetime.now().year:
        st.caption("This year isn't over yet, so the numbers will keep growing.")
if not is_owner:
    st.caption("Rarest song, smallest and biggest act, and the early-sighting glow-up come from scans of "
               "the app owner's history, so they're only shown on the owner's Wrapped.")

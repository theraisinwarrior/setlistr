"""Predict the Setlist: each song's chance of being played at an artist's upcoming show."""
from dataclasses import replace
from datetime import date

import pandas as pd
import spotipy
import streamlit as st

from analytics.predict import (BASELINE, DEFAULT, LOOKBACK, MIN_CALIBRATION_SHOWS, TOUR_LEAN, WINDOW_OPTIONS,
                               backtest, backtest_targets, calibrate, choose_window, clean_shows, compare_actual, cover_artists,
                               current_tour, expected_song_count, find_show, predict, show_songs)
from data.store import get_artist_setlist_detail_page
from services.auth import get_active_token, get_authorize_url, get_setlist_api_key, is_spotify_connected
from services.setlistfm import SetlistFmError, get_mbid_from_name
from services.spotify_export import create_playlist

BACKTEST_SHOWS = 40  # past shows replayed to check (and calibrate) the predictions
MAX_PAGES = 15       # 15 pages x 20 setlists; stops runaway paging for very busy artists

st.title("🔮 Predict the Setlist")
st.caption("Pick an artist and a show date to see how likely each song is to be played, "
           "based on their recent setlists on setlist.fm.")

api_key = get_setlist_api_key()

c1, c2, c3 = st.columns([3, 2, 2])
artist_input = c1.text_input("Artist", key="pred_artist", placeholder="e.g. LCD Soundsystem")
show_day = c2.date_input("Show date", value=date.today(), key="pred_date",
                         help="Only shows before this date are used.")
lookback = c3.number_input("Past shows to use", 20, 250, LOOKBACK, step=10, key="pred_lookback")

if st.button("🔮 Predict", type="primary", use_container_width=True, disabled=not artist_input.strip()):
    if not api_key:
        st.error("Add a Setlist.fm API key in Secrets or the sidebar.")
    else:
        try:
            with st.spinner("Finding the artist on setlist.fm..."):
                mbid, name = get_mbid_from_name(artist_input, api_key)
            if not mbid:
                st.error(f"Couldn't find an artist matching '{artist_input}' on setlist.fm.")
            else:
                pages, need = [], int(lookback) + BACKTEST_SHOWS
                with st.spinner(f"Loading {name}'s setlists..."):
                    for p in range(1, MAX_PAGES + 1):
                        page = get_artist_setlist_detail_page(mbid, p, api_key)  # cached 12 hours
                        pages.append(page)
                        if (not page["shows"] or p * page["per_page"] >= page["total"]
                                or len(clean_shows(pages, before=show_day)) >= need):
                            break
                st.session_state["pred"] = {"artist": name, "day": show_day, "pages": pages}
                st.session_state.pop("pred_report", None)
        except SetlistFmError as e:
            st.error(str(e))

res = st.session_state.get("pred")
if not res:
    st.stop()

artist, day, pages = res["artist"], res["day"], res["pages"]
if day != show_day:
    st.info("You changed the date. Press Predict to update.")

shows = clean_shows(pages, before=day)
if not shows:
    st.warning(f"No full setlists for {artist} before {day:%b %d, %Y} on setlist.fm.")
    st.stop()

used = shows[:int(lookback)]

# Tour bias: shows from other tours can count less, or not at all. "This tour" is the latest
# show's tour name on setlist.fm; the backtest uses the latest earlier show's tour each time.
TOUR_MODES = {"All shows equally": 1.0, "Lean on this tour": TOUR_LEAN, "This tour only": 0.0}
tour = current_tour(used)
tour_n = sum(s.get("tour", "") == tour for s in used) if tour else 0
mode = st.radio(f"Current tour: {tour} ({tour_n} of {len(used)} shows)" if tour
                else "Current tour: setlist.fm has no tour name for the latest show",
                list(TOUR_MODES), horizontal=True, key="pred_tour", disabled=not tour,
                help=f"Lean counts shows from other tours at {TOUR_LEAN:.0%} weight. "
                     "Check the backtest below to see whether it helps for this artist.")
tour_weight = TOUR_MODES[mode] if tour else 1.0

targets = backtest_targets(shows, int(lookback), BACKTEST_SHOWS)  # each uses only earlier shows

# Recent window: how many of the latest shows the "recent" part of the score looks at. Auto picks
# from WINDOW_OPTIONS on the older replayed shows and is checked on the newest ones.
WINDOWS = {"Auto": None, **{f"Last {n}": n for n in WINDOW_OPTIONS}}
win_pick = st.radio("Recent window", list(WINDOWS), horizontal=True, key="pred_window",
                    help="How many of the latest shows count as \"recent\". Artists who play often "
                         "(LCD) do best with 12; ones with sparse, spread-out setlists can do better with 3.")
auto = choose_window(shows, DEFAULT, int(lookback), targets, tour_weight) if WINDOWS[win_pick] is None else None
W = auto["weights"] if auto else replace(DEFAULT, window=WINDOWS[win_pick])

bt = backtest(shows, W, int(lookback), targets, tour_weight)
bt_base = backtest(shows, BASELINE, int(lookback), targets)
bt_all = backtest(shows, W, int(lookback), targets) if tour_weight < 1 else None
calib = calibrate(bt)
rows = predict(shows, W, int(lookback), calibration=calib, tour_weight=tour_weight)
expected = expected_song_count([s for s in used if s.get("tour", "") == tour] if tour_weight == 0
                               else shows)

st.subheader(f"{artist} · {day:%b %d, %Y}")
m1, m2, m3 = st.columns(3)
m1.metric("Shows analyzed", len(used),
          help=f"{used[-1]['date']:%b %d, %Y} to {used[0]['date']:%b %d, %Y}. Empty, partial and "
               "snippet setlists are skipped.")
m2.metric("Expected songs", expected, help="Median song count of the last 12 shows.")
if bt["shows"]:
    m3.metric("Backtest", f"{bt['rate']:.0%}", f"{100 * (bt['rate'] - bt_base['rate']):+.1f} pts vs. last-12 only",
              help=f"Replaying the last {len(bt['shows'])} shows with only earlier data, "
                   f"{bt['hits']} of the {bt['n']} top-N picks were played (N = that night's song count). "
                   f"Ranking by last-12 play rate alone got {bt_base['hits']}."
                   + (f" Counting all tours equally got {bt_all['hits']}." if bt_all else ""))
if auto and auto["test_n"]:
    others = ", ".join(f"last {n}: {auto['test_rates'][n]:.0%}" for n in WINDOW_OPTIONS if n != auto["window"])
    st.caption(f"Auto picked the last {auto['window']} shows using the older {auto['pick_n']} replayed shows. "
               f"On the newest {auto['test_n']}, which it didn't see, last {auto['window']} got "
               f"{auto['test_rates'][auto['window']]:.0%} ({others}).")
if bt_all and bt["shows"]:
    better = bt["hits"] - bt_all["hits"]
    margin = max(2, round(0.01 * bt["n"]))  # smaller gaps are noise
    st.caption(f"Tour setting in the backtest: {bt['hits']} hits vs. {bt_all['hits']} counting all tours "
               f"equally ({'+' if better >= 0 else ''}{better}). "
               + ("It helps for this artist." if better > margin else
                  "It hurts for this artist, so All shows equally is the better pick." if better < -margin else
                  "That's about the same, within a song or two."))

if calib:
    value_col, value_label = "Odds", "Odds"
    st.caption(f"Odds come from replaying the last {len(bt['shows'])} shows: each song gets the share "
               "of similar-scoring songs that were actually played in those replays.")
else:
    value_col, value_label = "Score", "Score"
    st.caption(f"Showing a raw score, not odds: calibrating needs at least {MIN_CALIBRATION_SHOWS} "
               f"backtested shows and {artist} has {len(bt['shows'])} here.")

table = pd.DataFrame([{
    "#": i + 1, "Song": r["song"],
    value_col: (r["odds"] if calib else r["score"]) * 100,
    f"Last {W.window}": f"{r['last12']}/{r['last12_n']}",
    "All Shows": f"{r['plays']}/{r['shows']}",
    "Trend": r["trend"], "Role": r["role"],
} for i, r in enumerate(rows)])
st.dataframe(
    table, hide_index=True, use_container_width=True, height=min(700, 38 + 35 * len(table)),
    column_config={value_col: st.column_config.ProgressColumn(
        value_label, min_value=0, max_value=100, format="%.0f%%" if calib else "%.0f")})

# A setlist already on the date (picking a past date) shows how the prediction would have done.
actual = find_show(pages, day)
actual_songs = [name for _, name, _ in show_songs(actual)] if actual else []
if actual_songs:
    cmp = compare_actual(rows, actual_songs)
    st.success(f"setlist.fm has the real setlist for this date: {cmp['hits']} of the top "
               f"{cmp['n']} predictions were played.")
    with st.expander("Compare with the real setlist"):
        st.write("**Predicted and played:** " + (", ".join(cmp["hit"]) or "none"))
        st.write("**Predicted, not played:** " + (", ".join(cmp["missed"]) or "none"))
        st.write("**Played, not predicted:** " + (", ".join(cmp["surprises"]) or "none"))

if bt["shows"]:
    with st.expander(f"📈 Backtest: last {len(bt['shows'])} shows"):
        st.dataframe(pd.DataFrame([{"Date": s["date"].strftime("%m-%d-%Y"), "Venue": s["venue"],
                                    "Top-N Hits": f"{s['hits']}/{s['n']}",
                                    "Last-12 Only": f"{b['hits']}/{b['n']}",
                                    **({"All Tours Equally": f"{a['hits']}/{a['n']}"} if bt_all else {}),
                                    "Hit Rate": round(100 * s["hits"] / s["n"])}
                                   for s, b, a in zip(bt["shows"], bt_base["shows"],
                                                      (bt_all or bt_base)["shows"])]),
                     hide_index=True, use_container_width=True,
                     column_config={"Hit Rate": st.column_config.NumberColumn(format="%d%%")})

st.divider()
st.subheader("🎧 Make a playlist")
# Keyed by the prediction, so the box resets to the new median when you switch artist or date
# (with a fixed key Streamlit kept the first artist's number).
top_n = st.number_input("Top songs", 1, max(1, len(rows)), min(expected or 20, len(rows)),
                        key=f"pred_top_n_{artist}_{day}",
                        help="Starts at the median song count of the last 12 shows.")
if not is_spotify_connected():
    st.info("Connect Spotify in the sidebar to save these songs as a playlist.")
    st.link_button("🎵 Connect Spotify", get_authorize_url())
elif st.button(f"✨ Create playlist (top {int(top_n)})", use_container_width=True, key="pred_go"):
    covers = cover_artists(pages)
    with st.spinner("Searching Spotify and building your playlist..."):
        try:
            token = get_active_token()
            if not token:
                st.error("Couldn't get a Spotify login. Reconnect in the sidebar.")
            else:
                pl_name = f"{artist} Predicted Setlist · {day:%b %-d, %Y}"
                playlist, report = create_playlist(
                    spotipy.Spotify(auth=token),
                    [{"artist": artist, "song": r["song"], "original": covers.get(r["id"])}
                     for r in rows[:int(top_n)]],
                    pl_name, description="The most likely songs, by Setlistr's Predict the Setlist.")
                st.session_state["pred_report"] = report
                if playlist:
                    st.balloons()
                    ok = int((report["Status"] == "✅ Matched").sum())
                    st.success(f"🎉 Created '{pl_name}' with {ok} of {len(report)} songs!")
                    st.markdown(f"### 👉 [Open it in Spotify]({playlist['external_urls']['spotify']})")
                else:
                    st.error("Couldn't match any of these songs on Spotify. See the report below.")
        except Exception as e:
            st.error(f"Failed to create playlist: {e}")

rep = st.session_state.get("pred_report")
if rep is not None and not rep.empty:
    ok = int((rep["Status"] == "✅ Matched").sum())
    with st.expander(f"📋 Track matching report ({ok}/{len(rep)} matched)"):
        st.dataframe(rep, use_container_width=True, hide_index=True)

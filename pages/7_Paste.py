"""Paste a Setlist: turn any one setlist (pasted songs or a setlist.fm link) into a Spotify playlist."""
import hashlib

import pandas as pd
import spotipy
import streamlit as st

from analytics.paste_setlist import (LINE_FORMATS, parse_pasted_setlist, parse_setlist_id,
                                     setlist_title, setlist_tracks)
from data.store import get_setlist
from services.auth import get_active_token, get_authorize_url, get_setlist_api_key, is_spotify_connected
from services.setlistfm import SetlistFmError
from services.spotify_export import create_playlist

st.title("📋 Paste a Setlist")
st.write("Paste any setlist, or a setlist.fm link, and turn it into a Spotify playlist in the same order. "
         "It doesn't have to be a show you went to.")

link_tab, text_tab = st.tabs(["🔗 setlist.fm link", "✍️ Paste songs"])

tracks, default_name, source_key = [], "", ""

with link_tab:
    link = st.text_input("setlist.fm link",
                         placeholder="https://www.setlist.fm/setlist/artist/2024/venue-city-1a2b3c4d.html",
                         key="paste_link")
    if link.strip():
        setlist_id = parse_setlist_id(link)
        api_key = get_setlist_api_key()
        if not setlist_id:
            st.warning("That doesn't look like a setlist.fm setlist link. It should end in something "
                       "like -1a2b3c4d.html.")
        elif not api_key:
            st.error("No Setlist.fm API key is set in Secrets.")
        else:
            try:
                with st.spinner("Getting the setlist from setlist.fm..."):
                    setlist = get_setlist(setlist_id, api_key)  # cached, so reruns don't re-fetch
            except SetlistFmError as e:
                setlist = None
                st.error(f"Couldn't load that setlist: {e}")
            if setlist == {}:
                st.warning("setlist.fm has no setlist at that link.")
            elif setlist:
                tracks = setlist_tracks(setlist)
                default_name = setlist_title(setlist)
                source_key = f"link_{setlist_id}"
                st.caption(f"**{default_name}**" + (f" · [View on setlist.fm]({setlist['url']})"
                                                    if setlist.get("url") else ""))
                if not tracks:
                    st.warning("This setlist has no songs yet (it may be empty, cancelled, or not filled in).")

with text_tab:
    c1, c2 = st.columns([3, 2])
    with c1:
        paste_artist = st.text_input("Artist", key="paste_artist",
                                     help="Used for every song, unless the line format below gives each "
                                          "line its own artist.")
    with c2:
        fmt_label = st.radio("Each line is", list(LINE_FORMATS), key="paste_fmt", horizontal=True)
    pasted = st.text_area("Songs, one per line", key="paste_text", height=260,
                          placeholder="1. Motion Sickness\n2. Kyoto\n3. Garden Song\nEncore:\n"
                                      "4. Hallelujah (Leonard Cohen cover)")
    st.caption("Numbers, durations, \"Encore:\" lines and \"(with ...)\" notes are ignored. "
               "\"(Artist cover)\" is used to find the original if the cover isn't on Spotify.")
    if pasted.strip() and not tracks:  # a loaded link wins if both are filled in
        fmt = LINE_FORMATS[fmt_label]
        tracks = parse_pasted_setlist(pasted, paste_artist.strip(), fmt)
        if fmt == "song" and not paste_artist.strip():
            st.info("Type the artist above so Setlistr knows who to search for.")
            tracks = []
        elif not tracks:
            st.warning("Couldn't find any songs in that text.")
        digest = hashlib.md5(f"{pasted}|{paste_artist}|{fmt}".encode()).hexdigest()[:10]
        source_key = f"text_{digest}"
        artists = {t["artist"] for t in tracks}
        default_name = f"{next(iter(artists))} Setlist" if len(artists) == 1 else "Pasted Setlist"

if not tracks:
    st.stop()

st.divider()
st.subheader(f"🎶 {len(tracks)} songs")

has_tape = any(t["tape"] for t in tracks)
skip_tape = st.checkbox("Skip tape playbacks (intros and walk-on music)", value=True,
                        disabled=not has_tape, key="paste_skip_tape")

# Keyed by the source, so the table resets when you load a different setlist instead of
# keeping edits from the last one.
edited = st.data_editor(
    pd.DataFrame([{"Include": not (skip_tape and t["tape"]), "Song": t["song"], "Artist": t["artist"],
                   "Cover of": t["original"], "Tape": t["tape"]} for t in tracks]),
    key=f"paste_table_{source_key}_{skip_tape}",
    hide_index=True, use_container_width=True, num_rows="dynamic",
    column_config={"Include": st.column_config.CheckboxColumn(width="small"),
                   "Tape": st.column_config.CheckboxColumn(width="small", disabled=True)},
)
chosen = [{"artist": str(r["Artist"] or "").strip(), "song": str(r["Song"] or "").strip(),
           "original": str(r["Cover of"] or "").strip()}
          for _, r in edited.iterrows() if r["Include"] is not False]
chosen = [t for t in chosen if t["song"] and t["artist"]]

pl_name = st.text_input("Playlist name", value=default_name, key=f"paste_name_{source_key}")

if not is_spotify_connected():
    st.info("Connect Spotify in the sidebar to save this as a playlist.")
    st.link_button("🎵 Connect Spotify", get_authorize_url())
elif st.button(f"✨ Create playlist ({len(chosen)} song{'' if len(chosen) == 1 else 's'})", use_container_width=True,
               disabled=not chosen or not pl_name.strip(), key="paste_go"):
    with st.spinner("Searching Spotify and building your playlist..."):
        try:
            token = get_active_token()
            if not token:
                st.error("Couldn't get a Spotify login. Reconnect in the sidebar.")
            else:
                playlist, report = create_playlist(spotipy.Spotify(auth=token), chosen, pl_name.strip(),
                                                   description="Made with Setlistr's Paste a Setlist.")
                st.session_state["paste_report"] = (source_key, report)
                if playlist:
                    st.balloons()
                    ok = int((report["Status"] == "✅ Matched").sum())
                    st.success(f"🎉 Created '{pl_name.strip()}' with {ok} of {len(report)} songs!")
                    st.markdown(f"### 👉 [Open it in Spotify]({playlist['external_urls']['spotify']})")
                else:
                    st.error("Couldn't match any of these songs on Spotify. See the report below.")
        except Exception as e:
            st.error(f"Failed to create playlist: {e}")

rep_key, rep = st.session_state.get("paste_report", ("", None))
if rep_key == source_key and rep is not None and not rep.empty:  # only this setlist's report
    ok = int((rep["Status"] == "✅ Matched").sum())
    with st.expander(f"📋 Track matching report ({ok}/{len(rep)} matched)"):
        st.dataframe(rep, use_container_width=True, hide_index=True)

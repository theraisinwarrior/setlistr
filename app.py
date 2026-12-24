"""Setlistr entry point: page config, shared sidebar login, and navigation."""
import streamlit as st

from services.auth import is_owner, render_spotify_sidebar

st.set_page_config(page_title="Setlistr", page_icon="🎵", layout="wide")

render_spotify_sidebar()
is_owner()  # remember the owner's ?me= link before page navigation drops it

pg = st.navigation([
    st.Page("pages/1_Builder.py", title="Setlistr Builder", icon="🎵", default=True),
    st.Page("pages/2_Passport.py", title="Concert Passport", icon="🎫"),
    st.Page("pages/3_Compare.py", title="Compare with a Friend", icon="🤝"),
    st.Page("pages/4_Wrapped.py", title="Concert Wrapped", icon="🎁"),
    st.Page("pages/5_Shows.py", title="My Shows", icon="🎟️"),
    st.Page("pages/6_Predict.py", title="Predict the Setlist", icon="🔮"),
    st.Page("pages/7_Paste.py", title="Paste a Setlist", icon="📋"),
    st.Page("pages/8_Alerts.py", title="Concert Alerts", icon="🔔"),
])
pg.run()

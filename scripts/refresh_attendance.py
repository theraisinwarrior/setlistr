"""Refresh attended_shows.csv from setlist.fm so the saved copy keeps up with new shows.

The app syncs live on Streamlit Cloud, but the CSV in the repo is the fallback and the copy
other tools read. The "Refresh attendance" GitHub Action runs this every night:

    SETLIST_API_KEY=... python3 scripts/refresh_attendance.py            # writes the CSV
    SETLIST_API_KEY=... python3 scripts/refresh_attendance.py --dry-run  # only reports

Venue coordinates are kept: venue_coordinates.csv first, then whatever the current CSV has,
the same priority the Passport page uses.
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from data.attendance import RAW_COLUMNS, apply_venue_overrides, setlists_to_dataframe  # noqa: E402
from services.setlistfm import SetlistFmError, fetch_attended_setlists  # noqa: E402

ATTENDANCE_CSV = ROOT / "attended_shows.csv"
VENUE_COORDS_CSV = ROOT / "venue_coordinates.csv"
# Refuse to write if the fresh pull has far fewer shows than the saved file: that means a
# partial or failed pull, not that you un-attended a pile of concerts.
MAX_DROP = 5


def _read(path: Path) -> pd.DataFrame:
    try:
        return pd.read_csv(path)
    except FileNotFoundError:
        return pd.DataFrame()


def build_attendance(setlists: list, old: pd.DataFrame, venue_coords: pd.DataFrame) -> pd.DataFrame:
    """Fresh attendance table with hand-fixed venue coordinates applied, oldest show last."""
    df = setlists_to_dataframe(setlists)
    frames = [f[[c for c in ("venue", "city", "lat", "long") if c in f.columns]]
              for f in (venue_coords, old) if {"venue", "lat", "long"}.issubset(f.columns)]
    overrides = pd.concat(frames, ignore_index=True) if frames else None
    df, _ = apply_venue_overrides(df, overrides)
    df = df.sort_values(["eventDate", "artist"], ascending=[False, True], kind="stable")
    return df[RAW_COLUMNS].reset_index(drop=True)


def check_not_shrunk(new: pd.DataFrame, old: pd.DataFrame) -> None:
    if len(old) - len(new) > MAX_DROP:
        raise SetlistFmError(f"setlist.fm returned {len(new)} setlists but the saved file has "
                             f"{len(old)}. Not overwriting it; run again later.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="report changes without writing")
    args = parser.parse_args()

    api_key = os.environ.get("SETLIST_API_KEY", "").strip()
    username = os.environ.get("SETLISTFM_USERNAME", "").strip() or "raisinwarrior"
    if not api_key:
        print("SETLIST_API_KEY isn't set.", file=sys.stderr)
        return 1

    old = _read(ATTENDANCE_CSV)
    try:
        new = build_attendance(fetch_attended_setlists(username, api_key), old, _read(VENUE_COORDS_CSV))
        check_not_shrunk(new, old)
    except SetlistFmError as e:
        print(e, file=sys.stderr)
        return 1

    old_urls = set(old["url"]) if "url" in old.columns else set()
    added = new[~new["url"].isin(old_urls)]
    print(f"{len(new)} setlists from setlist.fm ({len(added)} new since the saved file).")
    for _, r in added.iterrows():
        print(f"  + {r['eventDate']}  {r['artist']} @ {r['venue']} ({r['song_count']} songs)")

    if not args.dry_run:
        new.to_csv(ATTENDANCE_CSV, index=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())

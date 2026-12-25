"""Add this run's alerts_found.csv rows to the latest one on main, by key.

Usage: python scripts/merge_found.py <latest alerts_found.csv, rewritten in place> <this run's copy>
Rows the latest file already has (same key) are left as they are there, so a show hidden on the
tab meanwhile stays hidden. Old rows this run pruned stay for now; the next run prunes them again.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics.alerts import merge_found, parse_found, found_to_csv  # noqa: E402


def main(latest_path: str, ours_path: str) -> None:
    latest = parse_found(Path(latest_path).read_text(encoding="utf-8"))
    ours = parse_found(Path(ours_path).read_text(encoding="utf-8"))
    Path(latest_path).write_text(found_to_csv(merge_found(latest, ours)), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:3])

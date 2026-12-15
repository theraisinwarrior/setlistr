"""Tune Predict the Setlist's weights on a saved per-song CSV (no network calls).

    python scripts/tune_predict.py tests/fixtures/lcd_soundsystem_song_dates.csv

The CSV needs song_name and dates_played ("YYYY-MM-DD, YYYY-MM-DD, ..."). The newest 30% of
backtestable shows are held out of tuning and used to compare the tuned weights with the
original formula and the last-12 baseline.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.predict import shows_from_song_dates, tune  # noqa: E402


def main(path: str) -> None:
    with open(path, encoding="utf-8") as f:
        shows = shows_from_song_dates(csv.DictReader(f))
    print(f"{len(shows)} shows, {shows[-1]['date']} to {shows[0]['date']}")
    r = tune(shows)
    print(f"Tuned on {len(r['train'])} shows ({r['train'][-1]} to {r['train'][0]}), "
          f"tested on {len(r['test'])} ({r['test'][-1]} to {r['test'][0]})")
    print(f"Best on tuning shows: {r['best']}")
    for name in ("tuned", "original", "baseline"):
        print(f"  {name:9s} tuning {r['train_rates'][name]:.1%}   held out {r['test_rates'][name]:.1%}")
    print(f"Use: {r['chosen']}")


if __name__ == "__main__":
    main(sys.argv[1])

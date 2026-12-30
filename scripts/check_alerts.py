"""Check every tracked artist for tour news, presale signups and shows near NYC; email what's new.

Run by .github/workflows/concert-alerts.yml. Reads alerts_artists.csv and alerts_found.csv in the
repo checkout, then (unless --dry-run) emails one digest and rewrites alerts_found.csv, which the
workflow commits.

    python scripts/check_alerts.py --dry-run     # print what it would send; changes nothing
    python scripts/check_alerts.py --test-email  # email a sample of recent finds; changes nothing

Environment (GitHub secrets): ALERT_EMAIL + GMAIL_APP_PASSWORD (the Gmail account that sends,
ideally a separate account made just for this), ALERT_TO (optional; where to send, defaults to
ALERT_EMAIL), SEATGEEK_CLIENT_ID (optional; without it only the news is checked),
ALERTS_APP_URL (optional link to the Alerts tab in the email), EMAIL_NEWS ("false" leaves news
headlines out of the email; they're still saved for the tab and news_headlines.csv).

Also rewrites news_headlines.csv: all recent headlines naming a tracked artist, before the
filter, for the daily Claude check to judge.
"""
import argparse
import os
import smtplib
import sys
import time
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from analytics.alerts import (build_email, found_to_csv, recent_finds, mark_checked, new_finds, news_finds,  # noqa: E402
                              news_query, now_utc, parse_artists, parse_found, parse_news_feed,
                              prune, show_finds, headline_rows, headlines_to_csv, SHOW, fill_billing, news_mode, split_aliases, NEWS_OFF, NEWS_PRESALE)
from services.alert_sources import AlertSourceError, fetch_nearby_events, fetch_news_feed  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ARTISTS_CSV = ROOT / "alerts_artists.csv"
FOUND_CSV = ROOT / "alerts_found.csv"
HEADLINES_CSV = ROOT / "news_headlines.csv"
DEFAULT_APP_URL = "https://setlistr.streamlit.app/Alerts"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def send_email(subject: str, text: str, html: str) -> None:
    sender, password = os.environ.get("ALERT_EMAIL", ""), os.environ.get("GMAIL_APP_PASSWORD", "")
    if not sender or not password:
        raise SystemExit("ALERT_EMAIL or GMAIL_APP_PASSWORD secret is missing; nothing was recorded.")
    msg = EmailMessage()
    to = os.environ.get("ALERT_TO", "").strip() or sender
    msg["Subject"], msg["From"], msg["To"] = subject, f"Setlistr <{sender}>", to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(sender, password.replace(" ", ""))
        smtp.send_message(msg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print finds; send and save nothing")
    ap.add_argument("--test-email", action="store_true",
                    help="email up to 5 recent finds to check the email setup; checks and saves nothing")
    args = ap.parse_args()

    now = now_utc()
    artists = parse_artists(read(ARTISTS_CSV))
    found = parse_found(read(FOUND_CSV))

    if args.test_email:
        sample = recent_finds(found, now, days=90).head(5).to_dict("records")
        if not sample:
            sample = [{"artist": "Setlistr", "kind": "tour", "title": "Test alert: nothing found yet",
                       "link": DEFAULT_APP_URL, "source": "Setlistr", "event_date": "", "venue": "", "key": "test"}]
        subject, text, html = build_email(sample, os.environ.get("ALERTS_APP_URL") or DEFAULT_APP_URL)
        send_email("[TEST] " + subject, "This is a test of your Setlistr alert email.\n\n" + text, html)
        print(f"Test email sent: [TEST] {subject}")
        return 0
    sg_id = os.environ.get("SEATGEEK_CLIENT_ID", "")
    if not sg_id:
        print("SEATGEEK_CLIENT_ID not set: checking news only.")

    candidates, problems, checked, headlines = [], [], [], []
    rows = list(artists.itertuples())
    print(f"Checking {len(rows)} artists.")
    for row in rows:
        artist, mode, aliases = row.artist, news_mode(row.news), split_aliases(row.aliases)
        presale_only = mode == NEWS_PRESALE
        ok = True
        if mode != NEWS_OFF:
            try:
                items = parse_news_feed(fetch_news_feed(news_query(artist, row.news_query, presale_only, aliases)))
                hits = news_finds(artist, items, now, presale_only, row.news_query, aliases)
                headlines += headline_rows(artist, items, now, presale_only, row.news_query, aliases)
                candidates += hits
                print(f"{artist}: {len(items)} headlines, {len(hits)} count")
                for h in hits:
                    print(f"    [{h['kind']}] {h['title']} ({h['source']})")
            except AlertSourceError as e:
                ok = False
                problems.append(f"{artist} news: {e}")
        else:
            print(f"{artist}: news off, SeatGeek only")
        if sg_id:
            try:
                events = {}
                for name in [artist, *aliases]:  # an act can be billed under another name
                    for ev in fetch_nearby_events(name, sg_id):
                        events[ev.get("id")] = ev
                shows = show_finds(artist, list(events.values()), aliases)
                candidates += shows
                for s in shows:
                    print(f"    [show] {s['event_date']} {s['venue']}")
            except AlertSourceError as e:
                ok = False
                problems.append(f"{artist} SeatGeek: {e}")
        if ok:
            checked.append(artist)
        time.sleep(1)  # be gentle with both services

    found = fill_billing(found, candidates)
    add, email = new_finds(found, candidates, now)
    # Only artists whose check fully worked get their first-check marker, so a failed first
    # check can't make every old item look new later.
    add += mark_checked(checked, found, now)
    print(f"\n{len(add)} new rows, {len(email)} to email. Problems: {len(problems)}")
    for p in problems:
        print("  !", p)

    if os.environ.get("EMAIL_NEWS", "true").strip().lower() == "false":
        email = [r for r in email if r["kind"] == SHOW]  # news goes to the daily Claude check instead
    if email:
        subject, text, html = build_email(email, os.environ.get("ALERTS_APP_URL") or DEFAULT_APP_URL)
        print(f"\nEmail subject: {subject}\n{text}")
        if not args.dry_run:
            send_email(subject, text, html)
            print("Email sent.")

    print(f"{len(headlines)} headlines for news_headlines.csv.")
    if args.dry_run:
        print("\nDry run: alerts_found.csv not changed.")
        return 0
    new_found = prune(pd.concat([found, pd.DataFrame(add)], ignore_index=True), now, list(artists["artist"]))
    text = found_to_csv(new_found)
    if text != read(FOUND_CSV):
        FOUND_CSV.write_text(text, encoding="utf-8")
        print("alerts_found.csv updated.")
    if headlines or not read(HEADLINES_CSV):
        HEADLINES_CSV.write_text(headlines_to_csv(headlines), encoding="utf-8")
    if rows and len(problems) >= len(rows):
        print("Every source failed this run.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

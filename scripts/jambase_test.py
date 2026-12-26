"""One-off test: does JamBase list NYC-area shows that SeatGeek (alerts_found.csv) misses?

Run by .github/workflows/jambase-test.yml (manual only). Needs the JAMBASE_API_KEY secret.
Prints results only; changes nothing and sends nothing. Hard cap of MAX_CALLS API calls.
"""
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analytics.alerts import act_key, parse_artists, parse_found, split_aliases  # noqa: E402

API = "https://api.data.jambase.com/v3"
MAX_CALLS = 40
MISSED = ["Raveena", "The Teskey Brothers", "Melt", "JOSEPH"]  # on Songkick, not found on SeatGeek
METROS = {"New York": "jambase:1"}
calls = 0


def get(path: str, params: dict) -> dict:
    global calls
    if calls >= MAX_CALLS:
        raise SystemExit(f"Stopped at the {MAX_CALLS}-call cap.")
    calls += 1
    key = os.environ["JAMBASE_API_KEY"]
    resp = requests.get(f"{API}/{path}", params=params, timeout=20,
                        headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                                 "User-Agent": "setlistr-test/1.0"})
    if not resp.ok:
        print(f"  {path} {params} -> HTTP {resp.status_code}: {resp.text[:300]}")
        return {}
    data = resp.json()
    if calls == 1:
        print(f"  [response keys] {sorted(data.keys())}")
    return data


def line(ev: dict) -> str:
    loc = ev.get("location") or {}
    addr = loc.get("address") or {}
    region = addr.get("addressRegion")
    region = region.get("alternateName") or region.get("name") if isinstance(region, dict) else region
    acts = [p.get("name") for p in ev.get("performer") or []]
    return (f"{str(ev.get('startDate', ''))[:10]}  {ev.get('name', '')}  @ {loc.get('name', '')} "
            f"({addr.get('addressLocality', '')}, {region or ''})  acts: {', '.join(a for a in acts if a)}")


def sale_fields(ev: dict) -> dict:
    """Anything that looks like on-sale or presale timing."""
    out = {}
    for o in ev.get("offers") or []:
        for k, v in o.items():
            if any(w in k.lower() for w in ("valid", "avail", "sale", "presale", "start")):
                out[f"offers.{k}"] = v
    for k, v in ev.items():
        if any(w in k.lower() for w in ("sale", "presale", "onsale")):
            out[k] = v
    return out


def main() -> None:
    today = date.today()
    six = today + timedelta(days=183)
    print(f"Window: {today} to {today + timedelta(days=365)} (the free plan sees up to {six})\n")
    first = True

    print("== Shows SeatGeek missed (artist search, NY metro) ==")
    for artist in MISSED:
        data = get("events", {"artistName": artist, "geoMetroId": METROS["New York"],
                              "eventDateFrom": today.isoformat(), "perPage": 50})
        evs = data.get("events") or []
        if first and evs:
            print("  [field names on one event] " + ", ".join(sorted(evs[0].keys())))
            print("  [its offers] " + json.dumps(evs[0].get("offers"), default=str)[:600])
            first = False
        print(f"- {artist}: {len(evs)} found")
        for ev in evs[:8]:
            far = "  (beyond 6 months)" if str(ev.get("startDate", ""))[:10] > six.isoformat() else ""
            print(f"    {line(ev)}{far}")
            if sf := sale_fields(ev):
                print(f"      sale info: {sf}")

    print("\n== NY metro, all tracked artists: shows not in alerts_found.csv ==")
    artists = parse_artists(Path("alerts_artists.csv").read_text())
    want = {}
    for r in artists.itertuples():
        for n in [r.artist, *split_aliases(r.aliases)]:
            want[act_key(n)] = r.artist
    found = parse_found(Path("alerts_found.csv").read_text())
    have = {(act_key(a), d) for a, d in zip(found["artist"], found["event_date"])}
    have |= {(act_key(t), d) for t, d in zip(found["title"], found["event_date"])}
    seen, extra, matched, total = set(), [], 0, 0
    for page in range(1, 31):
        data = get("events", {"geoMetroId": METROS["New York"], "eventDateFrom": today.isoformat(),
                              "eventDateTo": (today + timedelta(days=365)).isoformat(),
                              "eventType": "concerts", "perPage": 100, "page": page})
        evs = data.get("events") or []
        total += len(evs)
        for ev in evs:
            day = str(ev.get("startDate", ""))[:10]
            for p in ev.get("performer") or []:
                k = act_key(p.get("name", ""))
                if k in want and (k, day, ev.get("identifier")) not in seen:
                    seen.add((k, day, ev.get("identifier")))
                    matched += 1
                    if (k, day) not in have and (act_key(want[k]), day) not in have:
                        extra.append(f"{want[k]}: {line(ev)}")
        pages = (data.get("pagination") or {}).get("totalPages")
        if not evs or (pages and page >= pages):
            break
    print(f"Scanned {total} NY-metro events; {matched} involve tracked artists; "
          f"{len(extra)} are NOT already found by SeatGeek:")
    for e in sorted(extra):
        print(f"  {e}")
    print(f"\nAPI calls used: {calls}")


if __name__ == "__main__":
    main()

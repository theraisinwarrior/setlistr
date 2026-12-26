"""Predict the Setlist: each song's chance of being played at an upcoming show. Pure Python/numpy.

Works on compact detail pages from services.setlistfm.compact_setlist_detail_page():
{"total": int, "per_page": int, "shows": [{"date": "dd-mm-yyyy", "venue": str, "url": str,
 "sets": [{"encore": bool, "songs": [{"name": str, "cover": str}]}]}]}, newest first.
Tape/PA playback is already dropped there; it is dropped again here in case a raw entry slips in.

Scoring (a "score", not a probability, until calibrate() has enough backtested shows):
    base  = w_recent * recency_weighted_rate + w_last12 * last_12_rate + w_overall * overall_rate
    recency weight of a show = 0.5 ** (shows_ago / half_life), the latest show is shows_ago 0
    streak: a song played in each of the last `min_streak`+ shows scores at least
            (streak + 1) / (streak + 2), so a newly added staple isn't dragged down by the
            shows from before it joined the set.
"""
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from itertools import product
from statistics import median

import numpy as np

from analytics.deep_cuts import song_key

LOOKBACK = 100        # past shows used for a prediction
RECENT_N = 12         # the "last 12" window (rate, trend, expected song count, opener/closer)
MIN_SONGS = 3         # setlists with fewer songs are snippets or partial logs
PARTIAL_SHARE = 0.5   # ... and so are setlists under half the median length around them
MIN_HISTORY = 15      # a backtested show needs at least this many earlier shows
TOUR_LEAN = 0.25      # "lean on this tour": shows from other tours count a quarter as much
MIN_CALIBRATION_SHOWS = 20  # backtested shows needed before scores are shown as % odds
TREND_GAP = 0.15      # last-12 rate this far above/below the overall rate = trending up/down


@dataclass(frozen=True)
class Weights:
    recent: float = 0.6
    last12: float = 0.3
    overall: float = 0.1
    half_life: float = 8.0
    min_streak: int = 0   # 0 = no streak adjustment (the original formula)
    window: int = RECENT_N  # the "last N shows" the last12 weight looks at


WINDOW_OPTIONS = (12, 6, 3)  # what Auto picks from; ties keep the earlier (the tuned 12)


ORIGINAL = Weights()
BASELINE = Weights(recent=0.0, last12=1.0, overall=0.0)  # rank by last-12 play rate only
# Tuned with tune() on 99 LCD Soundsystem shows (scripts/tune_predict.py). Held-out shows:
# 81.4% of top-N picks played vs 80.7% for BASELINE and 80.4% for ORIGINAL. The tuning dropped
# the recency-weighted term, so half_life is unused here.
DEFAULT = Weights(recent=0.0, last12=0.7, overall=0.3, half_life=4.0, min_streak=4)


# ---------------------------------------------------------------- cleaning

_PART = re.compile(
    r"^(?P<base>.+?)[\s,:\-–(]*\b(?:part|pt\.?)\s*"
    r"(?:one|two|three|four|five|\d+|i{1,3}|iv|v)\b"
    r"(?:\s*(?:/|&|and|-|–)\s*(?:part\s*|pt\.?\s*)?(?:one|two|three|four|five|\d+|i{1,3}|iv|v)\b)*"
    r"\)?\s*$", re.IGNORECASE)


def base_title(name: str) -> str:
    """'45:33 Part One/Two' -> '45:33', 'Song (Live)' -> 'Song'. Other names are just trimmed."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    m = _PART.match(name)
    if m and song_key(m.group("base")):
        name = m.group("base").strip()
    return name


def song_id(name: str) -> str:
    """Matching key: multi-part pieces fold into one song, and case, punctuation and
    bracketed tags like '(Live)' or '(Taylor's Version)' are ignored."""
    return song_key(base_title(name))


def _date(s):
    try:
        return datetime.strptime(str(s), "%d-%m-%Y").date()
    except (TypeError, ValueError):
        return None


def show_songs(show: dict) -> list:
    """[(song_id, display name, is_encore)] in played order, tape dropped, once per show."""
    out, seen = [], set()
    for st in show.get("sets") or []:
        for s in st.get("songs") or []:
            if s.get("tape"):
                continue
            name = base_title(s.get("name", ""))
            sid = song_key(name)
            if sid and sid not in seen:
                seen.add(sid)
                out.append((sid, name, bool(st.get("encore"))))
    return out


def clean_shows(pages_or_shows, before=None, min_songs: int = MIN_SONGS) -> list:
    """Usable past shows, newest first: before the target date, not empty, not partial.

    Each item: {"date", "venue", "url", "songs": [(id, name, encore)]}. A setlist is partial
    when it has under PARTIAL_SHARE of the median length of the shows around it (it was
    logged halfway, or it's a festival snippet).
    """
    shows = []
    for item in pages_or_shows:
        shows.extend(item.get("shows", []) if "shows" in item else [item])
    out = []
    for sh in shows:
        d = _date(sh.get("date"))
        if d is None or (before and d >= before):
            continue
        songs = show_songs(sh)
        if len(songs) >= min_songs:
            out.append({"date": d, "venue": sh.get("venue", ""), "url": sh.get("url", ""),
                        "tour": (sh.get("tour") or "").strip(), "songs": songs})
    return drop_partial(out)


def drop_partial(shows: list) -> list:
    """Newest first, without setlists under PARTIAL_SHARE of the median length around them."""
    shows = sorted(shows, key=lambda s: s["date"], reverse=True)
    lens = [len(s["songs"]) for s in shows]
    return [s for i, s in enumerate(shows)
            if len(s["songs"]) >= PARTIAL_SHARE * median(lens[max(0, i - 10): i + 11])]


def shows_from_song_dates(rows) -> list:
    """Cleaned shows from a per-song table (song_name, dates_played "YYYY-MM-DD, ..."), like the
    LCD Soundsystem analysis CSV. It has no song order, so songs are alphabetical and no
    encores are marked: good for tuning scores, not for opener/encore flags."""
    by_day = {}
    for r in rows:
        name = base_title(r["song_name"])
        for d in str(r.get("dates_played") or "").split(","):
            d = d.strip()
            if d and song_key(name):
                by_day.setdefault(date.fromisoformat(d), {})[song_key(name)] = name
    shows = [{"date": d, "venue": "", "url": "",
              "songs": [(sid, name, False) for sid, name in sorted(songs.items())]}
             for d, songs in by_day.items()]
    return drop_partial([s for s in shows if len(s["songs"]) >= MIN_SONGS])


# ---------------------------------------------------------------- scoring

def _matrix(shows: list):
    """(song ids, display names, plays[show, song] as 0/1), shows newest first."""
    names = Counter()
    for sh in shows:
        for sid, name, _ in sh["songs"]:
            names[(sid, name)] += 1
    ids = sorted({sid for sid, _ in names})
    col = {sid: j for j, sid in enumerate(ids)}
    display = {}
    for (sid, name), _ in names.most_common():
        display.setdefault(sid, name)  # the most common spelling
    plays = np.zeros((len(shows), len(ids)))
    for i, sh in enumerate(shows):
        for sid, _, _ in sh["songs"]:
            plays[i, col[sid]] = 1
    return ids, [display[s] for s in ids], plays


def tour_weights(tours: list, tour_weight: float = 1.0) -> np.ndarray:
    """Per-show weights: 1 for shows on the latest show's tour, tour_weight for the rest.
    All 1s when the latest show has no tour name on setlist.fm."""
    current = tours[0] if tours else ""
    if not current or tour_weight >= 1:
        return np.ones(len(tours))
    return np.array([1.0 if t == current else tour_weight for t in tours])


def current_tour(shows: list) -> str:
    return shows[0].get("tour", "") if shows else ""


def _scores(hist: np.ndarray, w: Weights, sw=None) -> np.ndarray:
    """Scores for every song column, from history rows (newest first).

    sw: optional per-show weights (see tour_weights). Rows weighted 0 are dropped, so
    "this tour only" also limits the last-12 window and streaks to the tour.
    """
    if sw is not None:
        hist, sw = hist[sw > 0], sw[sw > 0]
    n = hist.shape[0]
    if n == 0:
        return np.zeros(hist.shape[1])
    sw = np.ones(n) if sw is None else sw
    decay = 0.5 ** (np.arange(n) / w.half_life) * sw
    recent = decay @ hist / decay.sum()
    k = w.window
    last12 = sw[:k] @ hist[:k] / sw[:k].sum()
    overall = sw @ hist / sw.sum()
    total = w.recent + w.last12 + w.overall
    score = (w.recent * recent + w.last12 * last12 + w.overall * overall) / total
    if w.min_streak:
        streak = _streaks(hist)
        boost = (streak + 1) / (streak + 2)
        score = np.where(streak >= w.min_streak, np.maximum(score, boost), score)
    return score


def _streaks(hist: np.ndarray) -> np.ndarray:
    """How many of the latest shows in a row each song was played in."""
    missed = hist == 0
    any_miss = missed.any(axis=0)
    return np.where(any_miss, missed.argmax(axis=0), hist.shape[0])


def _trend(last12: float, overall: float) -> str:
    if last12 - overall >= TREND_GAP:
        return "⬆️ Up"
    if overall - last12 >= TREND_GAP:
        return "⬇️ Down"
    return "➡️ Steady"


def expected_song_count(shows: list) -> int:
    """Median song count of the most recent RECENT_N shows."""
    recent = [len(s["songs"]) for s in shows[:RECENT_N]]
    return int(round(median(recent))) if recent else 0


def _roles(shows: list) -> dict:
    """{song_id: label} for the likely opener, closer and encore songs over the last RECENT_N shows."""
    recent = shows[:RECENT_N]
    n = len(recent)
    if not n:
        return {}
    openers = Counter(s["songs"][0][0] for s in recent)
    closers = Counter(s["songs"][-1][0] for s in recent)
    plays, encores = Counter(), Counter()
    for s in recent:
        for sid, _, enc in s["songs"]:
            plays[sid] += 1
            encores[sid] += enc
    roles = {}
    for sid, c in encores.items():  # usually in the encore, and played at a quarter of shows or more
        if c >= 0.5 * plays[sid] and plays[sid] >= 0.25 * n:
            roles[sid] = [f"Encore ({c}/{n})"]
    for label, counter in (("Opener", openers), ("Closer", closers)):
        sid, c = counter.most_common(1)[0]
        if c >= 0.25 * n:
            roles.setdefault(sid, []).insert(0, f"Likely {label.lower()} ({c}/{n})")
    return {sid: ", ".join(v) for sid, v in roles.items()}


def predict(shows: list, weights: Weights = DEFAULT, lookback: int = LOOKBACK, calibration=None,
            tour_weight: float = 1.0) -> list:
    """Ranked rows for the next show, from cleaned past shows (newest first).

    tour_weight: how much shows from other tours count (1 = same as this tour, 0 = only
    this tour, where the table, roles and streaks then use just this tour's shows).
    Each row: song, id, score (0-1), odds (0-1 or None), last12, last12_n, plays, shows,
    trend, role, streak.
    """
    shows = shows[:lookback]
    if tour_weight <= 0 and current_tour(shows):
        shows = [s for s in shows if s.get("tour", "") == current_tour(shows)]
    if not shows:
        return []
    ids, names, plays = _matrix(shows)
    score = _scores(plays, weights, tour_weights([s.get("tour", "") for s in shows], tour_weight))
    l12 = plays[:weights.window]
    streaks = _streaks(plays)
    roles = _roles(shows)
    rows = []
    for j, sid in enumerate(ids):
        rows.append({
            "song": names[j], "id": sid, "score": float(score[j]),
            "odds": apply_calibration(calibration, float(score[j])) if calibration else None,
            "last12": int(l12[:, j].sum()), "last12_n": int(l12.shape[0]),
            "plays": int(plays[:, j].sum()), "shows": len(shows),
            "trend": _trend(l12[:, j].mean(), plays[:, j].mean()),
            "role": roles.get(sid, ""), "streak": int(streaks[j]),
        })
    rows.sort(key=lambda r: (-r["score"], -r["last12"], -r["plays"], r["song"]))
    return rows


# ---------------------------------------------------------------- backtest

def _ranked(score, hist, window: int = RECENT_N) -> np.ndarray:
    """Column order, best first: score, then last-N plays, then all plays (same as predict())."""
    return np.lexsort((-hist.sum(axis=0), -hist[:window].sum(axis=0), -score))


def _replay(shows: list, weights: Weights, lookback: int, targets, tour_weight: float = 1.0):
    """Yield (target index, ranked scores, ranked played 0/1, song count) for each target show,
    using only shows dated strictly before it (a second set the same day doesn't count).
    The "current tour" is the latest earlier show's tour, as it would be before the show."""
    ids, _, plays = _matrix(shows)
    tours = [s.get("tour", "") for s in shows]
    for t in targets:
        start = t + 1
        while start < len(shows) and shows[start]["date"] >= shows[t]["date"]:
            start += 1
        hist = plays[start: start + lookback]
        seen = hist.any(axis=0)  # only songs played before the target can be predicted
        hist = hist[:, seen]
        score = _scores(hist, weights, tour_weights(tours[start: start + lookback], tour_weight))
        order = _ranked(score, hist, weights.window)
        yield t, score[order], plays[t][seen][order], int(plays[t].sum())


def backtest_targets(shows: list, lookback: int = LOOKBACK, max_targets=None,
                     min_history: int = MIN_HISTORY) -> list:
    """Indexes of shows (newest first) that have at least min_history earlier shows."""
    targets = [t for t in range(len(shows))
               if sum(s["date"] < shows[t]["date"] for s in shows[t + 1:]) >= min_history]
    return targets[:max_targets] if max_targets else targets


def backtest(shows: list, weights: Weights = DEFAULT, lookback: int = LOOKBACK, targets=None,
             tour_weight: float = 1.0) -> dict:
    """Replay past shows with only earlier data: how many of the top N predictions were played,
    with N = that show's actual song count.

    Returns {"shows": [{date, venue, hits, n}], "hits", "n", "rate", "pairs": [(score, played)]}.
    """
    targets = backtest_targets(shows, lookback) if targets is None else targets
    rows, pairs = [], []
    for t, score, played, n in _replay(shows, weights, lookback, targets, tour_weight):
        hits = int(played[:n].sum())
        rows.append({"date": shows[t]["date"], "venue": shows[t]["venue"], "hits": hits, "n": n})
        pairs.extend(zip(score.tolist(), played.tolist()))
    hits, n = sum(r["hits"] for r in rows), sum(r["n"] for r in rows)
    return {"shows": rows, "hits": hits, "n": n, "rate": hits / n if n else 0.0, "pairs": pairs}


def choose_window(shows: list, weights: Weights = DEFAULT, lookback: int = LOOKBACK, targets=None,
                  tour_weight: float = 1.0, options=WINDOW_OPTIONS, test_share: float = 0.3) -> dict:
    """Auto window: pick the "last N shows" window on the older replayed shows, then report
    how each option did on the newest ones (which the pick never saw).

    Returns {"window", "weights", "pick_rates": {N: rate}, "test_rates": {N: rate},
    "pick_n", "test_n"}. Ties keep the earlier option.
    """
    targets = backtest_targets(shows, lookback) if targets is None else list(targets)
    cut = int(round(len(targets) * test_share))
    test, pick = targets[:cut], targets[cut:]
    pick_rates, test_rates = {}, {}
    for n in options:
        w = replace(weights, window=n)
        pick_rates[n] = backtest(shows, w, lookback, pick, tour_weight)["rate"] if pick else 0.0
        test_rates[n] = backtest(shows, w, lookback, test, tour_weight)["rate"] if test else 0.0
    best = options[0]
    for n in options[1:]:
        if pick_rates[n] > pick_rates[best] + 1e-9:
            best = n
    return {"window": best, "weights": replace(weights, window=best), "pick_rates": pick_rates,
            "test_rates": test_rates, "pick_n": len(pick), "test_n": len(test)}


def weight_grid():
    """Candidate settings for tune(): weight mixes in steps of 0.1, half-lives and streak rules."""
    mixes = [(a / 10, b / 10, round(1 - a / 10 - b / 10, 1))
             for a in range(11) for b in range(11 - a)]
    for (r, l, o), hl, ms in product(mixes, (4, 6, 8, 12, 16), (0, 3, 4, 6, 8)):
        yield Weights(r, l, o, float(hl), ms)


def tune(shows: list, lookback: int = LOOKBACK, test_share: float = 0.3, grid=None) -> dict:
    """Pick weights on older shows, then check them on the newest shows they never saw.

    The newest `test_share` of backtestable shows are held out. Ties keep the earlier
    (simpler) grid entry. "chosen" is the tuned weights only if they beat the last-12
    baseline on the held-out shows; otherwise it's the baseline.
    """
    targets = backtest_targets(shows, lookback)
    cut = int(round(len(targets) * test_share))
    test, train = targets[:cut], targets[cut:]
    best, best_rate = BASELINE, -1.0
    for w in (grid if grid is not None else weight_grid()):
        rate = backtest(shows, w, lookback, train)["rate"]
        if rate > best_rate + 1e-9:
            best, best_rate = w, rate
    test_rates = {name: backtest(shows, w, lookback, test)["rate"]
                  for name, w in (("tuned", best), ("original", ORIGINAL), ("baseline", BASELINE))}
    train_rates = {name: backtest(shows, w, lookback, train)["rate"]
                   for name, w in (("tuned", best), ("original", ORIGINAL), ("baseline", BASELINE))}
    chosen = best if test_rates["tuned"] > test_rates["baseline"] else BASELINE
    return {"best": best, "chosen": chosen, "train_rates": train_rates, "test_rates": test_rates,
            "train": [shows[t]["date"] for t in train], "test": [shows[t]["date"] for t in test]}


# ---------------------------------------------------------------- calibration

def calibrate(result: dict, min_shows: int = MIN_CALIBRATION_SHOWS):
    """Turn backtested (score, played) pairs into a score -> chance map, or None when
    fewer than min_shows shows were backtested.

    Pairs are grouped into score bins, then pooled so a higher score never gets a lower
    chance (pool-adjacent-violators). Returns [(score, chance)] points to interpolate.
    """
    if len(result.get("shows", [])) < min_shows or not result.get("pairs"):
        return None
    edges = np.linspace(0, 1, 11)
    s = np.array([p[0] for p in result["pairs"]])
    y = np.array([p[1] for p in result["pairs"]])
    blocks = []  # [sum played, count, sum score]
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (s >= lo) & ((s < hi) if hi < 1 else (s <= hi))
        if m.any():
            blocks.append([y[m].sum(), m.sum(), s[m].sum()])
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] / blocks[i][1] > blocks[i + 1][0] / blocks[i + 1][1]:
            blocks[i] = [a + b for a, b in zip(blocks[i], blocks.pop(i + 1))]
            i = max(i - 1, 0)
        else:
            i += 1
    return [(b[2] / b[1], b[0] / b[1]) for b in blocks]


def apply_calibration(points, score: float) -> float:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return float(np.interp(score, xs, ys))


# ---------------------------------------------------------------- comparing with a real set

def compare_actual(rows: list, actual_names: list) -> dict:
    """How the top N predictions did against a real setlist (N = its song count)."""
    actual = {song_id(n) for n in actual_names if song_id(n)}
    top = rows[:len(actual)]
    hit = [r["song"] for r in top if r["id"] in actual]
    missed = [r["song"] for r in top if r["id"] not in actual]
    predicted = {r["id"] for r in top}
    surprises = [n for n in actual_names if song_id(n) and song_id(n) not in predicted]
    return {"hits": len(hit), "n": len(actual), "hit": hit, "missed": missed, "surprises": surprises}


def find_show(pages_or_shows, day: date):
    """The raw setlist on a given date (for "how did the prediction do?"), or None."""
    for item in pages_or_shows:
        for sh in (item.get("shows", []) if "shows" in item else [item]):
            if _date(sh.get("date")) == day:
                return sh
    return None


def cover_artists(pages_or_shows) -> dict:
    """{song_id: original artist} for songs logged as covers (helps Spotify matching)."""
    out = {}
    for item in pages_or_shows:
        for sh in (item.get("shows", []) if "shows" in item else [item]):
            for st in sh.get("sets") or []:
                for s in st.get("songs") or []:
                    if s.get("cover"):
                        out.setdefault(song_id(s.get("name", "")), s["cover"])
    return out

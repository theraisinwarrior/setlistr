"""Turn a pasted song list or a setlist.fm link into playlist tracks. Pure logic, no Streamlit imports.

Tracks are dicts with keys artist, song, original (a cover's original artist, or "") and tape (bool),
the shape services.spotify_export.create_playlist expects.
"""
import re

LINE_FORMATS = {
    "Song only": "song",
    "Artist - Song": "artist_song",
    "Song - Artist": "song_artist",
}

# setlist.fm URLs end in "-<hex id>.html", e.g. .../wembley-stadium-london-england-3b5c6c3c.html
_SETLIST_URL = re.compile(r"setlist\.fm/setlist/\S*?-([0-9a-f]{6,10})\.html", re.I)
_BARE_ID = re.compile(r"^[0-9a-f]{6,10}$", re.I)

# "1. Song", "01) Song", "1 - Song", "- Song", "• Song". Not "7 Rings" or "4:44", where the number is the title.
_NUMBERING = re.compile(r"^\s*(?:\d{1,3}(?:[.)]\s*|\s*[-:–]\s+)|[-*•·–—]\s*)")
_DURATION = re.compile(r"\s+\(?\d{1,2}:\d{2}(?::\d{2})?\)?\s*$")
_COVER = re.compile(r"\(\s*(.+?)\s+(?:cover|song)\s*\)", re.I)
_TAPE = re.compile(r"\(\s*tape\s*\)|\[\s*tape\s*\]", re.I)
_WITH = re.compile(r"\(\s*(?:with|feat\.?|featuring|w/)\s+[^)]*\)", re.I)
_SEPARATOR = re.compile(r"\s+[-–—]\s+")

# Section headers and page chrome that show up when copying a setlist.fm page
_SKIP_LINE = re.compile(
    r"^(?:encore(?:\s*\d+)?|set\s*\d+|main set|setlist|play video|show (?:info|stats)|"
    r"edit(?: setlist)?|intermission|"
    r"add (?:a )?song|get tickets|songs? played|tour:.*|note:.*)\s*:?\s*$",
    re.I,
)


def parse_setlist_id(text: str) -> str:
    """The setlist.fm id in a pasted setlist link (or a bare id), else ""."""
    text = (text or "").strip()
    m = _SETLIST_URL.search(text)
    if m:
        return m.group(1).lower()
    return text.lower() if _BARE_ID.match(text) else ""


def _parse_line(line: str, artist: str, line_format: str):
    raw = line.strip()
    if not raw or _SKIP_LINE.match(raw):
        return None
    text = _NUMBERING.sub("", raw, count=1).strip()
    text = _DURATION.sub("", text).strip()

    tape = bool(_TAPE.search(text))
    text = _TAPE.sub("", text)

    original = ""
    m = _COVER.search(text)
    if m:
        original = m.group(1).strip()
        text = text[:m.start()] + text[m.end():]
    text = _WITH.sub("", text)

    line_artist = artist
    if line_format != "song":
        parts = _SEPARATOR.split(text, maxsplit=1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            first, second = parts[0].strip(), parts[1].strip()
            line_artist, text = (first, second) if line_format == "artist_song" else (second, first)

    song = re.sub(r"\s{2,}", " ", text).strip().strip('"“”')
    if not song or not line_artist.strip():
        return None
    return {"artist": line_artist.strip(), "song": song, "original": original, "tape": tape}


def parse_pasted_setlist(text: str, artist: str, line_format: str = "song") -> list:
    """One track per song line. Numbering, durations, setlist.fm section headers and
    "(with ...)" notes are dropped; "(X cover)" / "(X song)" becomes the original artist.

    With line_format "artist_song" or "song_artist", a line split by " - " sets its own artist;
    lines without a separator fall back to the artist given.
    """
    tracks = []
    for line in (text or "").splitlines():
        t = _parse_line(line, artist or "", line_format)
        if t:
            tracks.append(t)
    return tracks


def setlist_tracks(setlist: dict) -> list:
    """Tracks from one setlist.fm API setlist, in order, encores included. Blank (unknown) songs are skipped."""
    artist = (setlist.get("artist") or {}).get("name", "")
    tracks = []
    for s in (setlist.get("sets") or {}).get("set", []) or []:
        for song in s.get("song", []) or []:
            name = (song.get("name") or "").strip()
            if not name:
                continue
            tracks.append({
                "artist": artist,
                "song": name,
                "original": (song.get("cover") or {}).get("name", ""),
                "tape": bool(song.get("tape", False)),
            })
    return tracks


def setlist_title(setlist: dict) -> str:
    """e.g. "Phoebe Bridgers · Forest Hills Stadium · Jul 22, 2023" for the default playlist name."""
    artist = (setlist.get("artist") or {}).get("name", "")
    venue = (setlist.get("venue") or {}).get("name", "")
    date = setlist.get("eventDate", "")  # dd-mm-yyyy
    pretty = ""
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})$", date)
    if m:
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        if 1 <= mo <= 12:
            pretty = f"{months[mo - 1]} {d}, {y}"
    return " · ".join(p for p in (artist, venue, pretty) if p)

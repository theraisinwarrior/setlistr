from services.spotify_match import is_artist_match, is_reasonable_match


def test_artist_match_ignores_punctuation_and_case():
    assert is_artist_match("P!nk", [{"name": "Pnk"}])
    assert is_artist_match("taylor swift", [{"name": "Taylor Swift"}])


def test_artist_match_rejects_other_artist():
    assert not is_artist_match("Taylor Swift", [{"name": "Kanye West"}])


def test_reasonable_match_substring():
    assert is_reasonable_match("Love Story", "Love Story (Taylor's Version)")


def test_reasonable_match_word_overlap():
    assert is_reasonable_match("Dancing in the Dark", "Dancing In The Dark - Remastered")


def test_reasonable_match_rejects_unrelated():
    assert not is_reasonable_match("Anti-Hero", "Shake It Off")


def test_non_latin_names_only_match_themselves():
    assert not is_artist_match("シートベルツ", [{"name": "Taylor Swift"}])
    assert is_artist_match("シートベルツ", [{"name": "シートベルツ"}])
    assert not is_reasonable_match("夜に駆ける", "Shake It Off")
    assert is_reasonable_match("夜に駆ける", "夜に駆ける")


def test_accents_are_ignored():
    assert is_artist_match("Beyoncé", [{"name": "Beyonce"}])
    assert is_artist_match("Sigur Ros", [{"name": "Sigur Rós"}])


def test_empty_names_never_match():
    assert not is_artist_match("!!!", [{"name": "Taylor Swift"}])
    assert not is_artist_match("Taylor Swift", [{"name": ""}])
    assert not is_reasonable_match("", "Shake It Off")


# --- explicit-first matching ---
from services.spotify_match import is_explicit_twin, pick_preferred, search_spotify_track  # noqa: E402


def _t(name, explicit, uri=None):
    return {"name": name, "explicit": explicit, "uri": uri or f"spotify:track:{name}:{explicit}",
            "artists": [{"name": "Sir Woman"}]}


def test_clean_first_result_swaps_to_explicit_twin():
    clean, dirty = _t("Party", False), _t("Party", True)
    assert pick_preferred([clean, _t("Party - Live", True), dirty]) is dirty


def test_explicit_first_result_is_kept():
    dirty = _t("Party", True)
    assert pick_preferred([dirty, _t("Party", False)]) is dirty


def test_no_explicit_version_keeps_best_match():
    best = _t("Party", False)
    assert pick_preferred([best, _t("Party - Acoustic", False)]) is best


def test_explicit_twin_ignores_clean_and_edit_labels():
    assert is_explicit_twin(_t("Party - Clean", False), _t("Party", True))
    assert is_explicit_twin(_t("Party - Radio Edit", False), _t("Party", True))
    assert is_explicit_twin(_t("Party (Clean Version)", False), _t("Party (feat. Someone)", True))
    assert is_explicit_twin(_t("Party - Remastered 2011", False), _t("Party", True))


def test_explicit_twin_rejects_other_recordings():
    assert not is_explicit_twin(_t("Party", False), _t("Party - Live", True))
    assert not is_explicit_twin(_t("Party", False), _t("Party (Remix)", True))
    assert not is_explicit_twin(_t("Party", False), _t("Party Time", True))
    assert not is_explicit_twin(_t("Party", False), _t("Party", False))


def test_missing_explicit_field_keeps_best_match():
    best = {"name": "Party", "uri": "a", "artists": [{"name": "Sir Woman"}]}
    assert pick_preferred([best, {"name": "Party", "uri": "b"}]) is best


class _FakeSpotify:
    def __init__(self, items):
        self.items, self.calls = items, 0

    def search(self, q, type, limit):
        self.calls += 1
        return {"tracks": {"items": self.items}}


def test_search_returns_explicit_version_without_extra_calls():
    sp = _FakeSpotify([_t("Party", False, "clean"), _t("Party", True, "dirty")])
    uri, details, method = search_spotify_track(sp, "Sir Woman", "Party", "Official Release")
    assert uri == "dirty"
    assert details.endswith("(Explicit)")
    assert sp.calls == 1

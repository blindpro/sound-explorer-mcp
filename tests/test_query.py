import pytest

from sound_explorer.query import Explorer, QueryError, parse_query


def ids_in(text):
    return [line.split()[0] for line in text.splitlines() if line.startswith("#")]


def names_in(text):
    return [line.split()[1] for line in text.splitlines() if line.startswith("#")]


# ---------- query parsing ----------

def test_parse_plain_words():
    assert parse_query("metal door").match == '"metal" AND "door"'


def test_parse_or_negative_prefix_phrase_field():
    pq = parse_query('click OR tick -hard foot* "door slam" tag:loop')
    assert pq.match == '("click" OR "tick") AND "foot"* AND "door slam" AND tags : ("loop")'
    assert pq.negative_match == '"hard"'


def test_parse_splits_joined_words_and_ignores_junk():
    assert parse_query("ClickSoft").match == '("click" AND "soft")'
    assert parse_query('"unclosed').match == '"unclosed"'
    assert parse_query("01 ### OR").match is None


# ---------- tree ----------

def test_tree_shows_counts_not_files(ex):
    out = ex.tree("lib:", depth=1)
    assert out.splitlines()[0] == "lib:  38 sounds"
    assert "  footsteps  31" in out
    assert ".wav" not in out


def test_tree_all_libraries_and_depth(ex):
    out = ex.tree("", depth=3)
    assert out.startswith("All libraries  38 sounds")
    assert "      wood  30" in out


def test_tree_unknown_folder_suggests(ex):
    with pytest.raises(QueryError, match="Did you mean: lib:footsteps/wood"):
        ex.tree("lib:wood")


# ---------- ls ----------

def test_ls_pages(ex):
    first = ex.ls("lib:footsteps/wood", page_size=10)
    assert "Page 1 of 3, 30 sounds, showing 1 to 10." in first
    assert first.rstrip().endswith("More: call again with page=2.")
    assert len(ids_in(first)) == 10
    third = ex.ls("lib:footsteps/wood", page=3, page_size=10)
    assert "More:" not in third
    assert names_in(third)[-1] == "step_wood_hollow_30.wav"
    assert not set(ids_in(first)) & set(ids_in(third))


def test_ls_past_end(ex):
    with pytest.raises(ValueError, match="past the end"):
        ex.ls("lib:footsteps/wood", page=9)


def test_ls_folders_first_then_files_across_pages(ex):
    out = ex.ls("lib:ui")
    assert out.splitlines()[1:] == ["[dir] click  3", "[dir] confirm  1"]
    out = ex.ls("lib:ui/click", page_size=2, page=2)
    assert len(ids_in(out)) == 1


def test_ls_filter_and_sort(ex):
    out = ex.ls("lib:ui/click", filter="soft")
    assert names_in(out) == ["click_soft_01.wav"]
    out = ex.ls("lib:ui/click", sort="duration")
    assert names_in(out)[0] == "tick_gentle_03.wav"


def test_ls_without_library_prefix_when_only_one(ex):
    assert "30 sounds" in ex.ls("footsteps/wood", page_size=50)


# ---------- search ----------

def test_search_ranks_name_and_tags(ex):
    out = ex.search("soft click")
    assert names_in(out)[0] == "lib:ui/click/click_soft_01.wav"


def test_search_matches_folder_words(ex):
    out = ex.search("metal")
    assert names_in(out) == ["lib:impacts/metal/hit_07.wav"]


def test_search_stemming(ex):
    assert "lib:ui/click/click_soft_01.wav" in names_in(ex.search("clicks"))


def test_search_filters(ex):
    out = ex.search(in_path="lib:ui", max_duration=0.11, channels="mono", sort="duration")
    assert names_in(out) == ["lib:ui/click/tick_gentle_03.wav", "lib:ui/click/click_hard_01.wav"]
    assert names_in(ex.search(loop=True)) == ["lib:ambience/forest/forest_birds_loop_01.wav"]
    assert names_in(ex.search("chime", channels="stereo")) == ["lib:ui/confirm/confirm_chime_01.wav"]
    assert len(ids_in(ex.search(tags=["soft"]))) == 1


def test_search_or_negative_prefix(ex):
    assert len(ids_in(ex.search("click OR tick"))) == 3
    assert "click_hard" not in ex.search("click -hard")
    assert len(ids_in(ex.search("hollow*", page_size=100))) == 30


def test_search_paging(ex):
    out = ex.search("wood", page_size=25)
    assert "Page 1 of 2, 30 matches, showing 1 to 25." in out
    assert "More: call again with page=2." in out


def test_search_empty_explains_word(ex):
    out = ex.search("foostep")
    assert "No sounds matched" in out
    assert "No sound in any library matches: foostep." in out


def test_search_empty_explains_filter(ex):
    out = ex.search("wood", channels="stereo")
    assert "the query matched 30, stereo left 0." in out


def test_search_needs_something(ex):
    with pytest.raises(QueryError):
        ex.search("")


# ---------- info, stats, output budget ----------

def test_info(ex, library):
    out = ex.info(["#1", "lib:ui/click/click_soft_01.wav", "#9999"])
    assert "0.120s, mono, 44100 Hz, 16 bit" in out
    assert "tags ui, menu, soft, select" in out
    assert "Test UI Pack, license CC0" in out
    assert str(library) in out
    assert "No sound with id #9999." in out


def test_info_by_bare_filename(ex):
    assert "hit_07.wav" in ex.info("hit_07.wav")


def test_stats(ex):
    out = ex.stats()
    assert out.startswith("38 sounds")
    assert "1 sound could not be read" in out


def test_output_cap(config, conn):
    config.max_output_chars = 1000
    out = Explorer(config, conn).ls("lib:footsteps/wood", page_size=30)
    assert len(out) <= 1000
    assert "Output size limit reached" in out

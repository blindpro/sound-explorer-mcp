from sound_explorer.scanner import scan, split_words


def test_split_words():
    assert split_words("UI_ClickSoft-01") == ["ui", "click", "soft"]
    assert split_words("step_wood_hollow_02") == ["step", "wood", "hollow"]
    assert split_words("HTTPServer") == ["http", "server"]


def row(conn, relpath):
    return conn.execute("SELECT * FROM sounds WHERE relpath = ?", (relpath,)).fetchone()


def test_scan_reads_headers_and_skips_other_files(conn):
    assert conn.execute("SELECT COUNT(*) FROM sounds").fetchone()[0] == 38
    r = row(conn, "ui/click/click_soft_01.wav")
    assert r["duration_ms"] == 120
    assert r["channels"] == 1
    assert r["sample_rate"] == 44100
    assert r["bit_depth"] == 16
    assert r["folder"] == "lib:ui/click"
    assert row(conn, "ui/confirm/confirm_chime_01.wav")["channels"] == 2


def test_unreadable_files_are_still_indexed(conn):
    r = row(conn, "misc/broken.wav")
    assert r["unreadable"] == 1
    assert r["duration_ms"] is None


def test_tag_files_inherit_and_apply_per_file(conn):
    soft = row(conn, "ui/click/click_soft_01.wav")
    assert soft["tags"] == "ui, menu, soft, select"
    assert soft["license"] == "CC0"
    assert soft["description"].startswith("Soft plastic")
    hard = row(conn, "ui/click/click_hard_01.wav")
    assert hard["tags"] == "ui, menu"
    assert row(conn, "footsteps/wood/step_wood_hollow_01.wav")["license"] == ""


def test_loop_flag_from_name(conn):
    assert row(conn, "ambience/forest/forest_birds_loop_01.wav")["loop"] == 1
    assert row(conn, "impacts/metal/hit_07.wav")["loop"] == 0


def test_folder_counts(conn):
    counts = {r["path"]: r["total_count"] for r in conn.execute("SELECT * FROM folders")}
    assert counts["lib:"] == 38
    assert counts["lib:footsteps"] == 31
    assert counts["lib:footsteps/wood"] == 30


def test_incremental_scan(conn, config, library):
    report = scan(conn, config)
    assert (report.added, report.updated, report.removed, report.unchanged) == (0, 0, 0, 38)

    (library / "impacts/metal/hit_07.wav").unlink()
    meta = library / "ui/_meta.toml"
    meta.write_text(meta.read_text(encoding="utf-8").replace('"CC0"', '"CC BY 4.0"'), encoding="utf-8")
    report = scan(conn, config)
    assert report.removed == 1
    assert report.updated == 4
    assert row(conn, "ui/click/click_hard_01.wav")["license"] == "CC BY 4.0"
    hits = conn.execute("SELECT COUNT(*) FROM sounds_fts WHERE sounds_fts MATCH 'hit'").fetchone()[0]
    assert hits == 0


def test_full_rescan_keeps_everything(conn, config):
    report = scan(conn, config, full=True)
    assert report.added == 38
    assert conn.execute("SELECT COUNT(*) FROM sounds_fts").fetchone()[0] == 38

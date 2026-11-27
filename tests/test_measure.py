"""Fast header readers and the separate listing and measuring passes."""

import struct

import numpy as np
import soundfile

from sound_explorer.query import Explorer
from sound_explorer.scanner import _fast_flac, _fast_wav, measure_pending, read_audio_info, scan


def sf_info(path):
    i = soundfile.info(str(path))
    return round(i.frames * 1000 / i.samplerate), i.channels, i.samplerate


def test_fast_wav_matches_soundfile(tmp_path):
    for name, data, rate, subtype in (
        ("mono16.wav", np.zeros(4410, "float32"), 44100, "PCM_16"),
        ("stereo24.wav", np.zeros((9600, 2), "float32"), 48000, "PCM_24"),
        ("float.wav", np.zeros(2205, "float32"), 22050, "FLOAT"),
    ):
        path = tmp_path / name
        soundfile.write(str(path), data, rate, subtype=subtype)
        info = _fast_wav(path)
        assert (info.duration_ms, info.channels, info.sample_rate) == sf_info(path), name
    assert _fast_wav(tmp_path / "stereo24.wav").bit_depth == 24


def test_fast_wav_skips_chunks_before_data(tmp_path):
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    junk = b"LIST" + struct.pack("<I", 5) + b"abcde" + b"\x00"  # odd size, padded
    data = b"data" + struct.pack("<I", 1600) + b"\x00" * 1600
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + junk + data
    path = tmp_path / "odd.wav"
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    info = _fast_wav(path)
    assert (info.duration_ms, info.channels, info.sample_rate) == (100, 1, 8000)


def test_fast_wav_leaves_compressed_to_soundfile(tmp_path):
    path = tmp_path / "adpcm.wav"
    soundfile.write(str(path), np.zeros(8000, "float32"), 8000, subtype="IMA_ADPCM")
    assert _fast_wav(path) is None
    assert read_audio_info(path).duration_ms == sf_info(path)[0]


def test_fast_flac_matches_soundfile(tmp_path):
    path = tmp_path / "a.flac"
    soundfile.write(str(path), np.zeros((22050, 2), "float32"), 44100, subtype="PCM_16")
    info = _fast_flac(path)
    assert (info.duration_ms, info.channels, info.sample_rate) == sf_info(path)
    assert info.bit_depth == 16


def test_listing_first_then_measuring(config, tmp_path):
    from sound_explorer.index import connect
    conn = connect(tmp_path / "two_pass.db")
    report = scan(conn, config, measure=False)
    assert report.added == 38 and report.measured == 0
    ex = Explorer(config, conn)
    assert "hit_07.wav  not measured yet" in ex.search("metal")
    assert "38 sounds are not measured yet" in ex.search("metal", max_duration=1)
    assert "38 sounds are still waiting" in ex.stats()

    report = measure_pending(conn, config)
    assert report.measured == 38 and report.unreadable == 1
    assert "hit_07.wav  0.50s mono 8k" in ex.search("metal")
    assert "not measured" not in ex.search("metal", max_duration=1)
    assert measure_pending(conn, config).measured == 0
    conn.close()


def test_changed_file_is_measured_again(conn, config, library):
    import os
    from conftest import write_wav
    path = library / "impacts/metal/hit_07.wav"
    write_wav(path, 1.5)
    os.utime(path, (1, 1))
    report = scan(conn, config, only=("lib", "impacts/metal"), recursive=False)
    assert report.updated == 1 and report.measured == 1
    row = conn.execute("SELECT * FROM sounds WHERE filename = 'hit_07.wav'").fetchone()
    assert row["duration_ms"] == 1500 and row["probed"] == 1


def test_only_one_process_updates_at_a_time(config, conn):
    import pytest
    from sound_explorer.index import IndexBusy, IndexLock, connect
    other = connect(config.index_path)
    try:
        with IndexLock(other):
            with pytest.raises(IndexBusy):
                scan(conn, config)
            # Small one-folder refreshes still go through.
            scan(conn, config, only=("lib", "impacts/metal"), recursive=False)
        assert scan(conn, config).unchanged == 38
    finally:
        other.close()

from collections import Counter
from datetime import datetime, timedelta

from hcmc_audit import position, rows, schedule, write_issues


def test_meter_ties_round_up_and_stop_at_last_actual_frame():
    meta = {"video_duration_sec": "1.52", "video_fps": "25"}
    assert list(schedule(meta, True)) == [(0, 0), (13, 0.52), (25, 1)]


def test_bikecam_excludes_endpoint():
    meta = {"video_duration_sec": "10", "video_fps": "100"}
    assert list(schedule(meta, False)) == [(0, 0), (500, 5)]


def test_missing_fix_or_missing_tail_stays_blank():
    start = datetime(2026, 11, 25)
    times = [start, start + timedelta(seconds=1)]
    points = [(10, 106), (11, 107)]
    assert position(times, points, set(), 0.5) == ((10.5, 106.5), None)
    assert position(times, points, {start}, 0.5) == (None, "invalid_fix")
    assert position(times, points, set(), 1.01) == (None, "outside")

    assert position([], [], set(), 0) == (None, "no_samples")
    times[1] = start + timedelta(seconds=31)
    assert position(times, points, set(), 1) == (None, "long_gap")


def test_issue_table_separates_frames_from_samples(tmp_path):
    path = tmp_path / "gps_issues.csv"
    record = dict(branch="soundscape", source_path="GX012738.MP4", drive_file_id="a")
    counts = Counter(frames=46, located=1, missing=45, invalid_fix=45, invalid=215, samples=222)
    clean = Counter(frames=10, located=10, samples=50)
    write_issues(
        path,
        [
            (dict(record, drive_file_id="b"), clean),
            (dict(record, drive_file_id="c"), clean + Counter(invalid=1)),
            (record, counts),
        ],
    )
    first, second = rows(path)
    assert first["missing_pct"] == "97.83"
    assert first["invalid_fix_frames"] == "45"
    assert first["invalid_samples"] == "215"
    assert second["drive_file_id"] == "c" and second["missing"] == "0"
    write_issues(path, [(record, clean)])
    assert rows(path) == []


def test_out_of_bounds_is_a_separate_issue_even_without_blanks(tmp_path):
    record = dict(branch="bikecam", source_path="ride.MP4", drive_file_id="a")
    counts = Counter(frames=3, located=3, out_of_bounds=1)
    path = tmp_path / "issues.csv"
    write_issues(path, [(record, counts)])
    (issue,) = rows(path)
    assert issue["missing"] == "0"
    assert issue["out_of_bounds"] == "1"

import pandas as pd
import pytest
from gopro_gps import parse_gps_timeseries


def gps_sample(second, mode, *, mode_first=False):
    fields = [
        ("GPS Latitude", f"10 deg 45' {second}.00\" N"),
        ("GPS Longitude", "106 deg 42' 0.00\" E"),
        ("GPS Altitude", "12 m"),
        ("GPS Speed", "0"),
        ("GPS Speed 3D", "0"),
        ("GPS Date Time", f"2026:12:01 12:35:{second:02}.000"),
        ("GPSDOP", "99.99" if mode == "Unknown (0)" else "1.20"),
    ]
    fields.insert(0 if mode_first else len(fields), ("GPS Measure Mode", mode))
    return "\n".join(f"[GoPro] {k} : {v}" for k, v in fields)


@pytest.mark.parametrize("mode_first", [False, True])
def test_packet_boundaries_and_quality_belong_to_the_same_sample(mode_first):
    modes = ["3-Dimensional Measurement", "Unknown (0)", "2-Dimensional Measurement"]
    a, b, c = [gps_sample(i, m, mode_first=mode_first) for i, m in enumerate(modes)]
    rows = parse_gps_timeseries(f"{a}\n{b}\n[GoPro] Time Stamp : 2.000\n{c}", "ride")
    assert [r["gps_measure_mode"] for r in rows] == modes
    assert [r["gpsdop"] for r in rows] == ["1.20", "99.99", "1.20"]
    assert [r["gps_datetime"][-6:] for r in rows] == ["00.000", "01.000", "02.000"]


def test_invalid_fix_blocks_interpolation_and_preserves_clock(load_script, tmp_path):
    index = load_script("04_build_gps_index.py")
    assign = load_script("06_assign_frame_gps.py")
    modes = ["Unknown (0)", "2-Dimensional Measurement", "3-Dimensional Measurement", "Unknown (0)"]
    raw = "\n".join(gps_sample(i, m) for i, m in enumerate(modes))
    rows = parse_gps_timeseries(raw, "ride")
    pd.DataFrame(rows).to_csv(tmp_path / "gps_timeseries.csv.gz", index=False)
    gps = index.load_gps_timeseries(tmp_path)
    assert gps["valid_fix"].tolist() == [False, True, True, False]
    assert gps["alt"].isna().tolist() == [True, True, False, True]
    t0 = gps.iloc[0]["gps_datetime"]
    for seconds in [0, 0.5, 2.5, 3, 3.5]:
        assert assign.interpolate_gps(t0 + pd.Timedelta(seconds=seconds), gps)["gps_lat"] is None
    mid = assign.interpolate_gps(t0 + pd.Timedelta(seconds=1.5), gps)
    assert mid["gps_lat"] == pytest.approx(10.75 + 1.5 / 3600)
    assert mid["gps_alt"] is None


def test_missing_coordinates_and_repeated_clock_during_signal_loss(load_script, tmp_path):
    index = load_script("04_build_gps_index.py")
    locked = gps_sample(0, "3-Dimensional Measurement")
    lost = gps_sample(0, "Unknown (0)").replace("""10 deg 45' 0.00" N""", "-")
    rows = parse_gps_timeseries(f"{locked}\n{lost}", "ride")
    assert len(rows) == 2
    pd.DataFrame(rows).to_csv(tmp_path / "gps_timeseries.csv.gz", index=False)
    gps = index.load_gps_timeseries(tmp_path)
    assert gps["valid_fix"].tolist() == [False, False]
    assert gps[["lat", "lon"]].isna().all().all()


def test_short_clip_duration_uses_movie_tag(load_script, tmp_path):
    raw = "[QuickTime] Duration : 19.05 s\n[QuickTime] Sample Duration : 0.05 s"
    camera = load_script("00_process_videos.py")
    row = camera.parse_video_metadata(raw, tmp_path / "ride.MP4", "ride")
    assert row["video_duration_sec"] == 19.05
    rebuild = load_script("rebuild_csvs_from_exif.py")
    rebuilt = rebuild.parse_video_metadata_from_exif(raw, tmp_path / "ride_exif.txt.gz")
    assert rebuilt["video_duration_sec"] == 19.05

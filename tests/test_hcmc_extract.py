import struct

import pandas as pd
import pytest
from hcmc_extract import check_samples, gps9, verify_manifest


def test_packet_count_and_precision():
    scales = struct.pack(">9i", 10**7, 10**7, 1000, 1000, 100, 1, 1000, 100, 1)
    prefix = b"lllllllSS" + scales + b"GPSAF\x04\x00\x01MSLVGPS9? \x00\x01"
    fix = (107990322, 1066086073, 6641, 63, 9, 9825, 13081200, 339, 3)
    raw = prefix + struct.pack(">7i2H", *fix)
    row = dict(
        gps_latitude="""10 deg 47' 56.515920" N""",
        gps_longitude="""106 deg 36' 30.986280" E""",
        gps_altitude="6.641 m",
        gps_speed="0.2268",
        gps_speed_3d="0.324",
        gpsdop="3.39",
        gps_measure_mode="3-Dimensional Measurement",
        gps_datetime="2026:11:25 03:38:01.200",
    )
    assert list(gps9(raw)) == [fix]
    check_samples(gps9(raw), [row])
    with pytest.raises(ValueError):
        check_samples(gps9(raw + raw), [row])
    with pytest.raises(ValueError, match="GPS values"):
        check_samples(gps9(raw), [dict(row, gps_latitude="""10 deg 47' 56.52" N""")])
    with pytest.raises(ValueError, match="GPS mode"):
        check_samples(gps9(raw), [dict(row, gps_measure_mode="Unknown (0)")])
    with pytest.raises(struct.error):
        list(gps9(raw[:-1]))


def test_ambiguous_frame_join_fails():
    table = pd.DataFrame(dict(video_id=["a", "b"], base_video_id=["day_1", "day_1"]))
    with pytest.raises(ValueError, match="base_video_id"):
        verify_manifest(table)


def test_soundscape_frame_numbers_are_source_frames():
    from hcmc_sound import frame_numbers, meter_id

    assert meter_id("day_7_12_09-2026/decibel meter reading/GX123.MP4") == "hcmc_12_09_2026_GX123"
    assert frame_numbers(100, 100, 2) == [0, 50]
    assert frame_numbers(25, 25, 4) == [0, 6, 13, 19]
    assert frame_numbers(25, 25, 5) == [0, 5, 10, 15, 20]
    assert frame_numbers(374, 25, 4)[-1] == 369


def test_verify_remote_requires_one_matching_hash(monkeypatch):
    import json

    import hcmc_batch

    item = {"Path": "frames/day_02/a.jpg", "Hashes": {"md5": "abc"}}
    inventory = [item]
    monkeypatch.setattr(
        hcmc_batch.subprocess, "check_output", lambda *a, **k: json.dumps(inventory)
    )
    expected = {item["Path"]: "abc"}
    hcmc_batch.verify_remote("test:", expected)
    inventory.append(item)
    with pytest.raises(ValueError, match="ambiguous"):
        hcmc_batch.verify_remote("test:", expected)
    inventory.pop()
    item["Hashes"]["md5"] = "different"
    with pytest.raises(ValueError, match="changed"):
        hcmc_batch.verify_remote("test:", expected)
    inventory.clear()
    with pytest.raises(ValueError, match="missing"):
        hcmc_batch.verify_remote("test:", expected)

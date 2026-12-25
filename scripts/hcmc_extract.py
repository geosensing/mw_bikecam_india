"""Process a verified HCMC original with the existing city collector."""

import gzip
import hashlib
import importlib
import json
import math
import re
import struct
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from PIL import Image

camera = importlib.import_module("00_process_videos")
index = importlib.import_module("04_build_gps_index")
assign = importlib.import_module("06_assign_frame_gps")
INTERVAL = 5
GPS9 = struct.Struct(">7i2H")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify_manifest(table):
    for key in ("video_id", "base_video_id", "drive_file_id", "source_path"):
        require(table[key].notna().all() and table[key].is_unique, f"invalid {key}")
    for row in table.itertuples():
        path = Path("input") / row.source_path
        require(not path.is_absolute() and ".." not in path.parts, "unsafe path")
        require(camera.generate_video_id(path) == row.video_id, "EXIF ID mismatch")
        require(camera.generate_frame_id(path) == row.base_video_id, "frame ID mismatch")


def md5(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "md5").hexdigest()


def gps9(packet):
    """Independent check for the HERO13 layout confirmed with GoPro's parser.

    The demo formatter cannot decode this mixed-type GPS9 structure. Reject
    other layouts instead of guessing their scale or silently truncating rows.
    """
    require(b"GPS5" not in packet, "unexpected GPS5")
    for match in re.finditer(rb"GPS9", packet):
        i = match.start()
        require(
            (packet[i + 4 : i + 6] == b"? " and b"lllllllSS" in packet[max(0, i - 96) : i]),
            "GPS9 type",
        )
        require(
            struct.unpack_from(">9i", packet, i - 48)
            == (10000000, 10000000, 1000, 1000, 100, 1, 1000, 100, 1),
            "GPS9 scale",
        )
        count = struct.unpack_from(">H", packet, i + 6)[0]
        for n in range(count):
            yield GPS9.unpack_from(packet, i + 8 + n * GPS9.size)


def check_samples(raw, rows):
    for values, row in zip(raw, rows, strict=True):
        y, x, z, s, v, d, m, q, f = values
        stamp = datetime(2000, 1, 1) + timedelta(days=d, milliseconds=m)
        require(row["gps_datetime"] == stamp.strftime("%Y:%m:%d %H:%M:%S.%f")[:-3], "GPS time")
        mode = {2: "2-Dimensional Measurement", 3: "3-Dimensional Measurement"}.get(
            f, f"Unknown ({f})"
        )
        require(row["gps_measure_mode"] == mode, "GPS mode")
        pairs = [
            (index.dms_to_decimal(row["gps_latitude"]), y / 1e7),
            (index.dms_to_decimal(row["gps_longitude"]), x / 1e7),
            (index.parse_altitude(row["gps_altitude"]), z / 1000),
            (float(row["gps_speed"]), s * 0.0036),
            (float(row["gps_speed_3d"]), v * 0.036),
            (float(row["gpsdop"]), q / 100),
        ]
        require(all(a is not None and abs(a - b) < 1e-8 for a, b in pairs), "GPS values")


def archive_packets(path, out, vid, rows, duration):
    report = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "d",
                "-show_entries",
                "stream=index,codec_tag_string:packet=stream_index,pts_time,duration_time,pos,size",
                "-of",
                "json",
                str(path),
            ],
            timeout=900,
        )
    )
    (stream,) = [s["index"] for s in report["streams"] if s["codec_tag_string"] == "gpmd"]
    offsets, samples = [], []
    with (
        path.open("rb") as source,
        gzip.GzipFile(out / f"{vid}.bin.gz", "wb", compresslevel=3, mtime=0) as buf,
    ):
        for p in report["packets"]:
            if p["stream_index"] != stream:
                continue
            source.seek(int(p["pos"]))
            packet = source.read(int(p["size"]))
            require(len(packet) == int(p["size"]) and packet.startswith(b"DEVC"), "bad packet")
            buf.write(packet)
            samples.extend(gps9(packet))
            t = float(p["pts_time"])
            offsets.append(
                dict(
                    packet_index=len(offsets),
                    start_sec=t,
                    end_sec=t + float(p["duration_time"]),
                    bytes=len(packet),
                )
            )
    require(offsets and abs(offsets[-1]["end_sec"] - duration) < 1.1, "telemetry coverage")
    pd.DataFrame(offsets).to_csv(out / f"{vid}.csv", index=False)
    check_samples(samples, rows)
    return len(offsets)


def extract(record, out, meter_rate=None):
    path = Path("input") / record.source_path
    require(
        path.stat().st_size == record.size_bytes and md5(path) == record.md5, "original checksum"
    )
    vid = record.video_id
    for folder in ("exif", "telemetry", "frames"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    # The collector reuses this dump. Its default arcsecond rounding merges
    # distinct positions, so use six decimals in the existing DMS format.
    dump = out / "exif" / f"{vid}_exif.txt.gz"
    result = subprocess.run(
        [
            "exiftool",
            "-G",
            "-ee",
            "-a",
            "-c",
            "%.0f deg %.0f' %.6f\"",
            "-api",
            "LargeFileSupport=1",
            str(path),
        ],
        capture_output=True,
        check=True,
        timeout=1200,
    )
    text = result.stdout.decode()
    require(
        not result.stderr and not re.search(r"^\[ExifTool\]\s+(Warning|Error)", text, re.M),
        "ExifTool diagnostics",
    )
    dump.write_bytes(gzip.compress(result.stdout, compresslevel=3, mtime=0))
    if meter_rate:
        from hcmc_sound import meter_frames

        meta = camera.parse_video_metadata(text, path, vid)
        rows = camera.parse_gps_timeseries(text, vid)
        frames = meter_frames(path, out, record, rows, meter_rate)
    else:
        meta, rows, frames = camera.process_video(path, out, out / "frames", INTERVAL, 95)
    require(meta["video_id"] == vid and frames, "missing frames or mismatched video")
    duration = frames[0]["video_duration_sec"]
    meta.update(
        video_duration_sec=duration,
        video_fps=frames[0]["video_fps"],
        drive_file_id=record.drive_file_id,
        file_created_at=None,
        file_modified_at=record.drive_modified,
        camera_model=re.search(r"^\[QuickTime\]\s+Camera Model Name\s+: (.+)", text, re.M)[1],
    )
    packets = archive_packets(path, out / "telemetry", vid, rows, duration)
    require(
        packets == len(re.findall(r"^\[QuickTime\]\s+Sample Time\s+:", text, re.M)), "packet count"
    )
    if not meter_rate:
        require(len(frames) == math.ceil(duration / INTERVAL), "frame count")
    for n, frame in enumerate(frames):
        name = frame["frame_filename"]
        if not meter_rate:
            require(
                name == f"{record.base_video_id}_frame{n:06d}.jpg"
                and frame["timestamp_sec"] == n * INTERVAL,
                "frame timing",
            )
        image = out / "frames" / name
        with Image.open(image) as picture:
            picture.load()
            require("x".join(map(str, picture.size)) == meta["video_resolution_wxh"], "resolution")
        require(md5(image) == frame["md5_hash"], "JPEG checksum")
    for n, row in enumerate(rows):
        row.update(sample_index=n, drive_file_id=record.drive_file_id)
    gps = pd.DataFrame(
        rows, columns=["video_id", *camera.GPS_FIELDS.values(), "sample_index", "drive_file_id"]
    )
    gps.to_csv(
        out / "gps_timeseries.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    pd.DataFrame([meta]).to_csv(out / "exif_metadata.csv", index=False)
    table = pd.DataFrame(frames)
    table.to_csv(out / "frame_metadata.csv", index=False)
    points = index.load_gps_timeseries(out)
    require(len(points) == len(rows), "GPS loss in city index")
    videos = index.detect_clock_offset(index.load_video_metadata(out), points)
    joined = assign.assign_frame_gps(
        table.assign(base_video_id=table.video_id),
        videos,
        points,
        interval_sec=INTERVAL,
        anchor="gps",
    )
    joined.to_csv(out / "frames_with_gps.csv", index=False)
    gaps = points.gps_datetime.diff().dt.total_seconds()
    return dict(
        video_id=vid,
        packets=packets,
        gps_rows=len(rows),
        unique_positions=len(points.loc[points.valid_fix, ["lat", "lon"]].drop_duplicates()),
        invalid_fixes=int((~points.valid_fix).sum()),
        gaps_over_1s=int((gaps > 1).sum()),
        max_gap_s=float(gaps.max()) if len(gaps) > 1 else None,
        frames=len(frames),
        unlocated=int(joined.gps_lat.isna().sum()),
    )

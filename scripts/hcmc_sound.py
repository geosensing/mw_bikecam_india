"""Soundscape adapter for the HCMC meter recordings only."""

import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from hcmc_extract import camera, index, md5, require


def meter_id(path):
    day = Path(path).parts[0]
    date = datetime.strptime(day.replace("-", "_").split("_", 2)[2], "%m_%d_%Y")
    return f"hcmc_{date:%m_%d_%Y}_{Path(path).stem}"


def frame_numbers(total, fps, rate):
    # Round each target independently. For example, 25 fps cannot be evenly
    # divided into quarter seconds. A constant stride would accumulate drift.
    return [
        n
        for i in range((total * rate + fps - 1) // fps)
        if (n := (2 * i * fps + rate) // (2 * rate)) < total
    ]


def meter_frames(path, out, record, rows, rate):
    from soundscape.extract_exif import extract_exif_from_video, save_exif
    from soundscape.extract_gps import compute_gps_stats, save_gps

    prefix = meter_id(record.source_path)
    metadata = extract_exif_from_video(path)
    (video,) = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=nb_frames,r_frame_rate,avg_frame_rate,duration",
                "-of",
                "json",
                str(path),
            ]
        )
    )["streams"]
    fps = int(metadata["VideoFrameRate"])
    require(
        fps >= rate
        and all(camera.parse_fraction(video[k]) == fps for k in ("r_frame_rate", "avg_frame_rate")),
        "unexpected meter frame rate",
    )
    total = int(video["nb_frames"])
    require(abs(float(video["duration"]) * fps - total) < 0.01, "meter duration")
    nums = frame_numbers(total, fps, rate)
    save_exif(metadata, out / "exif" / f"{prefix}_exif.json")
    points = [
        dict(
            latitude=index.dms_to_decimal(r["gps_latitude"]),
            longitude=index.dms_to_decimal(r["gps_longitude"]),
            altitude=index.parse_altitude(r["gps_altitude"]),
            datetime=r["gps_datetime"],
            speed=float(r["gps_speed"]),
            speed_3d=float(r["gps_speed_3d"]),
            gps_measure_mode=r["gps_measure_mode"],
            gpsdop=r["gpsdop"],
        )
        for r in rows
    ]
    (out / "gps").mkdir(exist_ok=True)
    valid = [
        p
        for p in points
        if p["gps_measure_mode"] in ("2-Dimensional Measurement", "3-Dimensional Measurement")
    ]
    stats = compute_gps_stats(valid)
    save_gps(
        dict(source_file=str(path), telemetry_points=points, **stats, total_samples=len(points)),
        out / "gps" / f"{prefix}_gps.json",
    )
    # showinfo verifies the actual timestamps after selection, before JPEG encoding.
    log = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-y",
            "-i",
            str(path),
            "-vf",
            f"select=eq(n\\,round(selected_n*{fps}/{rate})),showinfo",
            "-fps_mode",
            "passthrough",
            "-q:v",
            "2",
            "-start_number",
            "0",
            str(out / "frames" / "tmp_%06d.jpg"),
        ],
        check=True,
        stderr=subprocess.PIPE,
        text=True,
        timeout=1800,
    ).stderr
    times = [float(t) for t in re.findall(r"\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([^ ]+)", log)]
    require(
        len(times) == len(nums) and all(abs(t - n / fps) < 0.001 for t, n in zip(times, nums)),
        "meter presentation times",
    )
    frames = []
    for i, n in enumerate(nums):
        name = f"{prefix}_{n:06d}.jpg"
        image = (out / "frames" / f"tmp_{i:06d}.jpg").replace(out / "frames" / name)
        frames.append(
            dict(
                video_id=record.base_video_id,
                source_folder=path.parent.name,
                video_name=path.stem,
                original_video_filename=path.name,
                frame_filename=name,
                frame_number=n,
                timestamp_sec=n / fps,
                timestamp_display=str(timedelta(seconds=n / fps)),
                video_fps=fps,
                video_duration_sec=total / fps,
                md5_hash=md5(image),
                soundscape_id=prefix,
                elapsed_s=n / fps,
                drive_file_id=record.drive_file_id,
            )
        )
    return frames

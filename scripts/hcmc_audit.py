"""Audit a read-only Drive snapshot against the HCMC sampling plan. See HCMC.md."""

import csv
import gzip
import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path("data/hcmc/audit")
TABLES = {
    "exif_metadata.csv",
    "frame_metadata.csv",
    "frames_with_gps.csv",
    "gps_timeseries.csv.gz",
}


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def rows(path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt", newline="") as f:
        return list(csv.DictReader(f))


def schedule(meta, meter):
    duration = float(meta["video_duration_sec"])
    fps = float(meta["video_fps"])
    check(duration > 0 and fps > 0, meta)
    if meter:
        # Stop if the nearest source frame lies beyond the last frame.
        for i in range(math.ceil(duration * 2)):
            n = math.floor(i * fps / 2 + 0.5)
            if n < round(duration * fps):
                yield n, n / fps
    else:
        for t in range(0, math.ceil(duration), 5):
            yield round(t * fps), t


def degrees(value):
    d, _, m, sec, direction = value.split()
    magnitude = float(d) + float(m[:-1]) / 60 + float(sec[:-1]) / 3600
    return -magnitude if direction in ("S", "W") else magnitude


def position(times, coords, bad, t):
    if not times:
        return None, "no_samples"
    target = times[0] + timedelta(seconds=t)
    a = bisect_right(times, target) - 1
    b = bisect_left(times, target)
    if a < 0 or b == len(times):
        return None, "outside"
    if times[a] in bad or times[b] in bad:
        return None, "invalid_fix"
    span = (times[b] - times[a]).total_seconds()
    if span > 30:
        return None, "long_gap"
    weight = (target - times[a]).total_seconds() / span if span else 0
    return tuple((1 - weight) * x + weight * y for x, y in zip(coords[a], coords[b])), None


def audit(record, drive):
    key = record["drive_file_id"]
    folder = ROOT / "receipts" / key
    marker = folder / "complete.json"
    report = json.loads(marker.read_text())
    vid = record["video_id"]
    branch = record["branch"]
    meter = branch == "soundscape"
    check(report["video_id"] == vid and report["md5"] == record["md5"], vid)
    check(set(report["checksums"]) == TABLES, vid)
    for name, md5 in {"complete.json": digest(marker), **report["checksums"]}.items():
        path = f"_checkpoints/{key}/{name}"
        check(digest(folder / name) == md5 == drive.get(path), path)
    artifacts = {f"{branch}/{p}": h for p, h in report["artifacts"].items()}
    for path, md5 in artifacts.items():
        check(md5 and drive.get(path) == md5, path)
    expected = {
        record["exif_path"],
        f"{branch}/telemetry/{vid}.bin.gz",
        f"{branch}/telemetry/{vid}.csv",
    }
    sid = record["soundscape_id"]
    if meter:
        expected.update({f"{branch}/{k}/{sid}_{k}.json" for k in ("gps", "exif")})
    (meta,) = rows(folder / "exif_metadata.csv")
    check(meta["video_id"] == vid and meta["drive_file_id"] == key, vid)
    check(meta["file_size_bytes"] == record["size_bytes"], vid)
    gps = rows(folder / "gps_timeseries.csv.gz")
    times = []
    for i, point in enumerate(gps):
        check(point["video_id"] == vid and point["drive_file_id"] == key, vid)
        check(int(point["sample_index"]) == i, (vid, i))
        times.append(datetime.strptime(point["gps_datetime"], "%Y:%m:%d %H:%M:%S.%f"))
    coords = [(degrees(p["gps_latitude"]), degrees(p["gps_longitude"])) for p in gps]
    modes = {"2-Dimensional Measurement", "3-Dimensional Measurement"}
    bad = {
        stamp
        for stamp, point, (lat, lon) in zip(times, gps, coords)
        if point["gps_measure_mode"] not in modes or max(abs(lat), abs(lon)) < 0.001
    }
    check(sum(stamp in bad for stamp in times) == report["invalid_fixes"], vid)
    # Preserve clock reversals as issues before matching the GPS index's time order.
    reversals = sum(b < a for a, b in zip(times, times[1:]))
    if reversals:
        coords = [coords[i] for i in sorted(range(len(times)), key=times.__getitem__)]
        times.sort()
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    check(len(times) == report["gps_rows"], vid)
    check(sum(g > 1 for g in gaps) == report["gaps_over_1s"], vid)
    end = (times[-1] - times[0]).total_seconds() if times else -1
    frames = rows(folder / "frame_metadata.csv")
    joined = rows(folder / "frames_with_gps.csv")
    out_of_bounds = 0
    reasons = Counter()
    base = record["base_video_id"]
    for i, (raw, row, (n, t)) in enumerate(zip(frames, joined, schedule(meta, meter), strict=True)):
        name = f"{sid}_{n:06d}.jpg" if meter else f"{base}_frame{i:06d}.jpg"
        path = f"{record['frames_dir']}/{name}"
        expected.add(path)
        for item in (raw, row):
            check(item["frame_filename"] == name and item["video_id"] == base, path)
            check(item["md5_hash"] == artifacts.get(path), path)
            check(int(item["frame_number"]) == n, path)
            check(abs(float(item["timestamp_sec"]) - t) < 1e-6, path)
        lat, lon = row["gps_lat"], row["gps_lon"]
        xy, reason = position(times, coords, bad, t)
        if lat or lon:
            check(xy is not None and math.dist(xy, (float(lat), float(lon))) < 1e-7, path)
            if not (9 < float(lat) < 12 and 105 < float(lon) < 108):
                out_of_bounds += 1
            check(t <= end + 1e-6, path)
        else:
            check(xy is None, f"usable GPS left blank: {path}")
            reasons[reason] += 1
    missing = reasons.total()
    check(expected == artifacts.keys(), expected ^ artifacts.keys())
    check(len(frames) == report["frames"] and missing == report["unlocated"], vid)
    return (
        Counter(
            videos=1,
            frames=len(frames),
            located=len(frames) - missing,
            missing=missing,
            out_of_bounds=out_of_bounds,
            **reasons,
            samples=len(times),
            reversals=reversals,
            gaps=report["gaps_over_1s"],
            invalid=report["invalid_fixes"],
        ),
        expected,
    )


ISSUE_COLUMNS = (
    "branch",
    "source_path",
    "frames",
    "located",
    "missing",
    "missing_pct",
    "invalid_fix_frames",
    "outside_frames",
    "long_gap_frames",
    "no_samples_frames",
    "gps_samples",
    "invalid_samples",
    "gaps_over_1s",
    "clock_reversals",
    "out_of_bounds",
    "drive_file_id",
)


def write_issues(path, audited):
    issues = []
    for record, c in audited:
        if not (c["missing"] or c["invalid"] or c["gaps"] or c["reversals"] or c["out_of_bounds"]):
            continue
        issues.append(
            {
                "branch": record["branch"],
                "source_path": record["source_path"],
                "drive_file_id": record["drive_file_id"],
                "frames": c["frames"],
                "located": c["located"],
                "missing": c["missing"],
                "missing_pct": 100 * c["missing"] / c["frames"],
                "invalid_fix_frames": c["invalid_fix"],
                "outside_frames": c["outside"],
                "long_gap_frames": c["long_gap"],
                "no_samples_frames": c["no_samples"],
                "gps_samples": c["samples"],
                "invalid_samples": c["invalid"],
                "gaps_over_1s": c["gaps"],
                "clock_reversals": c["reversals"],
                "out_of_bounds": c["out_of_bounds"],
            }
        )
    issues.sort(key=lambda r: (-r["missing_pct"], -r["missing"], r["source_path"]))
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ISSUE_COLUMNS)
        writer.writeheader()
        for row in issues:
            writer.writerow(dict(row, missing_pct=round(row["missing_pct"], 2)))
    print(len(issues), "of", len(audited), "videos flagged in", path)


def main():
    catalog = ROOT.parent / "catalog.csv"
    records = rows(catalog)
    sources = json.loads((ROOT / "sources.json").read_text())
    originals = {(r["ID"], r["Path"], str(r["Size"]), r["Hashes"]["md5"]) for r in sources}
    planned = {(r["drive_file_id"], r["source_path"], r["size_bytes"], r["md5"]) for r in records}
    check(
        len(records) == len(planned) == len({r["drive_file_id"] for r in records}) == 697,
        "catalog",
    )
    check(originals == planned, list(originals ^ planned)[:3])
    drive = {}
    done = set()
    for item in json.loads((ROOT / "drive.json").read_text()):
        path = item["Path"]
        check(path not in drive and item["Size"] > 0, path)
        drive[path] = item["Hashes"]["md5"]
        if path.endswith("/complete.json"):
            done.add(path.split("/")[1])
    check(digest(catalog) == drive["catalog.csv"], "catalog.csv")
    totals = {"bikecam": Counter(), "soundscape": Counter()}
    verified = set()
    audited = []
    for record in records:
        if record["drive_file_id"] in done:
            counts, paths = audit(record, drive)
            check(verified.isdisjoint(paths), record["video_id"])
            verified.update(paths)
            audited.append((record, counts))
            totals[record["branch"]].update(counts)
            done.remove(record["drive_file_id"])
    check(not done, done)
    extra = {p for p in drive if p.endswith(".jpg")} - verified
    print(len(originals), "originals matched")
    for branch, counts in totals.items():
        print(branch, dict(counts))
    print(len(extra), "JPEGs outside receipts", sorted(extra)[:2])
    if sum(c["videos"] for c in totals.values()) == len(records):
        check(not extra, "unexpected final JPEGs")
    write_issues(ROOT / "gps_issues.csv", audited)
    outside = sum(c["out_of_bounds"] for c in totals.values())
    check(not outside, f"{outside} frames outside HCMC bounds, see gps_issues.csv")


if __name__ == "__main__":
    main()

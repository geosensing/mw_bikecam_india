"""Run the HCMC manifest. A receipt follows each verified Drive upload."""

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

import pandas as pd
from hcmc_extract import extract, index, md5, require
from hcmc_layout import catalog, collection

TABLES = ("exif_metadata.csv", "gps_timeseries.csv.gz", "frame_metadata.csv", "frames_with_gps.csv")
MANIFEST = Path("video_manifest.csv")
CITY = Path("data/hcmc")
RECEIPTS = Path("receipts")


def transfer(*args):
    subprocess.run(
        ["rclone", *args, "--checksum", "--retries", "3", "--low-level-retries", "6"],
        check=True,
        timeout=3600,
    )


def publish(path, destination):
    # rclone compares Drive's reported MD5 after each transfer. Keep immutable
    # originals and separate per-video metadata for rebuilding the city tables.
    transfer("copy", str(path), destination, "--no-traverse", "--transfers", "5", "--immutable")


def verify_remote(destination, expected):
    inventory = json.loads(
        subprocess.check_output(
            ["rclone", "lsjson", destination, "-R", "--files-only", "--hash", "--hash-type", "md5"],
            timeout=3600,
        )
    )
    found = {}
    for item in inventory:
        name = item["Path"]
        require(name not in found, f"ambiguous output path {name}")
        found[name] = item["Hashes"].get("md5")
    for name, digest in expected.items():
        require(found.get(name) == digest, f"missing or changed upload {name}")
    print("VERIFIED", destination, len(expected), flush=True)


def build_tables(table, receipts, out):
    out.mkdir(parents=True, exist_ok=True)
    reports = []
    for r in table.itertuples():
        part = receipts / r.drive_file_id
        report = json.loads((part / "complete.json").read_text())
        require(report["video_id"] == r.video_id and report["md5"] == r.md5, "changed source")
        for name in TABLES:
            require(md5(part / name) == report["checksums"][name], "changed receipt")
        reports.append({k: v for k, v in report.items() if k not in ("checksums", "artifacts")})
    pd.DataFrame(reports).to_csv(out / "extraction_report.csv", index=False)
    for name in TABLES:
        combined = pd.concat(
            (
                pd.read_csv(receipts / i / name, dtype=str, keep_default_na=False)
                for i in table.drive_file_id
            ),
            ignore_index=True,
        )
        if name == "gps_timeseries.csv.gz":
            require(
                not combined.duplicated(["video_id", "sample_index"]).any(), "duplicate GPS keys"
            )
            require(len(combined) == sum(r["gps_rows"] for r in reports), "lost samples")
        elif name == "exif_metadata.csv":
            require(combined.video_id.tolist() == table.video_id.tolist(), "wrong EXIF keys")
        else:
            require(
                combined.frame_filename.is_unique
                and set(combined.video_id) == set(table.base_video_id),
                "frame keys",
            )
            require(len(combined) == sum(r["frames"] for r in reports), "lost frames")
        combined.to_csv(
            out / name,
            index=False,
            compression={"method": "gzip", "mtime": 0} if name.endswith(".gz") else None,
        )
    videos, points = index.build_gps_index(out, out / "gps_index")
    require(
        len(videos) == len(table) and len(points) == sum(r["gps_rows"] for r in reports),
        "index counts",
    )
    expected = {str(p.relative_to(out)): md5(p) for p in out.rglob("*") if p.is_file()}
    for row in table.itertuples():
        marker = receipts / row.drive_file_id / "complete.json"
        artifacts = json.loads(marker.read_text())["artifacts"]
        require(expected.keys().isdisjoint(artifacts), "duplicate output filename")
        expected.update(artifacts)
    return expected


def process(record, source, dest, meter_rate=None):
    root = dest
    dest += record.branch + "/"
    receipt = RECEIPTS / record.drive_file_id
    original = Path("input") / record.source_path
    stage = Path("work") / record.drive_file_id
    if (receipt / "complete.json").exists():
        result = json.loads((receipt / "complete.json").read_text())
        require(
            result["md5"] == record.md5
            and result["video_id"] == record.video_id
            and result.get("meter_hz") == meter_rate,
            "stale receipt",
        )
        return
    require(shutil.disk_usage(".").free > record.size_bytes + 4 * 2**30, "low disk")
    start = time.monotonic()
    if not original.exists() or md5(original) != record.md5:
        transfer("copyto", source + record.source_path, str(original))
    downloaded = time.monotonic()
    result = extract(record, stage, meter_rate)
    result["meter_hz"] = meter_rate
    extracted = time.monotonic()
    receipt.mkdir(parents=True, exist_ok=True)
    for name in TABLES:
        shutil.copyfile(stage / name, receipt / name)
    folders = ["exif", "frames", "telemetry"]
    if meter_rate:
        folders.append("gps")
    artifacts = {}
    for folder in folders:
        suffix = "/" + collection(record.source_path) if folder == "frames" else ""
        for path in (stage / folder).iterdir():
            artifacts[folder + suffix + "/" + path.name] = md5(path)
        publish(stage / folder, dest + folder + suffix)
    remote = root + "_checkpoints/" + record.drive_file_id
    publish(receipt, remote)
    result.update(
        artifacts=artifacts,
        md5=record.md5,
        download_s=round(downloaded - start, 2),
        extraction_s=round(extracted - downloaded, 2),
        upload_s=round(time.monotonic() - extracted, 2),
        checksums={name: md5(receipt / name) for name in TABLES},
    )
    marker = stage / "complete.json"
    marker.write_text(json.dumps(result, allow_nan=False))
    transfer("copyto", str(marker), remote + "/complete.json", "--immutable")
    marker.replace(receipt / "complete.json")
    original.unlink()
    shutil.rmtree(stage)
    print(
        "COMPLETE",
        record.drive_file_id,
        result["gps_rows"],
        result["frames"],
        "unlocated",
        result["unlocated"],
        "gaps",
        result["gaps_over_1s"],
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Read-only rclone root ending in :")
    parser.add_argument("--dest", required=True, help="Dedicated results root ending in :")
    args = parser.parse_args()
    require(
        args.source != args.dest and all(x.endswith(":") for x in (args.source, args.dest)),
        "separate roots required",
    )
    table = catalog(pd.read_csv(MANIFEST))
    remote = args.dest + "_checkpoints"
    transfer("copy", remote, str(RECEIPTS))
    groups = dict(tuple(table.groupby("branch")))
    for name, subset in groups.items():
        (CITY / name).mkdir(parents=True, exist_ok=True)
        subset.to_csv(CITY / name / MANIFEST, index=False)
    # Interleave recording types across the complete inventory.
    table = table.sort_values(["collection", "source_path"])
    failures = []
    consecutive = 0
    for n, r in enumerate(table.itertuples(), 1):
        print("VIDEO", n, r.drive_file_id, flush=True)
        try:
            meter = r.branch == "soundscape"
            process(r, args.source, args.dest, 2 if meter else None)
            consecutive = 0
        except Exception as exc:
            print("GAP", r.drive_file_id, repr(exc), flush=True)
            failures.append(r.drive_file_id)
            consecutive += 1
            if consecutive >= 3 or shutil.disk_usage(".").free < 20 * 2**30:
                raise
    require(not failures, f"unresolved videos: {failures}")
    for name, subset in groups.items():
        expected = build_tables(subset, RECEIPTS, CITY / name)
        publish(CITY / name, args.dest + name)
        verify_remote(args.dest + name, expected)
    print("FINISHED", len(table), flush=True)


if __name__ == "__main__":
    main()

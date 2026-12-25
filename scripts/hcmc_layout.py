"""Catalog the HCMC originals and map the two downstream filename conventions."""

from pathlib import Path

import pandas as pd
from hcmc_extract import require, verify_manifest
from hcmc_sound import meter_id


def collection(path):
    root = Path(path).parts[0]
    if root.startswith("day_"):
        return f"day_{int(root.split('_')[1]):02d}"
    if root.startswith("Test"):
        return "test"
    return {
        "12_01_2026 walking videos": "walk_2026_12_01",
        "walking videos_05_12_2026": "walk_2026_12_05",
    }[root]


def catalog(table):
    verify_manifest(table)
    table = table.copy()
    meter = table.source_path.str.contains("decibel", case=False)
    require(len(table) == 697 and meter.sum() == 280, "HCMC inventory changed")
    table["branch"] = meter.map({True: "soundscape", False: "bikecam"})
    table["collection"] = table.source_path.map(collection)
    table["interval_sec"] = meter.map({True: 0.5, False: 5.0})
    table["soundscape_id"] = table.source_path.where(meter).dropna().map(meter_id)
    require(table.loc[meter, "soundscape_id"].is_unique, "ambiguous Soundscape ID")
    table["duplicate_content"] = table.md5.duplicated(keep=False)
    table["home_label"] = table.source_path.str.contains("home", case=False)
    table["frames_dir"] = table.branch + "/frames/" + table.collection
    table["exif_path"] = table.branch + "/exif/" + table.video_id + "_exif.txt.gz"
    return table.sort_values(["branch", "collection", "source_path"])


if __name__ == "__main__":
    root = Path("data/hcmc")
    catalog(pd.read_csv(root / "video_manifest.csv")).to_csv(root / "catalog.csv", index=False)

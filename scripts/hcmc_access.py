"""Record Drive visibility and observed worker outcomes separately from GPS quality."""

import csv
import json
from collections import Counter

from hcmc_audit import ROOT, check, rows


def outcomes(records, sources, markers, log):
    errors = {}
    started = set()
    complete = set(markers)
    for line in log:
        fields = line.split(maxsplit=3)
        if len(fields) < 3:
            continue
        if fields[1] == "VIDEO":
            started.add(fields[3])
        elif fields[1] == "GAP":
            errors[fields[2]] = fields[3]
        elif fields[1] == "COMPLETE":
            complete.add(fields[2])
    check(not (errors.keys() - {r["drive_file_id"] for r in records}), "unknown failed video")
    for record in records:
        key = record["drive_file_id"]
        error = errors.get(key, "")
        if key in complete:
            status = "extracted"
        elif error:
            # A GAP can also mean an upload failure. Preserve the worker's evidence.
            status = (
                "download_failed"
                if "rclone" in error and "copyto" in error and "input/" in error
                else "worker_error"
            )
        elif key in started:
            status = "started_no_completion"
        else:
            status = "untested"
        yield {
            "source_path": record["source_path"],
            "drive_url": f"https://drive.google.com/file/d/{key}/view",
            "listed": key in sources,
            "worker_status": status,
            "last_error": error,
        }


def main():
    sources = {x["ID"] for x in json.loads((ROOT / "sources.json").read_text())}
    markers = {
        x["Path"].split("/")[1]
        for x in json.loads((ROOT / "drive.json").read_text())
        if x["Path"].endswith("/complete.json")
    }
    log = (ROOT / "worker.log").read_text().splitlines()
    check(any(" VIDEO " in line for line in log), "missing worker log")
    records = rows(ROOT.parent / "catalog.csv")
    table = list(outcomes(records, sources, markers, log))
    table.sort(
        key=lambda r: (r["listed"], not r["last_error"], r["worker_status"], r["source_path"])
    )
    with (ROOT / "video_access.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=table[0].keys())
        writer.writeheader()
        writer.writerows(table)
    print(Counter(r["worker_status"] for r in table))
    print(sum(not r["listed"] for r in table), "absent from source listing")


if __name__ == "__main__":
    main()

# HCMC extraction

The inventory lives in ignored data/hcmc/video_manifest.csv. The shared Drive
copy of catalog.csv
contains its seven source columns plus the output mapping. A new checkout can
reconstruct the source table by selecting the first seven columns. The pipeline
expects one unique Drive ID, video ID and base video ID per file. Regenerate
the output mapping with `python3 scripts/hcmc_layout.py` from the repo root.

## Two collections

See the output guide in the HCMC extraction folder on the shared Drive.
The bikecam branch calls 00_process_videos.py at five-second intervals.
The meter branch uses the original Soundscape EXIF export and GPS summaries
from revision d7f42e94a3713d0b84db0c493714fbe2edbc16f3. Keep raw exports separate by city.
Soundscape combines the two cities during analysis. Sample the meter twice a second using nearest source frames,
rounding ties up. FFmpeg presentation timestamps verify those selections.
The raw GPS packet check targets HERO13 GPS9 using the observed field order
and scaling. A discrepancy, including a lost timestamp, blocks that clip's
completion. Frames beyond GPS coverage retain empty positions.

## Worker

Build a private startup file with `bash scripts/hcmc_startup.sh PATH` from the
checkout root alongside the soundscape repository. Keep PATH outside version
control. It contains the manifest and the exact collection scripts, including
the local working versions of the city collector, parser, GPS index and join.
It contains no credentials. The worker expects Debian 13, four vCPUs, 16 GiB
RAM, a disposable 100 GiB balanced boot disk and a dedicated keyless service
account. Drive authorization comes from the attached service account with
Drive scope. It needs Viewer on Vietnam and Contributor only on the results
folder. No Google Cloud project roles are needed for this account.

Use us-central1, a 110-hour maximum lifetime with automatic deletion and an
auto-deleting boot disk. The startup script shuts down on completion or error.
Check the serial output for COMPLETE, GAP and FINISHED records. A stopped
instance can still have a billable disk. Delete the job instance and its boot
disk once stopped. Track elapsed billed time across attempts before any restart.

## Recovery

One local original at a time. Preserve the original Drive files. A successful
upload of the per-video metadata and artifacts precedes its completion marker.
A restart restores markers and tables from _checkpoints and skips completed
originals. On three consecutive errors or low space, inspect the errors and
remaining budget before resuming. Reuse the same code and output layout.
Check final reports against 417 bikecam and 280 soundscape sources. Confirm
all filenames and Drive hashes for the final output before revoking temporary
folder access and removing the job account.

## Audit before reporting counts

From the repo root, use the read-only inventory and local checkpoint copy
below. The named rclone remote needs read access to Vietnam and HCMC extraction.
List outputs before copying receipts so new receipts cannot enter the tally
without their files. Drive listings span time. If a file appears mid-listing,
refresh the snapshot and investigate any persistent mismatch.

```sh
mkdir -p data/hcmc/audit
rclone lsjson streetscope-vietnam: --drive-root-folder-id 1MPJWsktnledj9e2YrEwP_Lg8aFZJLzCb -R --files-only --hash --hash-type md5 --include '*.[mM][pP]4' > data/hcmc/audit/sources.json
rclone lsjson streetscope-vietnam: --drive-root-folder-id 1tt1JBVQvV7kyYEu80Q2K8mbcOOl6NlPc -R --files-only --hash --hash-type md5 --no-modtime --no-mimetype > data/hcmc/audit/drive.json
rclone copy streetscope-vietnam:_checkpoints data/hcmc/audit/receipts --drive-root-folder-id 1tt1JBVQvV7kyYEu80Q2K8mbcOOl6NlPc --checksum --transfers 6
python3 scripts/hcmc_audit.py
```

Report the snapshot time separately from the live log. Count only videos
with a completion marker and matching hashes. Check the source inventory,
frame schedule, both frame tables, GPS sample sequence and interpolated
positions. The audit uses the first GPS timestamp as the origin. It cannot
establish the camera's true clock offset or the visual content of a JPEG.
Investigate JPEGs outside receipts against the active video and GAP records.
At completion, require zero extra JPEGs and follow the final verification above.

### GPS issues

Each audit that completes the frame checks replaces `data/hcmc/audit/gps_issues.csv` with one row
per audited video with any missing position, invalid GPS sample or interval
over one second between samples. Rows are sorted by percentage of frames
missing coordinates. Use the Drive ID to distinguish videos with the same name.
The table reflects the last snapshot to complete the frame checks. A blank where a position
can be calculated stops the audit and identifies the frame.

The four frame counts sum to `missing`. A video without GPS samples contributes
to `no_samples_frames`. Otherwise a frame outside the recorded time range
contributes to `outside_frames`. Within coverage, an invalid fix at either
bracketing timestamp counts toward `invalid_fix_frames`. With valid fixes,
a span over 30 seconds counts toward `long_gap_frames`. The raw sample counts
and one-second gap count can flag a video even when every sampled image has
coordinates.

### Video access

After refreshing both Drive listings, capture worker events and run the
access report even if the GPS audit fails. Append events to preserve earlier
failures when the serial log rolls over. Repeated events are safe.

```sh
gcloud compute instances get-serial-port-output hcmc-extract-261222 --zone=us-central1-a --project=sawasdee-189716 --port=1 | grep -E 'bash"\): (COMPLETE|GAP |VIDEO |FINISHED|VERIFIED)' | sed 's/ .*bash"): / /' >> data/hcmc/audit/worker.log
python3 scripts/hcmc_access.py
```

In `video_access.csv`, filter for listed=False or a nonempty last_error.
A listing alone does not establish that a video opens. The worker downloads,
checks the source hash and extracts frames before recording completion.
A failed input transfer is labeled download_failed. Other failures retain
the worker error for review. A started video without a completion or error
may still be running. This report does not test playback in the Drive web UI.

In `gps_issues.csv`, clock_reversals counts backward steps in recorded sample
order. The audit checks coordinates in timestamp order, matching the GPS index.

The out_of_bounds column counts populated coordinates outside the broad
screen of 9–12° N and 105–108° E (strictly inside both intervals required).
These frames are included in located and excluded from missing. The audit
writes the issue table before failing this screen so all affected clips are
visible. Passing this screen cannot establish that a location is accurate.

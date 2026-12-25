from hcmc_access import outcomes


def test_access_distinguishes_visibility_download_and_processing():
    records = [dict(drive_file_id=k, source_path=k) for k in "abcde"]
    log = [
        "time GAP a rclone copyto source input/a",
        "time GAP b rclone copyto complete.json output/",
        "time VIDEO 3 c",
    ]
    table = list(outcomes(records, set("abcd"), {"d"}, log))
    assert [r["worker_status"] for r in table] == [
        "download_failed",
        "worker_error",
        "started_no_completion",
        "extracted",
        "untested",
    ]
    assert not table[-1]["listed"]
    assert table[0]["drive_url"].endswith("/a/view")
    assert table[1]["last_error"].endswith("output/")

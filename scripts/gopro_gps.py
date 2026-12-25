"""Read per-sample GPS fields from ExifTool's grouped GoPro dumps."""

from itertools import groupby

GPS_FIELDS = {
    "GPS Date Time": "gps_datetime",
    "GPS Latitude": "gps_latitude",
    "GPS Longitude": "gps_longitude",
    "GPS Altitude": "gps_altitude",
    "GPS Speed": "gps_speed",
    "GPS Speed 3D": "gps_speed_3d",
    "GPS Measure Mode": "gps_measure_mode",
    "GPSDOP": "gpsdop",
}


def _gps_field(line):
    group, _, tag_value = line.partition("]")
    tag, _, value = tag_value.partition(":")
    column = GPS_FIELDS.get(tag.strip())
    if group == "[GoPro" and column:
        return column, value.strip()
    return None


def parse_gps_timeseries(exif_content: str, video_id: str) -> list[dict]:
    """Keep each fix mode with its own sample, including the ends of telemetry packets."""
    rows = []
    fields = map(_gps_field, exif_content.splitlines())
    for is_gps, packet in groupby(fields, key=bool):
        if not is_gps:
            continue
        first, value = next(packet)
        if first not in ("gps_latitude", "gps_measure_mode"):
            continue
        sample = {first: value}
        for column, value in packet:
            if column == first:
                rows.append(sample)
                sample = {}
            sample[column] = value
        rows.append(sample)

    return [
        {"video_id": video_id, **{k: row.get(k) for k in GPS_FIELDS.values()}}
        for row in rows
        if row.get("gps_datetime") not in (None, "", "-")
    ]

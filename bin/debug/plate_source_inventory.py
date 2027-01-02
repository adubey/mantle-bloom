"""Inventory recent GPML feature metadata and published Merdith SM3 rows (#1191).

    python3 bin/debug/plate_source_inventory.py --data "$DATA" --out analysis/issue1191/plate-sources.json

Use the three local archives named in analysis/issue1191/plates.md. These are file records,
not resolved plate boundaries. No model runs or pyGPlates installation required.
"""

import argparse
import csv
import hashlib
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile


def valid_interval(element):
    times = element.findall("./{*}validTime//{*}timePosition")
    if len(times) != 2:
        raise ValueError("Expected a single GPML validity interval")
    limits = {"http://gplates.org/times/distantFuture": "-inf", "http://gplates.org/times/distantPast": "inf"}
    return [float(limits.get(t.text, t.text)) for t in times]


def inventory(stream):
    rows = {age: dict(zones=0, left=0, right=0, zone_age_present=0, rifts=0) for age in (0, 200)}
    for _, feature in ET.iterparse(stream):
        kind = feature.tag.split("}")[-1]
        if kind == "featureMember":
            feature.clear()
        if kind not in ("SubductionZone", "ContinentalRift"):
            continue
        start, end = valid_interval(feature)
        for age, row in rows.items():
            if not start >= age >= end:
                continue
            if kind == "ContinentalRift":
                row["rifts"] += 1
                continue
            row["zones"] += 1
            polarity = feature.findtext("./{*}subductionPolarity//{*}value")
            if polarity in ("Left", "Right"):
                row[polarity.lower()] += 1
            row["zone_age_present"] += int(feature.findtext("./{*}subductionZoneAge") is not None)
    return rows


def published_lengths(archive):
    rows = {age: {} for age in (0, 200)}
    for file, key in (("SM3a_SUB_stats.csv", "sub_length (km)"), ("SM3b_MOR_stats.csv", "MOR_length (km)")):
        with archive.open(file) as stream:
            for row in csv.DictReader(io.TextIOWrapper(stream, encoding="utf8")):
                age = float(row["time (Ma)"])
                if age in rows:
                    rows[age][key] = round(float(row[key]))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {}
    for name in ("Merdith.zip", "Muller.zip", "Stats_SM3.zip"):
        path = args.data / name
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        entry = result[name] = {"sha256": digest}
        with ZipFile(path) as archive:
            if name == "Stats_SM3.zip":
                entry["published_ma"] = published_lengths(archive)
            else:
                file, = [f for f in archive.namelist() if Path(f).name.startswith("250-0_plate_bound")]
                entry["file"] = file
                with archive.open(file) as stream:
                    entry["records_ma"] = inventory(stream)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()

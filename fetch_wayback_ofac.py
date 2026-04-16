"""Fetch historical OFAC SDN snapshots from Wayback Machine.

For every distinct content-digest snapshot of
``www.treasury.gov/ofac/downloads/sdn.xml`` on archive.org, download the
raw XML and save it to ``data/wayback/ofac_sdn/sdn_{timestamp}.xml``.

Goal: derive per-entity "first listed on OFAC" date by parsing every
snapshot and tracking earliest appearance of each uid.
"""
from __future__ import annotations
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "wayback" / "ofac_sdn"
OUT.mkdir(parents=True, exist_ok=True)

CDX = (
    "http://web.archive.org/cdx/search/cdx"
    "?url=www.treasury.gov/ofac/downloads/sdn.xml"
    "&output=json&filter=statuscode:200&collapse=digest"
    "&from=2014&to=2026"
)

print(f"Querying CDX for OFAC SDN history: {CDX}")
with urllib.request.urlopen(CDX, timeout=120) as resp:
    rows = json.loads(resp.read().decode("utf-8"))
header, *records = rows
print(f"  {len(records):,} distinct-digest snapshots since 2014")

# Columns: urlkey, timestamp, original, mimetype, statuscode, digest, length
for i, row in enumerate(records):
    ts = row[1]
    orig = row[2]
    target = OUT / f"sdn_{ts}.xml"
    if target.exists() and target.stat().st_size > 100_000:
        print(f"  [{i+1}/{len(records)}] [skip] sdn_{ts}.xml")
        continue
    url = f"https://web.archive.org/web/{ts}id_/{orig}"
    tmp = target.with_suffix(".xml.tmp")
    try:
        print(f"  [{i+1}/{len(records)}] [get ] sdn_{ts}.xml")
        with urllib.request.urlopen(url, timeout=300) as resp:
            data = resp.read()
        if len(data) < 100_000:
            print(f"         -> too small ({len(data)} bytes), skipping")
            continue
        tmp.write_bytes(data)
        tmp.rename(target)
        print(f"         -> {target.stat().st_size / 1024 / 1024:.1f} MB")
    except Exception as e:
        print(f"         -> error: {e}")
    # Be polite to archive.org
    time.sleep(1.5)

print(f"\nAll fetched. Snapshots in {OUT}")

"""Fetch public sanctions data from OpenSanctions.

OpenSanctions aggregates every major government sanctions list into a
single FollowTheMoney (FtM) JSON-lines feed, under a permissive license.
Each entity record carries:

    id        : OpenSanctions canonical entity ID (ground truth for ER)
    schema    : Person / Organization / LegalEntity / Vessel / ...
    caption   : display name
    properties: name, alias, birthDate, nationality, passportNumber, ...
    datasets  : list of source sanctions lists this entity appears on
    referents : original source-list IDs (ofac-xxxx, eu-fsf-xxx, ...)

We download three datasets:
  1. ``sanctions``   — aggregated collection across every sanctions list
  2. ``peps``        — politically exposed persons (adjacent use case)
  3. ``default``     — full OpenSanctions graph (sanctions + PEPs + crime)

Only ``sanctions`` is strictly required for the core analysis; the other
two are used to answer "which PEPs have been sanctioned?" questions.

Source: https://www.opensanctions.org/docs/bulk/
License: CC-BY 4.0 (attribution to OpenSanctions.org)
"""
from __future__ import annotations
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUB = ROOT / "data" / "public"
PUB.mkdir(parents=True, exist_ok=True)


def download(url: str, target: Path, min_size: int = 1024) -> None:
    if target.exists() and target.stat().st_size >= min_size:
        print(f"  [skip] {target.name} ({target.stat().st_size / 1024 / 1024:.1f} MB)")
        return
    tmp = target.with_suffix(target.suffix + ".tmp")
    print(f"  [get ] {target.name}")
    with urllib.request.urlopen(url, timeout=600) as resp:
        with tmp.open("wb") as f:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
    tmp.rename(target)
    print(f"         -> {target.stat().st_size / 1024 / 1024:.1f} MB")


DATASETS = [
    # name, filename, min-size-bytes
    ("sanctions", "sanctions.ftm.json", 10_000_000),
    ("peps",      "peps.ftm.json",      10_000_000),
    ("default",   "default.ftm.json",   50_000_000),
]

print("Fetching OpenSanctions bulk datasets (FtM JSON lines)")
for name, fname, min_size in DATASETS:
    url = f"https://data.opensanctions.org/datasets/latest/{name}/entities.ftm.json"
    download(url, PUB / fname, min_size=min_size)

print("\nAll fetched. Next: python extract_records.py")

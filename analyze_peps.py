"""Cross-reference sanctioned persons against OpenSanctions PEPs dataset.

Question: how many currently-sanctioned persons were already tracked as
politically-exposed persons before being sanctioned?

Approach:
  1. Load sanctioned persons (from records.parquet, schema=Person).
  2. Stream peps.ftm.json and collect every Person entity's os_id + which
     PEP datasets they appear on (Wikidata PEPs, EveryPolitician, World
     Bank debarred, etc.) and their positions.
  3. Join by os_id — OpenSanctions uses one canonical ID across datasets.
  4. Report: overlap count, share by sanctions list, top PEP datasets
     that act as leading indicators.

This answers: "if a compliance team PEP-screens aggressively, what
fraction of future sanctions do they flag in advance?"
"""
from __future__ import annotations
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import polars as pl

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
SANCTIONS = ROOT / "data" / "records.parquet"
PEPS = ROOT / "data" / "public" / "peps.ftm.json"
OUT = ROOT / "output"


def main() -> None:
    print("Loading sanctioned persons...")
    df = pl.read_parquet(SANCTIONS)
    persons = df.filter(pl.col("schema") == "Person")
    sanctioned_ids: set[str] = set(persons.get_column("os_id").to_list())
    print(f"  sanctioned persons: {len(sanctioned_ids):,}")

    # Streaming scan of the PEPs bulk file — we only care about
    # schema=Person entities and their datasets.
    print("\nScanning peps.ftm.json for Person entities...")
    pep_datasets: dict[str, set[str]] = {}  # os_id -> set of PEP datasets
    pep_positions: dict[str, list[str]] = {}  # os_id -> position names
    pep_countries: dict[str, list[str]] = {}  # os_id -> countries
    n_total = 0
    n_persons = 0
    with PEPS.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n_total += 1
            try:
                ent = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ent.get("schema") != "Person":
                continue
            n_persons += 1
            oid = ent.get("id") or ""
            if not oid:
                continue
            datasets = ent.get("datasets") or []
            pep_datasets[oid] = set(datasets)
            props = ent.get("properties") or {}
            positions = props.get("position") or []
            if positions:
                pep_positions[oid] = list(positions)[:5]
            countries = props.get("country") or props.get("nationality") or []
            if countries:
                pep_countries[oid] = list(countries)[:3]
    print(f"  entities scanned: {n_total:,}")
    print(f"  Person entities: {n_persons:,}")
    print(f"  with os_id: {len(pep_datasets):,}")

    # ---------- Intersection ----------
    sanctioned_peps = sanctioned_ids & set(pep_datasets.keys())
    print("\n" + "=" * 64)
    print("SANCTIONED PERSONS WHO ARE ALSO PEPs")
    print("=" * 64)
    print(f"  sanctioned persons:       {len(sanctioned_ids):>7,}")
    print(f"  ∩ PEPs (any PEP dataset): {len(sanctioned_peps):>7,}")
    if sanctioned_ids:
        pct = 100 * len(sanctioned_peps) / len(sanctioned_ids)
        print(f"  share of sanctioned persons flagged in PEPs: {pct:.1f}%")

    # ---------- Which PEP datasets are the best leading indicators? ----------
    print("\n" + "=" * 64)
    print("LEADING-INDICATOR PEP DATASETS")
    print("(counts = sanctioned persons discoverable via each PEP source)")
    print("=" * 64)
    leading: Counter = Counter()
    for oid in sanctioned_peps:
        for ds in pep_datasets[oid]:
            leading[ds] += 1
    for ds, n in leading.most_common(20):
        pct = 100 * n / len(sanctioned_peps) if sanctioned_peps else 0
        print(f"  {ds:<40} {n:>6,}  ({pct:5.1f}% of sanctioned PEPs)")

    # ---------- Which sanctions lists are best covered by PEP-screening? ----------
    print("\n" + "=" * 64)
    print("PEP-SCREENING COVERAGE PER SANCTIONS LIST")
    print("(what share of each list's persons are also PEPs?)")
    print("=" * 64)

    # Build per-list sanctioned-person sets
    list_to_persons: dict[str, set[str]] = defaultdict(set)
    for row in persons.iter_rows(named=True):
        for d in (row["datasets"] or "").split(";"):
            if d:
                list_to_persons[d].add(row["os_id"])

    coverage: list[tuple[str, int, int, float]] = []
    for ds, ids in list_to_persons.items():
        overlap = len(ids & set(pep_datasets.keys()))
        pct = 100 * overlap / len(ids) if ids else 0
        coverage.append((ds, len(ids), overlap, pct))
    coverage.sort(key=lambda t: -t[1])
    for ds, total, overlap, pct in coverage[:20]:
        print(f"  {ds:<28} {total:>6,} persons  {overlap:>6,} PEP-flagged ({pct:5.1f}%)")

    # ---------- Russia specifically — the 2022 test case ----------
    print("\n" + "=" * 64)
    print("RUSSIA SPECIFICALLY (post-2022 designations)")
    print("=" * 64)
    ru_lists = ["ua_nsdc_sanctions"]  # the biggest Russia-sanctioning list by volume
    for ds in ru_lists:
        ids = list_to_persons.get(ds, set())
        if not ids:
            continue
        overlap = ids & set(pep_datasets.keys())
        pct = 100 * len(overlap) / len(ids) if ids else 0
        print(f"  {ds}: {len(ids):,} persons, {len(overlap):,} PEP-flagged ({pct:.1f}%)")

    # ---------- Example sanctioned-PEPs ----------
    print("\n" + "=" * 64)
    print("SAMPLE SANCTIONED PEPs (first 12)")
    print("=" * 64)
    id_to_caption: dict[str, str] = dict(
        zip(persons.get_column("os_id").to_list(),
            persons.get_column("caption").to_list())
    )
    for oid in list(sanctioned_peps)[:12]:
        cap = id_to_caption.get(oid, "")
        pos = pep_positions.get(oid, [])
        ctry = pep_countries.get(oid, [])
        dss = pep_datasets.get(oid, set())
        print(f"  {cap[:45]:<45} | {','.join(ctry[:2]):<10} | ds={','.join(sorted(dss)[:3])}")
        if pos:
            print(f"    positions: {'; '.join(pos[:2])}")

    # ---------- Save ----------
    report = {
        "sanctioned_persons_total": len(sanctioned_ids),
        "sanctioned_persons_in_peps": len(sanctioned_peps),
        "sanctioned_peps_share_pct": round(100 * len(sanctioned_peps) / max(len(sanctioned_ids), 1), 2),
        "leading_indicator_datasets": dict(leading.most_common()),
        "per_list_pep_coverage": {
            ds: {"persons": total, "pep_flagged": overlap, "pct": round(pct, 2)}
            for ds, total, overlap, pct in coverage
        },
    }
    (OUT / "peps_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nWrote {OUT / 'peps_report.json'}")


if __name__ == "__main__":
    main()

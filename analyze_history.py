"""Compute OFAC SDN historical growth and first-listing dates.

Parses every Wayback snapshot in ``data/wayback/ofac_sdn/``, extracts
each SDN entry's stable ``<uid>`` plus name + type + programs, and
tracks the earliest timestamp each UID appears.

Findings we can derive:
  1. Year-over-year SDN growth.
  2. First-seen date per entity (useful for propagation analysis).
  3. Delisted entities — UIDs that appeared, then disappeared.
  4. Largest single-snapshot additions (sanctions "events").
  5. Time-to-listing for famous cases (Wagner, Putin, Hezbollah, Lazarus).
"""
from __future__ import annotations
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
WB = ROOT / "data" / "wayback" / "ofac_sdn"
OUT = ROOT / "output"

# OFAC SDN XML uses a default namespace; ET strips them if we handle it
NS = {"s": "http://tempuri.org/sdnList.xsd"}


def parse_snapshot(path: Path) -> dict[str, dict]:
    """Return {uid: {firstName, lastName, type, programs}} for one file."""
    entries: dict[str, dict] = {}
    try:
        tree = ET.parse(path)
    except ET.ParseError as e:
        return entries
    root = tree.getroot()
    # Namespace may be present or stripped depending on archive save
    ns_uri = root.tag.split("}")[0].strip("{") if "}" in root.tag else ""
    tag = lambda t: f"{{{ns_uri}}}{t}" if ns_uri else t
    for ent in root.findall(tag("sdnEntry")):
        uid_el = ent.find(tag("uid"))
        if uid_el is None or not uid_el.text:
            continue
        uid = uid_el.text.strip()
        first = ent.findtext(tag("firstName")) or ""
        last = ent.findtext(tag("lastName")) or ""
        ty = ent.findtext(tag("sdnType")) or ""
        programs: list[str] = []
        pl_el = ent.find(tag("programList"))
        if pl_el is not None:
            for p in pl_el.findall(tag("program")):
                if p.text:
                    programs.append(p.text.strip())
        entries[uid] = {
            "first": first.strip(),
            "last": last.strip(),
            "type": ty,
            "programs": programs,
        }
    return entries


def main() -> None:
    files = sorted(WB.glob("sdn_*.xml"))
    print(f"Parsing {len(files)} snapshots...")

    # Map each snapshot filename -> (datetime, set of uids, meta)
    snapshots: list[tuple[datetime, Path, dict[str, dict]]] = []
    for f in files:
        m = re.search(r"sdn_(\d{14})\.xml", f.name)
        if not m:
            continue
        dt = datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
        entries = parse_snapshot(f)
        if len(entries) < 100:
            # Partial / truncated archive
            print(f"  [warn] {f.name}: only {len(entries)} entries, skipping")
            continue
        snapshots.append((dt, f, entries))
        print(f"  {dt.date().isoformat()}  {f.name:<40} entries={len(entries):,}")

    snapshots.sort(key=lambda t: t[0])
    if not snapshots:
        print("No usable snapshots.")
        return

    # ---------- First-seen date per UID ----------
    print("\n" + "=" * 64)
    print("COMPUTING FIRST-LISTING DATES")
    print("=" * 64)
    first_seen: dict[str, datetime] = {}
    last_seen: dict[str, datetime] = {}
    last_meta: dict[str, dict] = {}
    for dt, _f, entries in snapshots:
        for uid, meta in entries.items():
            if uid not in first_seen:
                first_seen[uid] = dt
            last_seen[uid] = dt
            last_meta[uid] = meta
    print(f"  distinct UIDs ever seen: {len(first_seen):,}")

    # ---------- Growth by year ----------
    print("\n" + "=" * 64)
    print("OFAC SDN SIZE OVER TIME")
    print("=" * 64)
    print(f"  {'Snapshot date':<14} {'UIDs':>7}  {'delta':>7}")
    prev = 0
    by_year_n = {}
    for dt, _f, entries in snapshots:
        delta = len(entries) - prev
        print(f"  {dt.date().isoformat():<14} {len(entries):>7,}  {delta:+7,}")
        by_year_n[dt.date().isoformat()] = len(entries)
        prev = len(entries)

    # ---------- First-seen distribution by year ----------
    print("\n" + "=" * 64)
    print("NEW DESIGNATIONS PER YEAR (earliest seen in our snapshot window)")
    print("=" * 64)
    by_year: Counter = Counter()
    for uid, dt in first_seen.items():
        by_year[dt.year] += 1
    for y in sorted(by_year.keys()):
        n = by_year[y]
        bar = "#" * min(60, n // 200)
        print(f"  {y}  {n:>6,}  {bar}")

    # ---------- Delisted entities ----------
    # An entity is delisted if it was in some snapshot but not in the latest
    latest_dt, _latest_f, latest_entries = snapshots[-1]
    delisted = [uid for uid in last_seen if uid not in latest_entries]
    print("\n" + "=" * 64)
    print(f"DELISTED ENTITIES (ever on SDN but not in latest snapshot {latest_dt.date()})")
    print("=" * 64)
    print(f"  delisted UIDs: {len(delisted):,}")
    print(f"  share of all-time SDN: {100*len(delisted)/len(first_seen):.1f}%")

    # ---------- Growth by program ----------
    print("\n" + "=" * 64)
    print("NEW DESIGNATIONS BY PROGRAM (2020-latest)")
    print("=" * 64)
    program_counts: Counter = Counter()
    for uid, dt in first_seen.items():
        if dt.year < 2020:
            continue
        for p in last_meta.get(uid, {}).get("programs", []):
            program_counts[p] += 1
    for p, n in program_counts.most_common(25):
        print(f"  {p:<30} {n:>5,}")

    # ---------- Famous cases ----------
    print("\n" + "=" * 64)
    print("FIRST-SEEN DATE FOR FAMOUS ENTITIES")
    print("(searches by name substring in the latest snapshot)")
    print("=" * 64)
    queries = [
        "Putin",
        "Wagner",
        "Lukashenk",
        "Lazarus",
        "Hezbollah",
        "Kim Jong",
        "IRGC",
        "Hydra Market",
        "Tornado Cash",
    ]
    for q in queries:
        hits: list[tuple[str, dict, datetime]] = []
        for uid, meta in latest_entries.items():
            blob = (meta["first"] + " " + meta["last"]).lower()
            if q.lower() in blob:
                hits.append((uid, meta, first_seen.get(uid)))
        # Also check last_meta (catches delisted)
        for uid, meta in last_meta.items():
            if uid in latest_entries:
                continue
            blob = (meta["first"] + " " + meta["last"]).lower()
            if q.lower() in blob:
                hits.append((uid, meta, first_seen.get(uid)))
        print(f"  [{q}]")
        if not hits:
            print("    no matches")
        for uid, meta, dt in sorted(hits, key=lambda t: t[2] or datetime.min)[:6]:
            name = (meta["last"] + ", " + meta["first"]).strip(", ")[:60]
            progs = ",".join(meta["programs"][:3])
            delisted_flag = " [DELISTED]" if uid not in latest_entries else ""
            date_str = dt.date().isoformat() if dt else "?"
            print(f"    {date_str}  {name:<60} progs={progs}{delisted_flag}")

    # ---------- Save ----------
    report = {
        "snapshots_parsed": len(snapshots),
        "snapshot_span": {
            "first": snapshots[0][0].date().isoformat(),
            "last": snapshots[-1][0].date().isoformat(),
        },
        "distinct_uids_ever_seen": len(first_seen),
        "current_size": len(latest_entries),
        "delisted_count": len(delisted),
        "delisted_share_pct": round(100 * len(delisted) / len(first_seen), 2),
        "new_designations_per_year": dict(sorted(by_year.items())),
        "size_timeline": by_year_n,
        "program_counts_since_2020": dict(program_counts.most_common(40)),
    }
    (OUT / "history_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nWrote {OUT / 'history_report.json'}")


if __name__ == "__main__":
    main()

"""Extract every sanctions entity into a single parquet.

Reads the OpenSanctions FollowTheMoney JSON-lines bulk file and projects
every entity to a common schema:

    os_id        : OpenSanctions canonical entity ID (ground truth)
    schema       : Person / Organization / LegalEntity / Vessel / ...
    caption      : display name
    names        : semicolon-joined name + alias values
    birth_dates  : semicolon-joined birthDate values (ISO)
    nationalities: semicolon-joined nationality codes
    passports    : semicolon-joined passportNumber values
    programs     : semicolon-joined sanctions program identifiers
    datasets     : semicolon-joined OpenSanctions dataset IDs
                    (us_ofac_sdn, gb_hmt_sanctions, eu_fsf, un_sc_sanctions, ...)
    n_datasets   : count of source sanctions lists this entity appears on
    referents    : semicolon-joined original source-list IDs

One row per entity — OpenSanctions has already resolved cross-list
duplicates into a single canonical ID. This extract preserves that
ground truth so downstream analysis can measure (a) cross-list overlap
and (b) how well a naive ER pipeline reproduces it.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

import polars as pl

# Force UTF-8 stdout on Windows so Cyrillic / Arabic names in debug prints
# don't crash the script.
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
PUB = ROOT / "data" / "public"
OUT = ROOT / "data" / "records.parquet"

SRC = PUB / "sanctions.ftm.json"

# Sanctions-related OpenSanctions datasets — anything in here gets counted
# toward "appears on N sanctions lists". PEP datasets and crime datasets
# are excluded; they are adjacent but not sanctions per se.
# Actual sanctionable entities. Sanction / Address / Passport /
# Identification / Ownership / Directorship / UnknownLink are FtM
# secondary records (designation events, documents, relationships) that
# share the `datasets` tag but are not themselves sanctioned entities —
# counting them would double-count every person and blow up per-list
# numbers with metadata noise.
ENTITY_SCHEMAS = {
    "Person", "Organization", "Company", "LegalEntity",
    "Vessel", "Airplane", "CryptoWallet",
}


# Every dataset in OpenSanctions' `sanctions` collection is, by
# definition, a sanctions-related list. We take the empty set here as
# "accept all datasets"; filter happens downstream if needed.
SANCTIONS_SOURCES: set[str] = set()


def join_list(xs) -> str:
    if not xs:
        return ""
    return ";".join(str(x) for x in xs if x)


def main() -> None:
    if not SRC.exists():
        raise SystemExit(f"Missing {SRC}. Run fetch_public_data.py first.")

    rows: list[dict] = []
    n_total = 0
    n_sanctions = 0
    with SRC.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n_total += 1
            try:
                ent = json.loads(line)
            except json.JSONDecodeError:
                continue

            if (ent.get("schema") or "") not in ENTITY_SCHEMAS:
                continue
            datasets = ent.get("datasets") or []
            if SANCTIONS_SOURCES:
                sanctions_lists = [d for d in datasets if d in SANCTIONS_SOURCES]
            else:
                sanctions_lists = [d for d in datasets if d]
            if not sanctions_lists:
                continue
            n_sanctions += 1

            props = ent.get("properties") or {}
            names = (props.get("name") or []) + (props.get("alias") or [])
            # dedupe while preserving order
            seen = set()
            names_uniq = []
            for nm in names:
                key = nm.strip()
                if key and key not in seen:
                    seen.add(key)
                    names_uniq.append(key)

            rows.append({
                "os_id": ent.get("id") or "",
                "schema": ent.get("schema") or "",
                "caption": ent.get("caption") or "",
                "names": join_list(names_uniq),
                "n_names": len(names_uniq),
                "birth_dates": join_list(props.get("birthDate")),
                "nationalities": join_list(props.get("nationality")),
                "passports": join_list(props.get("passportNumber")),
                "programs": join_list(props.get("program")),
                "datasets": join_list(sorted(sanctions_lists)),
                "n_datasets": len(sanctions_lists),
                "referents": join_list(ent.get("referents")),
            })

    print(f"Total entities in sanctions.ftm.json: {n_total:,}")
    print(f"Entities touching at least one sanctions list: {n_sanctions:,}")
    print(f"Emitted rows: {len(rows):,}")

    schema = {
        "os_id": pl.Utf8, "schema": pl.Utf8, "caption": pl.Utf8,
        "names": pl.Utf8, "n_names": pl.Int32,
        "birth_dates": pl.Utf8, "nationalities": pl.Utf8,
        "passports": pl.Utf8, "programs": pl.Utf8,
        "datasets": pl.Utf8, "n_datasets": pl.Int32,
        "referents": pl.Utf8,
    }
    df = pl.DataFrame(rows, schema=schema)
    df.write_parquet(OUT)
    print(f"\nWrote {OUT.name} ({OUT.stat().st_size / 1024 / 1024:.1f} MB)")
    print("\nSchema distribution:")
    print(df.group_by("schema").len().sort("len", descending=True))
    print("\nPer-list entity counts:")
    explode = df.select(pl.col("datasets").str.split(";").alias("ds")).explode("ds")
    per_list = explode.group_by("ds").len().sort("len", descending=True)
    print(per_list)


if __name__ == "__main__":
    main()

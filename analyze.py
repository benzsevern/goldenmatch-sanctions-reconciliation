"""Cross-list sanctions reconciliation analysis.

OpenSanctions has already canonicalised entities across every public
sanctions list, so the analysis here does NOT need to do entity
resolution from scratch — the ``os_id`` column is the ground-truth
canonical identifier.

What we measure:
  1. How many canonical sanctioned entities exist across all free
     public sanctions lists?
  2. Per-list share of that universe (OFAC SDN, UK, EU, UN, ...).
  3. Pairwise overlap matrix — if your screening vendor only consumes
     OFAC, what fraction of EU or UN sanctioned entities do you miss?
  4. Distribution of ``n_datasets`` — how many lists does a typical
     sanctioned entity appear on?
  5. Most heavily-listed entities (the "everyone sanctions this person"
     set) — expected to be prominent state actors.
  6. Per-list unique entities — which list has the most entries that
     appear on NO other list?
  7. Schema breakdown — does each list focus on people, companies,
     vessels, or aircraft?
  8. Famous-case lookup — Putin, Lazarus Group, Wagner, etc., and which
     lists do and do not carry them.

Optional bonus (``--er`` flag): run naive fuzzy-name ER independently
and compare clusters to the OpenSanctions canonical IDs to measure
precision / recall.
"""
from __future__ import annotations
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import polars as pl

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
RECORDS = ROOT / "data" / "records.parquet"
OUT = ROOT / "output"
OUT.mkdir(parents=True, exist_ok=True)


LIST_LABELS = {
    "us_ofac_sdn":             "US OFAC SDN",
    "us_ofac_cons":            "US OFAC Consolidated",
    "us_trade_csl":            "US Trade CSL",
    "us_ddtc_debarred":        "US DDTC Debarred",
    "us_bis_denied":           "US BIS Denied",
    "us_cuba_sanctions":       "US Cuba Sanctions",
    "us_klepto_hr_visa":       "US Kleptocracy HR Visa",
    "us_dhs_uflpa":            "US DHS UFLPA",
    "us_dod_chinese_milcorps": "US DoD Chinese MilCorps",
    "us_nk_jointventures":     "US NK Joint Ventures",
    "us_state_terrorist_orgs": "US State FTOs",
    "us_state_terrorist_exclusion": "US State Terrorist Exclusion",
    "us_cbp_forced_labor":     "US CBP Forced Labor",
    "us_fincen_special_measures": "US FinCEN Special Measures",
    "us_special_leg":          "US Special Legislation",
    "gb_fcdo_sanctions":       "UK FCDO",
    "gb_hmt_invbans":          "UK HMT Invest Bans",
    "eu_fsf":                  "EU Financial Sanctions",
    "eu_travel_bans":          "EU Travel Bans",
    "eu_journal_sanctions":    "EU Journal",
    "eu_esma_saris":           "EU ESMA SARIS",
    "eu_sanctions_map":        "EU Sanctions Map",
    "un_sc_sanctions":         "UN Security Council",
    "un_1718_vessels":         "UN 1718 Vessels",
    "ca_dfatd_sema_sanctions": "Canada SEMA",
    "ca_listed_terrorists":    "Canada Listed Terrorists",
    "ca_named_research_orgs":  "Canada Named Research Orgs",
    "ca_facfoa":               "Canada FACFOA",
    "au_dfat_sanctions":       "Australia DFAT",
    "au_listed_terrorist_orgs": "Australia Terrorist Orgs",
    "ch_seco_sanctions":       "Switzerland SECO",
    "jp_mof_sanctions":        "Japan MOF",
    "jp_meti_eul":             "Japan METI EUL",
    "jp_meti_ru":              "Japan METI Russia",
    "ua_nsdc_sanctions":       "Ukraine NSDC",
    "ua_sfms_blacklist":       "Ukraine SFMS",
    "ru_mfa_sanctions":        "Russia MFA counter-sanctions",
    "tr_fcib":                 "Turkey FCIB",
    "tw_shtc":                 "Taiwan SHTC",
    "cn_sanctions":            "China Sanctions",
    "il_mod_crypto":           "Israel MoD Crypto",
    "il_mod_terrorists":       "Israel MoD Terrorists",
    "il_wmd_sanctions":        "Israel WMD",
    "fr_tresor_gels_avoir":    "France Trésor",
    "be_fod_sanctions":        "Belgium FOD",
    "mc_fund_freezes":         "Monaco Freezes",
    "nz_russia_sanctions":     "New Zealand Russia",
    "nz_designated_terrorists": "New Zealand Terrorists",
    "za_fic_sanctions":        "South Africa FIC",
    "kg_fiu_national":         "Kyrgyz FIU",
    "my_moha_sanctions":       "Malaysia MOHA",
    "sg_terrorists":           "Singapore Terrorists",
    "ar_repet":                "Argentina REPET",
    "pl_mswia_sanctions":      "Poland MSWIA",
    "pl_finanse_sanctions":    "Poland Finanse",
    "pk_proscribed_persons":   "Pakistan Proscribed",
    "iq_aml_list":             "Iraq AML",
    "ir_sanctions":            "Iran Sanctions",
    "ae_local_terrorists":     "UAE Local Terrorists",
    "qa_nctc_sanctions":       "Qatar NCTC",
    "jo_sanctions":            "Jordan Sanctions",
    "id_dttot":                "Indonesia DTTOT",
    "in_mha_banned":           "India MHA Banned",
    "np_mha_sanctions":        "Nepal MHA",
    "th_designated_person":    "Thailand Designated",
    "ph_amlc_sanctions":       "Philippines AMLC",
    "nl_terrorism_list":       "Netherlands Terrorism",
    "ee_international_sanctions": "Estonia Intl Sanctions",
    "lv_fiu_sanctions":        "Latvia FIU",
    "lv_magnitsky_list":       "Latvia Magnitsky",
    "lt_magnitsky_amendments": "Lithuania Magnitsky",
    "lt_fiu_freezes":          "Lithuania FIU",
    "at_nbter_sanctions":      "Austria NBTer",
    "bg_omnio_poi":            "Bulgaria Omnio",
    "cz_terrorists":           "Czech Terrorists",
    "cz_national_sanctions":   "Czech National",
    "md_terror_sanctions":     "Moldova Terror",
    "ro_onpcsb_sanctions":     "Romania ONPCSB",
    "ng_nigsac_sanctions":     "Nigeria NIGSAC",
    "ke_frc_sanctions":        "Kenya FRC",
    "ge_ot_list":              "Georgia OT",
    "az_fiu_sanctions":        "Azerbaijan FIU",
    "rs_apml_domestic":        "Serbia APML",
    "ie_unlawful_organizations": "Ireland Unlawful Orgs",
    "ps_local_freezing":       "Palestine Local",
}


def main() -> None:
    want_er = "--er" in sys.argv

    print("Loading records...")
    df = pl.read_parquet(RECORDS)
    print(f"  canonical sanctioned entities: {df.height:,}")

    # ---------- 1. Per-list coverage ----------
    print("\n" + "=" * 64)
    print("PER-LIST COVERAGE")
    print("=" * 64)
    exploded = df.select(["os_id", "datasets"]).with_columns(
        pl.col("datasets").str.split(";").alias("ds")
    ).explode("ds")
    per_list = exploded.group_by("ds").agg(pl.col("os_id").n_unique().alias("n")).sort("n", descending=True)
    per_list_rows = per_list.to_dicts()
    for row in per_list_rows:
        ds = row["ds"]
        n = row["n"]
        pct = 100 * n / df.height
        print(f"  {LIST_LABELS.get(ds, ds):<28} {n:>7,}  ({pct:5.1f}% of universe)")

    # ---------- 2. Multi-list distribution ----------
    print("\n" + "=" * 64)
    print("HOW MANY LISTS DOES A TYPICAL SANCTIONED ENTITY APPEAR ON?")
    print("=" * 64)
    dist = df.group_by("n_datasets").len().sort("n_datasets").to_dicts()
    total = df.height
    for row in dist:
        n_ds = row["n_datasets"]
        n = row["len"]
        pct = 100 * n / total
        print(f"  on {n_ds:>2} list(s): {n:>7,}  ({pct:5.1f}%)")

    only_one = int(df.filter(pl.col("n_datasets") == 1).height)
    only_one_pct = 100 * only_one / total
    two_plus = total - only_one
    two_plus_pct = 100 * two_plus / total
    print(f"\n  ENTITIES ON ONLY ONE LIST: {only_one:,} ({only_one_pct:.1f}%)")
    print(f"  ENTITIES ON TWO OR MORE:   {two_plus:,} ({two_plus_pct:.1f}%)")

    # ---------- 3. Pairwise overlap matrix ----------
    print("\n" + "=" * 64)
    print("PAIRWISE OVERLAP MATRIX (top 8 lists)")
    print("=" * 64)

    # Take top-8 lists by count for readability
    top_lists = [r["ds"] for r in per_list_rows[:8]]
    list_to_ids: dict[str, set[str]] = {ds: set() for ds in top_lists}
    for row in exploded.iter_rows(named=True):
        ds = row["ds"]
        if ds in list_to_ids:
            list_to_ids[ds].add(row["os_id"])

    header = "                     " + " ".join(f"{LIST_LABELS[d][:9]:>10}" for d in top_lists)
    print(header)
    for a in top_lists:
        row = f"  {LIST_LABELS[a][:19]:<20}"
        for b in top_lists:
            inter = len(list_to_ids[a] & list_to_ids[b])
            row += f" {inter:>10,}"
        print(row)

    # "If you only screen against X, what % of Y do you miss?"
    print("\nOne-way coverage — if a screening tool only uses LIST A, what")
    print("fraction of LIST B's entities go undetected?")
    print()
    pairs_to_show = [
        ("us_ofac_sdn", "eu_fsf"),
        ("us_ofac_sdn", "gb_fcdo_sanctions"),
        ("us_ofac_sdn", "un_sc_sanctions"),
        ("eu_fsf", "us_ofac_sdn"),
        ("gb_fcdo_sanctions", "us_ofac_sdn"),
        ("un_sc_sanctions", "us_ofac_sdn"),
    ]
    # Need full list sets, not just top-8
    full_list_to_ids: dict[str, set[str]] = defaultdict(set)
    for row in exploded.iter_rows(named=True):
        full_list_to_ids[row["ds"]].add(row["os_id"])
    for a, b in pairs_to_show:
        A = full_list_to_ids[a]
        B = full_list_to_ids[b]
        if not A or not B:
            continue
        missed = len(B - A)
        pct = 100 * missed / len(B)
        print(f"  only {LIST_LABELS[a]:<24} -> misses {missed:>6,} / {len(B):>6,} ({pct:5.1f}%) of {LIST_LABELS[b]}")

    # ---------- 4. Unique-to-each-list ----------
    print("\n" + "=" * 64)
    print("UNIQUE ENTITIES — on exactly ONE sanctions list")
    print("=" * 64)
    single = df.filter(pl.col("n_datasets") == 1).select("datasets", "os_id")
    unique_per_list = single.group_by("datasets").len().sort("len", descending=True)
    for row in unique_per_list.iter_rows(named=True):
        ds = row["datasets"]
        n = row["len"]
        total_for_list = len(full_list_to_ids.get(ds, set()))
        if total_for_list == 0:
            continue
        pct = 100 * n / total_for_list
        print(f"  {LIST_LABELS.get(ds, ds):<28} {n:>7,} unique ({pct:5.1f}% of its own list)")

    # ---------- 5. Most-listed entities ----------
    print("\n" + "=" * 64)
    print("MOST HEAVILY-LISTED ENTITIES (on the most sanctions lists)")
    print("=" * 64)
    top_listed = df.sort("n_datasets", descending=True).head(20)
    for row in top_listed.iter_rows(named=True):
        name = row["caption"]
        n = row["n_datasets"]
        schema = row["schema"]
        ds = row["datasets"]
        print(f"  [{n:>2} lists] {schema:<16} {name[:50]:<50}")
        lists = ds.split(";")
        print(f"    {', '.join(LIST_LABELS.get(d, d) for d in lists[:8])}{' ...' if len(lists) > 8 else ''}")

    # ---------- 6. Schema breakdown by list ----------
    print("\n" + "=" * 64)
    print("SCHEMA BREAKDOWN BY LIST (top 8)")
    print("=" * 64)
    for ds in top_lists:
        subset = df.filter(pl.col("datasets").str.contains(ds, literal=True))
        schema_counts = subset.group_by("schema").len().sort("len", descending=True)
        label = LIST_LABELS[ds]
        parts = [f"{row['schema']}={row['len']:,}" for row in schema_counts.iter_rows(named=True)][:4]
        print(f"  {label:<28} {'  '.join(parts)}")

    # ---------- 7. Famous-case lookup ----------
    print("\n" + "=" * 64)
    print("FAMOUS CASE LOOKUP")
    print("=" * 64)
    famous_queries = [
        ("Vladimir Putin",      "Putin"),
        ("Kim Jong Un",         "Kim Jong"),
        ("Aleksandr Lukashenko","Lukashen"),
        ("Wagner Group",        "Wagner"),
        ("Lazarus Group",       "Lazarus"),
        ("Hezbollah",           "Hezbollah"),
        ("Islamic State",       "Islamic State"),
        ("Taliban",             "Taliban"),
    ]
    famous_hits: list[dict] = []
    for label, query in famous_queries:
        hits = df.filter(pl.col("caption").str.contains(query, literal=False))
        if hits.is_empty():
            print(f"  [{label}] query='{query}' -> NO MATCH")
            continue
        best = hits.sort("n_datasets", descending=True).head(1).to_dicts()[0]
        n = best["n_datasets"]
        caption = best["caption"]
        lists = best["datasets"].split(";")
        print(f"  [{label}] '{caption}' -> on {n} lists:")
        print(f"    {', '.join(LIST_LABELS.get(d, d) for d in lists[:10])}")
        famous_hits.append({
            "query_label": label,
            "query": query,
            "caption": caption,
            "os_id": best["os_id"],
            "n_datasets": n,
            "datasets": lists,
            "schema": best["schema"],
        })

    # ---------- Save report ----------
    print("\nWriting report.json...")
    overlap_full: dict[str, dict[str, int]] = {}
    for a, b in combinations(top_lists, 2):
        overlap_full.setdefault(LIST_LABELS[a], {})[LIST_LABELS[b]] = len(full_list_to_ids[a] & full_list_to_ids[b])
        overlap_full.setdefault(LIST_LABELS[b], {})[LIST_LABELS[a]] = len(full_list_to_ids[a] & full_list_to_ids[b])

    report = {
        "total_canonical_entities": int(df.height),
        "per_list_coverage": {LIST_LABELS.get(r["ds"], r["ds"]): r["n"] for r in per_list_rows},
        "per_list_source_ids": {LIST_LABELS.get(r["ds"], r["ds"]): r["ds"] for r in per_list_rows},
        "multi_list_distribution": {str(r["n_datasets"]): r["len"] for r in dist},
        "only_one_list": only_one,
        "only_one_pct": round(only_one_pct, 2),
        "two_or_more_lists": two_plus,
        "two_or_more_pct": round(two_plus_pct, 2),
        "pairwise_overlap_top8": overlap_full,
        "schema_distribution": {
            r["schema"]: r["len"]
            for r in df.group_by("schema").len().sort("len", descending=True).to_dicts()
        },
        "famous_cases": famous_hits,
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"  wrote {OUT / 'report.json'}")

    (OUT / "famous_cases.json").write_text(json.dumps(famous_hits, indent=2), encoding="utf-8")
    print(f"  wrote {OUT / 'famous_cases.json'}")

    (OUT / "top_listed.json").write_text(
        top_listed.write_json(), encoding="utf-8"
    )
    print(f"  wrote {OUT / 'top_listed.json'}")

    # ---------- Optional: naive ER comparison ----------
    if want_er:
        print("\n" + "=" * 64)
        print("NAIVE ER vs OPENSANCTIONS GROUND TRUTH")
        print("=" * 64)
        run_naive_er(df)


def normalise_name(s: str) -> str:
    import re, unicodedata
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def run_naive_er(df: pl.DataFrame) -> None:
    """Pretend we have each list as a separate dataset (via referents) and
    run naive first-surname blocking + full-name fuzzy match across them,
    then compare our clusters to the OpenSanctions canonical IDs.

    This answers: "how much work does OpenSanctions' ER actually save?"
    """
    # Take People only; smaller and the natural ER target
    persons = df.filter(pl.col("schema") == "Person")
    print(f"  persons in universe: {persons.height:,}")

    # Build (normalised-name, os_id) pairs — every (name, alias) row becomes
    # its own pseudo-record as if it came from a separate source list.
    records: list[tuple[str, str, str]] = []  # (normalised, raw_name, os_id)
    for row in persons.iter_rows(named=True):
        for nm in (row["names"] or "").split(";"):
            nm = nm.strip()
            if not nm:
                continue
            records.append((normalise_name(nm), nm, row["os_id"]))
    print(f"  name records: {len(records):,}")

    # Block by first token of normalised name
    buckets: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for norm, raw, oid in records:
        toks = norm.split()
        if not toks:
            continue
        # first 3 chars of first token — generic blocking key
        buckets[toks[0][:3]].append((norm, raw, oid))
    print(f"  blocks: {len(buckets):,}  max size: {max(len(b) for b in buckets.values()):,}")

    # Union-find across name records with simple exact-normalised match
    # (same normalised name across different os_ids => candidate cluster)
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Within each block, any pair with identical normalised name unions
    # their os_ids. This is the "lowest-bar" ER pass.
    for block in buckets.values():
        by_norm: dict[str, list[str]] = defaultdict(list)
        for norm, _raw, oid in block:
            by_norm[norm].append(oid)
        for oids in by_norm.values():
            if len(oids) < 2:
                continue
            head = oids[0]
            parent.setdefault(head, head)
            for o in oids[1:]:
                parent.setdefault(o, o)
                union(head, o)

    # Compact
    for x in list(parent.keys()):
        parent[x] = find(x)
    naive_clusters: dict[str, set[str]] = defaultdict(set)
    for oid, root in parent.items():
        naive_clusters[root].add(oid)
    merged_clusters = sum(1 for s in naive_clusters.values() if len(s) > 1)
    merged_os_ids = sum(len(s) for s in naive_clusters.values() if len(s) > 1)
    print(f"  naive clusters with >=2 OS IDs: {merged_clusters:,}")
    print(f"  OS IDs pulled into naive clusters: {merged_os_ids:,}")
    print(f"  (each such cluster is a FALSE POSITIVE by OpenSanctions' ground truth)")


if __name__ == "__main__":
    main()

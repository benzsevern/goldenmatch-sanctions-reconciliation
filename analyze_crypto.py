"""Cross-reference sanctioned crypto wallets against the 13M blockchain
attribution dataset from the wallet-attribution demo.

Two questions:
  1. How many of the 2,461 publicly-sanctioned crypto addresses appear
     in the broader on-chain attribution graph at all (i.e., were already
     known to be controlled by something before being sanctioned)?
  2. Among those, what kind of prior attribution exists — exchange,
     ransomware cluster, DPRK-linked, mixer, gambling, etc.?

Answer quantifies: "does sanctioning a wallet reveal new information,
or confirm what chain analytics already knew?"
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
WALLET_REPO = Path("D:/show_case/wallet-attribution-demo")
OUT = ROOT / "output"


def main() -> None:
    print("Loading sanctioned crypto wallets from the sanctions parquet...")
    df = pl.read_parquet(ROOT / "data" / "records.parquet")
    cw = df.filter(pl.col("schema") == "CryptoWallet")
    print(f"  sanctioned crypto wallets (entities): {cw.height:,}")

    # The caption of a CryptoWallet entity in OpenSanctions IS the address.
    sanctioned_addrs_by_list: dict[str, set[str]] = defaultdict(set)
    all_sanctioned_addrs: set[str] = set()
    caption_to_lists: dict[str, list[str]] = {}
    for row in cw.iter_rows(named=True):
        addr = (row["caption"] or "").strip()
        if not addr:
            continue
        all_sanctioned_addrs.add(addr)
        lists = [d for d in (row["datasets"] or "").split(";") if d]
        caption_to_lists[addr] = lists
        for d in lists:
            sanctioned_addrs_by_list[d].add(addr)
    print(f"  distinct sanctioned addresses: {len(all_sanctioned_addrs):,}")

    # ---------- Load wallet-attribution dataset ----------
    # The big staged/ parquet has attribution labels for 13M+ wallets.
    # Check what's available.
    print("\nLocating wallet-attribution data sources...")
    candidates = [
        WALLET_REPO / "data" / "exchange_tags.csv",
        WALLET_REPO / "data" / "ofac_crypto.csv",
        WALLET_REPO / "data" / "onchain_clusters.csv",
    ]
    for p in candidates:
        if p.exists():
            print(f"  found: {p.name} ({p.stat().st_size / 1024:.1f} KB)")

    # Also look for larger staged parquets
    staged = WALLET_REPO / "staged_15m"
    if staged.exists():
        for f in staged.iterdir():
            print(f"  staged_15m: {f.name} ({f.stat().st_size / 1024 / 1024:.1f} MB)")

    # Try the 15M golden wallets CSV
    golden = WALLET_REPO / "output_15m" / "golden_wallets.csv"
    if not golden.exists():
        golden = WALLET_REPO / "output_real" / "golden_wallets.csv"
    if not golden.exists():
        # Find any CSV/parquet with attribution
        print("  golden_wallets.csv not found; searching outputs...")
        for root in [WALLET_REPO / "output_15m", WALLET_REPO / "output_400k", WALLET_REPO / "output_real"]:
            if root.exists():
                for f in root.iterdir():
                    print(f"    {root.name}/{f.name}")

    # ---------- Load the attribution universe ----------
    # Strategy: read exchange_tags.csv + onchain_clusters.csv + any staged
    # attribution parquet and union the address column.
    known_addrs: set[str] = set()
    known_labels: dict[str, list[str]] = defaultdict(list)

    # Canonicalise 0x-prefixed Ethereum addresses to lowercase without
    # 0x prefix. Non-Ethereum addresses (Tron T..., Bitcoin 1.../bc1...,
    # Solana base58) are kept as-is.
    def norm(a: str) -> str:
        a = (a or "").strip()
        if a.startswith("0x") or a.startswith("0X"):
            return a[2:].lower()
        return a

    # Canonicalise the sanctioned set the same way before comparison.
    all_sanctioned_norm = {norm(a): a for a in all_sanctioned_addrs}
    print(f"  normalised sanctioned addresses: {len(all_sanctioned_norm):,}")

    # Load the staged_15m label files — but EXCLUDE the sanctions-derived
    # sources (01_ofac.csv, 10_il_mod.csv). Including them makes "prior
    # attribution" tautological: every OFAC-sanctioned address has an
    # OFAC label by construction.
    EXCLUDE = {"01_ofac.csv", "10_il_mod.csv"}

    staged_dir = WALLET_REPO / "data" / "staged_15m"
    if staged_dir.exists():
        # Read each CSV with address_raw + source + label + entity_name
        for f in sorted(staged_dir.glob("*.csv")):
            if f.name in EXCLUDE:
                print(f"  skipping {f.name} (sanctions-derived, tautological)")
                continue
            try:
                # Some files are multi-gigabyte; read lazily and scan
                sub = pl.read_csv(f, has_header=True, infer_schema_length=1000)
            except Exception as e:
                print(f"  {f.name}: skip ({e})")
                continue
            cols = sub.columns
            ac = "address_norm" if "address_norm" in cols else (
                "address_raw" if "address_raw" in cols else next(
                    (c for c in ("address", "wallet", "addr") if c in cols), None
                ))
            if ac is None:
                print(f"  {f.name}: no address column ({cols[:4]})")
                continue
            # Use address_raw when present (preserves chain prefix for
            # non-Ethereum sources), else address_norm.
            read_col = "address_raw" if "address_raw" in cols else ac
            label_cols = [c for c in ("label", "entity_name", "source", "tag") if c in cols]
            print(f"  loading {f.name} (addr={read_col}, labels={label_cols}, rows={sub.height:,})")
            for row in sub.iter_rows(named=True):
                a = str(row.get(read_col) or "").strip()
                if not a:
                    continue
                n = norm(a)
                known_addrs.add(n)
                for lc in label_cols:
                    v = str(row.get(lc) or "").strip()
                    if v:
                        known_labels[n].append(f"{lc}:{v}")

    # Also filter out any label that itself references OFAC / IL-MoD.
    # Etherscan tags often carry "ofac-sanctions-lists" as a label — we
    # don't want that counting as "prior external attribution" either.
    tautological_markers = ("ofac", "il-mod", "il_mod", "sanctioned", "sanctions")

    def is_tautological(lab: str) -> bool:
        low = lab.lower()
        return any(m in low for m in tautological_markers)

    # Also the smaller /data CSVs (exchange_tags, onchain_clusters) as extras
    for csv_path in (WALLET_REPO / "data" / "exchange_tags.csv",
                     WALLET_REPO / "data" / "onchain_clusters.csv"):
        if not csv_path.exists():
            continue
        try:
            sub = pl.read_csv(csv_path)
        except Exception as e:
            print(f"  {csv_path.name}: load error {e}")
            continue
        ac = next((c for c in ("address_raw", "address", "wallet") if c in sub.columns), None)
        if ac is None:
            continue
        label_cols = [c for c in ("exchange", "label", "entity_name", "source") if c in sub.columns]
        for row in sub.iter_rows(named=True):
            a = norm(str(row.get(ac) or ""))
            if not a:
                continue
            known_addrs.add(a)
            for lc in label_cols:
                v = str(row.get(lc) or "").strip()
                if v:
                    known_labels[a].append(f"{csv_path.stem}:{lc}:{v}")

    print(f"\nTotal distinct attributed wallets in public dataset: {len(known_addrs):,}")

    # ---------- Intersection ----------
    # Compare normalised forms; map back to original addresses for display.
    overlap_norm = set(all_sanctioned_norm.keys()) & known_addrs
    overlap = {all_sanctioned_norm[n] for n in overlap_norm}
    print("\n" + "=" * 64)
    print("SANCTIONED WALLET OVERLAP WITH PUBLIC ATTRIBUTION GRAPH")
    print("=" * 64)
    print(f"  sanctioned wallets:                   {len(all_sanctioned_addrs):>7,}")
    print(f"  publicly-attributed wallets in graph: {len(known_addrs):>7,}")
    print(f"  intersection (known before sanctioned): {len(overlap):>5,}")
    if all_sanctioned_addrs:
        pct = 100 * len(overlap) / len(all_sanctioned_addrs)
        print(f"  share of sanctioned wallets that were already publicly attributed: {pct:.1f}%")

    # ---------- Per-list breakdown ----------
    print("\n" + "=" * 64)
    print("PER-LIST OVERLAP (sanctioned wallets with prior public attribution)")
    print("=" * 64)
    for ds, addrs in sorted(sanctioned_addrs_by_list.items(), key=lambda t: -len(t[1])):
        norm_set = {norm(a) for a in addrs}
        over = norm_set & known_addrs
        pct = 100 * len(over) / len(addrs) if addrs else 0
        print(f"  {ds:<30} {len(addrs):>5,} sanctioned  {len(over):>5,} already attributed ({pct:5.1f}%)")

    # ---------- Label breakdown ----------
    # Strip tautological labels from the overlap set
    non_tautological: dict[str, list[str]] = {}
    for n_addr in overlap_norm:
        labs = [lab for lab in known_labels.get(n_addr, []) if not is_tautological(lab)]
        if labs:
            non_tautological[n_addr] = labs

    real_overlap_count = len(non_tautological)
    print(f"\n  after stripping sanctions-derived labels: {real_overlap_count:,} wallets had")
    print(f"    prior non-sanctions attribution out of {len(all_sanctioned_norm):,} sanctioned")
    if all_sanctioned_norm:
        real_pct = 100 * real_overlap_count / len(all_sanctioned_norm)
        print(f"    = {real_pct:.1f}% prior external attribution rate")

    label_counts: Counter = Counter()
    source_counts: Counter = Counter()
    for n_addr, labs in non_tautological.items():
        for lab in labs:
            label_counts[lab] += 1
            # Extract source prefix (before first colon)
            src = lab.split(":", 1)[0]
            source_counts[src] += 1
    print("\n" + "=" * 64)
    print("PRIOR-ATTRIBUTION LABELS (for sanctioned wallets that were already known)")
    print("=" * 64)
    for lab, n in label_counts.most_common(25):
        print(f"  {lab[:70]:<70} {n:>5,}")

    print("\nAttribution source breakdown:")
    for src, n in source_counts.most_common():
        print(f"  {src:<30} {n:>5,}")

    # ---------- Save ----------
    report = {
        "sanctioned_wallets_total": len(all_sanctioned_addrs),
        "public_attribution_universe": len(known_addrs),
        "sanctioned_with_any_overlap": len(overlap),
        "sanctioned_with_non_sanctions_attribution": real_overlap_count,
        "prior_external_attribution_share_pct": round(100 * real_overlap_count / max(len(all_sanctioned_norm), 1), 2),
        "per_list_overlap": {
            ds: {
                "sanctioned": len(addrs),
                "attributed": len(addrs & known_addrs),
                "pct": round(100 * len(addrs & known_addrs) / max(len(addrs), 1), 2),
            }
            for ds, addrs in sanctioned_addrs_by_list.items()
        },
        "prior_attribution_labels": dict(label_counts.most_common(50)),
        "samples": [
            {"address": a, "labels": known_labels[a][:5], "lists": caption_to_lists.get(a, [])}
            for a in list(overlap)[:20]
        ],
    }
    (OUT / "crypto_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nWrote {OUT / 'crypto_report.json'}")


if __name__ == "__main__":
    main()

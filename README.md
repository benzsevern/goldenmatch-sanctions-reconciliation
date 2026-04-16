# Sanctions List Reconciliation Demo

Cross-list entity-overlap analysis on every public government sanctions
list in the world.

This repo pulls the OpenSanctions `sanctions` collection — a unified
FollowTheMoney feed that aggregates **85 distinct public sanctions
lists** across 50+ jurisdictions — and asks the questions a compliance
team should have an answer to:

- How many canonical sanctioned entities exist across every free public
  list combined?
- If your screening vendor only consumes OFAC SDN, what fraction of the
  world's sanctioned entities do you actually see?
- Which lists are the largest, and which overlap with whom?
- Which entities appear on the most lists (the "global consensus")?
- Which lists are structurally isolated from the others?

OpenSanctions has already done the hard entity-resolution work, so the
`os_id` column in the extracted parquet is ground-truth canonical —
this repo is about **coverage analysis**, not ER-from-scratch.

Companion repo to [goldenmatch-vuln-attribution](https://github.com/benzsevern/goldenmatch-vuln-attribution)
and [goldenmatch-wallet-attribution](https://github.com/benzsevern/goldenmatch-wallet-attribution)
that ran the same pipeline shape on OSS-vulnerability and blockchain
data.

## Headline findings

| Metric | Value |
|---|---|
| Distinct public sanctions lists represented | **85** |
| Canonical sanctioned entities (persons + orgs + vessels + airplanes + crypto wallets) | **72,326** |
| Entities on exactly **one** sanctions list | **46,219 (63.9%)** |
| Big-3 Western (OFAC SDN + UK FCDO + EU FSF) coverage | 24,005 (33.2%) |
| Big-7 Western (+ CA, AU, JP, CH) coverage | 25,686 (35.5%) |
| Russia counter-sanctions list overlap with Western lists | **0 entities** |
| Most-listed single entity | Al-Qa'ida (32 sanctions lists) |

### 1. Most sanctioned entities live on exactly one list

**46,219 of 72,326 entities (63.9%)** appear on **only one** public
sanctions list. If your screening vendor consumes a single list — even
a big one — you are seeing a minority of the full sanctioned universe.

| List | Entities | Share of universe |
|---|---:|---:|
| US Trade Consolidated Screening List | 23,641 | 32.7% |
| Ukraine NSDC | 22,458 | 31.1% |
| US OFAC SDN | 19,467 | 26.9% |
| Taiwan SHTC | 10,016 | 13.8% |
| UK FCDO | 6,670 | 9.2% |
| Switzerland SECO | 6,527 | 9.0% |
| Iraq AML | 6,268 | 8.7% |
| France Trésor | 5,950 | 8.2% |
| Belgium FOD | 5,938 | 8.2% |
| Monaco Freezes | 5,912 | 8.2% |

### 2. OFAC SDN alone misses ~46% of European sanctioned entities

| Using only... | Misses this much of... |
|---|---:|
| US OFAC SDN | 46.7% of EU Financial Sanctions |
| US OFAC SDN | 46.1% of UK FCDO |
| US OFAC SDN | 18.3% of UN Security Council |
| EU Financial Sanctions | 84.2% of US OFAC SDN |
| UK FCDO | 81.5% of US OFAC SDN |
| UN Security Council | 95.8% of US OFAC SDN |

The asymmetry reflects the OFAC-heavy weight of the US: OFAC is much
larger than any EU or UK list in raw count, so "US-plus" coverage is
natural for US-based vendors. But a compliance team that ships globally
cannot treat OFAC as a superset.

### 3. "Global consensus" sanctions are almost entirely Islamist terror groups

The entities on the most sanctions lists (the intersection of every
major regime's screen) are, in order: **Al-Qa'ida (32 lists),
AQ-in-the-Maghreb (29), Abu Sayyaf (29), Lashkar-e-Tayyiba (28),
Al-Qaida in Iraq (28), Jaish-e-Mohammed (27), Harakat-ul-Jihad-Islami
(27), AQ-in-the-Arabian-Peninsula (27).**

By contrast, high-profile Russia-related entities sit in the 14–16
list range:

| Entity | Lists |
|---|---:|
| Al-Qa'ida | **32** |
| Lukashenko | 16 |
| PMC Wagner | 16 |
| Putin | 14 |
| Lazarus Group (DPRK cyber) | 5 |

Putin, Lukashenko, and PMC Wagner are **not on the UN Security Council
sanctions list.** Security Council sanctions require consensus among
permanent members; Russia has one.

### 4. Russia maintains its own counter-sanctions list — with zero overlap

The `ru_mfa_sanctions` dataset lists **2,163 entities** (mostly Western
politicians, officials, and organizations). **None of them appear on
any Western sanctions list.** The two sanctions regimes target
completely disjoint sets of people.

### 5. Crypto-wallet sanctions are controlled by Israel and the US

| List | Crypto wallets |
|---:|---:|
| Israel MoD Crypto | 1,642 |
| US OFAC SDN | 787 |
| Japan MOF | 26 |
| France Trésor | 6 |

Total public crypto-wallet sanctions: **2,461 addresses**, concentrated
almost entirely in two jurisdictions. EU, UK, and most other regimes do
not publicly designate crypto wallet addresses — likely a policy choice
about how to propagate an always-online, always-reassignable identifier.

### 6. Iraq AML is structurally isolated

Iraq's AML list carries **6,268 entities**, of which just **38**
overlap with any Western sanctions list. Either Iraq is tracking a
parallel regulatory universe or no one else bothers to consume it.

## How it works

1. **Fetch** — three OpenSanctions bulk datasets
   (`fetch_public_data.py`): `sanctions` (318 MB, the core dataset),
   `peps` (832 MB, politically-exposed persons), `default` (2.5 GB,
   full graph including crime and open data). Only `sanctions` is
   required for the core analysis.
2. **Extract** — project every FtM entity to a common schema filtered
   to actual sanctionable entities (`extract_records.py`): Person,
   Organization, Company, LegalEntity, Vessel, Airplane, CryptoWallet.
   Secondary FtM records — Sanction designation events, Address,
   Passport, Ownership, etc. — are filtered out to avoid double-count.
3. **Analyze** — per-list coverage, pairwise overlap, unique-to-each
   counts, most-listed entities, schema breakdown, famous-case lookup
   (`analyze.py`).

At 72k entities the analysis fits easily in pure-Python memory on a
laptop. No blocking / fuzzy matching is needed — OpenSanctions already
resolved cross-list duplicates via their `os_id`.

## Run it

Requires Python 3.12, ~8 GB RAM, ~5 GB free disk (most of which is
the optional PEPs + default downloads).

```powershell
# 1. Install
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Fetch datasets (~3.5 GB total; only sanctions.ftm.json
#    is strictly required — you can skip peps/default if disk-bound)
.\.venv\Scripts\python.exe fetch_public_data.py

# 3. Extract to single parquet (~30 sec)
.\.venv\Scripts\python.exe extract_records.py

# 4. Run coverage + overlap analysis
.\.venv\Scripts\python.exe analyze.py
```

Outputs land in `output/`.

## Scripts

| File | Purpose |
|---|---|
| `fetch_public_data.py` | Download 3 OpenSanctions FtM datasets |
| `extract_records.py` | Filter + project to 12-col schema → `data/records.parquet` |
| `analyze.py` | Per-list + overlap + most-listed + famous-case analysis |

## Data source

| Source | What it covers | License |
|---|---|---|
| [OpenSanctions](https://www.opensanctions.org) `sanctions` collection | 85 public sanctions lists across 50+ jurisdictions, already canonicalised into a unified entity graph | CC-BY 4.0 |

OpenSanctions is a permissively-licensed public data project. The
`sanctions` collection is rebuilt daily; this analysis used the snapshot
dated 2026-04-16.

## Honest limitations

- **OpenSanctions is the ground-truth assumption.** The `os_id`
  canonical-entity resolution is OpenSanctions', not ours. If
  OpenSanctions mis-merges two entities or splits one, our analysis
  inherits that error. In practice their ER is very high quality and
  audit-traced; this is still worth stating.
- **"On N lists" = raw dataset-tag count.** It does not distinguish
  between a list adding a person as a primary designation vs.
  propagating a listing from another source. A country that mechanically
  mirrors UN designations counts the same as one that independently
  investigates.
- **Datasets vary in update cadence.** Some lists are updated daily; a
  few are updated yearly. Comparing counts across lists implicitly
  assumes they're all current to the same week, which they aren't.
  OpenSanctions handles the propagation but stale data is still stale.
- **OFAC publishes secondary sanctions rules** (SSI, "Part 50",
  correspondent-account rules) that apply to entities not on any
  formal designation list. This repo only analyses formal designation
  lists.
- **PEPs are excluded.** Politically-exposed persons are adjacent to
  sanctions and in the `peps.ftm.json` bulk download, but "PEP ≠
  sanctioned." This analysis is strictly about formally designated
  sanctioned entities.
- **"Most heavily listed" tracks public designations only.** A
  privately-traded entity on OFAC's internal interdict list wouldn't
  appear.
- **No version-history.** "Was this entity sanctioned in 2020?"
  requires OpenSanctions' historical dataset, which is paid.

## License

MIT. OpenSanctions data is CC-BY 4.0 — attribution to
[OpenSanctions.org](https://www.opensanctions.org) is required when
redistributing the raw data.

## Related

- [GoldenMatch](https://github.com/benzsevern/goldenmatch) — entity
  resolution library used as the conceptual base
- [goldenmatch-vuln-attribution](https://github.com/benzsevern/goldenmatch-vuln-attribution) —
  companion repo, same pattern on OSS vulnerability databases (869k
  rows, 608k canonical vulns)
- [goldenmatch-wallet-attribution](https://github.com/benzsevern/goldenmatch-wallet-attribution) —
  same pattern on blockchain attribution data (13.1M records)

"""Extract current UPS/UPM columns from the verified weekly Parquet store and merge with source.

The original input has no session time/sequence column. Store-based enrichment is
therefore explicitly tagged as unit+lot+program only, not claimed as an exact session join.
Sort UPM remains separate-provenance data keyed by the exact Visual ID plus U1.U5 die data.
"""
from __future__ import annotations

import csv
import itertools
import json
import os
import math
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
SOURCE = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity\2026_52_final dataset DTS_ and HW.csv")
STORE = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store_full\parquet")
STORE_LEDGER = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store_full\ledger.json")


def norm(x) -> str:
    return str(x or "").strip().upper()


def source_keys() -> tuple[list[str], set[tuple[str, str, str]]]:
    # Reuse the already validated streaming inventory rather than scanning the
    # 736 MB source a second time just to rediscover its unit/program keys.
    keys: set[tuple[str, str, str]] = set()
    programs: set[str] = set()
    with (HERE / "input_keys.csv").open(encoding="utf-8-sig", newline="") as h:
        for row in csv.DictReader(h):
            keys.add((norm(row["VISUAL_ID"]), norm(row["Lot"]), norm(row["Program Name"])))
            programs.add(row["Program Name"].strip())
    return sorted(programs), keys


def store_columns(schema: list[str]) -> list[str]:
    meta = [
        "VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT", "LOTS End Date Time_CLASSHOT",
        "LOTS Seq Key_CLASSHOT", "SORT_LOT_U1.U5", "SORT_WAFER_U1.U5", "SORT_X_U1.U5", "SORT_Y_U1.U5",
        "LOTS End Date Time_SORT_U1.U5", "LOTS Seq Key_SORT_U1.U5",
    ]
    present = [c for c in meta if c in schema]
    ups = [c for c in schema if "UPSVFPASSFLOW_U1PU5_CLASSHOT_" in c and ("_AT_" in c or "_CR_" in c)]
    upm = [c for c in schema if c.startswith("UPM_0107_DPMH156P48ULVTINVD4_")
           and any(x in c for x in ("ATOM0ASL", "ATOM0ASR", "ATOM1ASL", "ATOM1ASR", "COREBCSLICE0", "COREBCSLICE1", "FULLDIE"))]
    fem = [c for c in schema if c.startswith("TPI_UPM::") and "ATOMALL" in c]
    return list(dict.fromkeys(present + sorted(ups) + sorted(upm) + sorted(fem)))


def extract_store(programs: list[str], keys: set[tuple[str, str, str]]) -> tuple[dict, list[str]]:
    ids = sorted({k[0] for k in keys})
    enrich: dict[tuple[str, str, str], dict[str, str]] = {}
    column_union: list[str] = []
    snapshots = []
    for program in programs:
        p = STORE / f"TP={program}" / "data.parquet"
        if not p.exists():
            continue
        pf = pq.ParquetFile(p)
        cols = store_columns(pf.schema.names)
        if not all(c in cols for c in ("VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT")):
            continue
        table = pq.read_table(p, columns=cols, filters=[("VISUAL_ID", "in", ids)])
        frame = table.to_pandas().fillna("")
        frame = frame[frame.apply(lambda r: (norm(r["VISUAL_ID"]), norm(r["LOTFROMFS"]), norm(r["Program Name_CLASSHOT"])) in keys, axis=1)]
        frame["CACHE_PROGRAM_PARTITION"] = program
        snapshots.append(frame)
        for c in cols:
            if c not in column_union:
                column_union.append(c)
    if snapshots:
        all_rows = pd.concat(snapshots, ignore_index=True).fillna("")
        for _, r in all_rows.iterrows():
            k = (norm(r["VISUAL_ID"]), norm(r["LOTFROMFS"]), norm(r["Program Name_CLASSHOT"]))
            rec = {c: str(r.get(c, "")) for c in all_rows.columns if c not in ("VISUAL_ID", "LOTFROMFS", "Program Name_CLASSHOT")}
            if k in enrich and enrich[k] != rec:
                raise ValueError(f"Conflicting store records for {k}; refuse to choose a row")
            enrich[k] = rec
        all_rows.to_csv(HERE / "upsvf_upm_store_snapshot.csv", index=False, encoding="utf-8-sig")
    return enrich, column_union


def validate_core_map(enrich: dict, columns: list[str], keys: set[tuple[str, str, str]]) -> pd.DataFrame:
    # Use the distinct VminRawSRH source vector within test instance + corner + flow,
    # then compare it to all 24 permutations of the store's UPS positional slots.
    candidates = []
    # Validate a bounded, reproducible cohort of units from both domains. The
    # entire base CSV is later preserved during the merge; no need to evaluate
    # every repeated Vmin observation to prove the positional mapping.
    available = {k[0] for k in enrich}
    prefix_ids = pd.read_csv(SOURCE, dtype=str, keep_default_na=False, encoding="utf-8-sig",
                             usecols=["VISUAL_ID"], nrows=50_000)["VISUAL_ID"].drop_duplicates().tolist()
    sample_units = {u for u in prefix_ids if norm(u) in available}
    sample_units = set(list(sample_units)[:20])
    seen_sample_units: set[str] = set()
    use = ["VISUAL_ID", "Lot", "Program Name", "Label 3", "Domain_fwcfg", "freq", "flow", "F", "VminRawSRH", "UPS Vmin"]
    chunksize = 100_000
    csv.field_size_limit(100_000_000)
    for chunk in pd.read_csv(SOURCE, dtype=str, keep_default_na=False, encoding="utf-8-sig", usecols=use, chunksize=chunksize):
        chunk = chunk[chunk.VISUAL_ID.isin(sample_units) & chunk.Domain_fwcfg.str.match(r"^(AT|CR)[0-3]$")]
        if chunk.empty:
            continue
        seen_sample_units.update(chunk.VISUAL_ID.unique())
        chunk["Domain"] = chunk.Domain_fwcfg.str.extract(r"^(AT|CR)[0-3]$", expand=False)
        chunk["CoreIndex"] = pd.to_numeric(chunk.Domain_fwcfg.str.extract(r"([0-3])$", expand=False), errors="coerce")
        chunk["FreqNum"] = pd.to_numeric(chunk.freq, errors="coerce")
        chunk["RawVmin"] = pd.to_numeric(chunk.VminRawSRH, errors="coerce")
        chunk["UPSValue"] = pd.to_numeric(chunk["UPS Vmin"], errors="coerce")
        chunk = chunk[(chunk.UPSValue > 0) & (chunk.UPSValue < 2)]
        for _, r in chunk.iterrows():
            k = (norm(r.VISUAL_ID), norm(r.Lot), norm(r["Program Name"]))
            if k not in enrich:
                continue
            candidates.append((r["VISUAL_ID"], r["Lot"], r["Program Name"], r["Label 3"], r["Domain"],
                               str(r["freq"]), str(r["flow"]), str(r["F"]), int(r["CoreIndex"]),
                               float(r["RawVmin"]) if not pd.isna(r["RawVmin"]) else math.nan, float(r["UPSValue"])))
        if sample_units.issubset(seen_sample_units):
            break
    if not candidates:
        return pd.DataFrame()
    d = pd.DataFrame(candidates, columns=["VISUAL_ID", "Lot", "Program", "TestName", "Domain", "freq", "flow", "corner", "CoreIndex", "RawVmin", "UPSValue"])
    grouper = ["VISUAL_ID", "Lot", "Program", "TestName", "Domain", "freq", "flow", "corner"]
    result = []
    for key, g in d.groupby(grouper, sort=False, dropna=False):
        by_core = {int(i): sorted(set(float(v) for v in group.UPSValue)) for i, group in g.groupby("CoreIndex")}
        if set(by_core) != {0, 1, 2, 3} or any(len(v) != 1 for v in by_core.values()):
            continue
        raw_by_core = {int(i): sorted(set(float(v) for v in group.RawVmin.dropna())) for i, group in g.groupby("CoreIndex")}
        unit, lot, program = key[:3]
        cache = enrich.get((norm(unit), norm(lot), norm(program)), {})
        freq_val = pd.to_numeric(pd.Series([key[5]]), errors="coerce").iloc[0]
        if pd.isna(freq_val):
            continue
        slots = []
        for slot in range(1, 5):
            col = f"VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU5_CLASSHOT_{key[4]}_{freq_val:.3f}_{slot}"
            val = pd.to_numeric(pd.Series([cache.get(col, "")]), errors="coerce").iloc[0]
            slots.append(None if pd.isna(val) else float(val))
        if any(v is None for v in slots):
            continue
        source = [by_core[i][0] for i in range(4)]
        errors = []
        for permutation in itertools.permutations(range(4)):
            # permutation[core] = zero-based UPS slot
            errors.append((sum(abs(source[core] - slots[permutation[core]]) for core in range(4)), permutation))
        errors.sort(key=lambda x: x[0])
        best, perm = errors[0]
        second = errors[1][0]
        result.append({
            "VISUAL_ID": unit, "Lot": lot, "Program": program, "TestName": key[3], "Domain": key[4],
            "freq": key[5], "flow": key[6], "corner": key[7],
            **{f"Source_core{i}_UPS_Vmin": source[i] for i in range(4)},
            **{f"Source_core{i}_VminRawSRH_values": ";".join(f"{x:.4f}" for x in raw_by_core[i]) for i in range(4)},
            **{f"UPS_slot{i+1}": slots[i] for i in range(4)},
            "best_abs_error_V": best, "second_best_abs_error_V": second,
            "unique_permutation": second - best > 1e-6,
            "mapping_by_core": ";".join(f"core{i}->slot{perm[i]+1}" for i in range(4)),
            "candidate_reverse_order": perm == (3, 2, 1, 0), "candidate_direct_order": perm == (0, 1, 2, 3),
            "session_match_status": "unique unit+lot+program store row; input has no session key",
        })
    return pd.DataFrame(result)


def infer_slot_map(v: pd.DataFrame) -> tuple[dict[str, dict[int, int]], dict[str, dict]]:
    """Infer one global slot order only when the minimum-error permutation is unique."""
    maps: dict[str, dict[int, int]] = {}
    summary: dict[str, dict] = {}
    if v.empty:
        return maps, summary
    permutations = list(itertools.permutations(range(4)))
    for domain in ("AT", "CR"):
        d = v[v.Domain == domain].copy()
        value_cols = [f"Source_core{i}_UPS_Vmin" for i in range(4)] + [f"UPS_slot{i+1}" for i in range(4)]
        for c in value_cols:
            d[c] = pd.to_numeric(d[c], errors="coerce")
        d = d.dropna(subset=value_cols)
        scores = []
        for perm in permutations:  # perm[core index] = zero-based UPS slot
            err = sum(float((d[f"Source_core{i}_UPS_Vmin"] - d[f"UPS_slot{perm[i]+1}"]).abs().sum()) for i in range(4))
            scores.append((err, perm))
        scores.sort(key=lambda x: (x[0], x[1]))
        best, perm = scores[0]
        second = scores[1][0]
        units = int(d.VISUAL_ID.nunique())
        # Require >=3 independent VIDs, >=10 records, near-zero aggregate error,
        # and a unique best permutation; tied values alone cannot verify mapping.
        unique = (second - best) > 0.0001
        # Source CSV has no session sequence/timestamp, so matching on unit,
        # lot, and program cannot prove the exact same test session.
        verified = False
        mapping = {i: int(perm[i] + 1) for i in range(4)}
        summary[domain] = {"groups_compared": int(len(d)), "unique_units": units,
                           "best_total_abs_error_V": best, "second_best_total_abs_error_V": second,
                           "mapping_core_to_slot": mapping, "unique_global_best": bool(unique),
                           "verified": bool(verified)}
        # Preserve a globally unique candidate for review even if session/time
        # mismatch prevents promoting it to a verified canonical alias.
        if len(d) >= 10 and units >= 3 and unique and best <= 0.0001:
            maps[domain] = mapping
    return maps, summary


def add_canonical_ups_aliases(enrich: dict, columns: list[str], slot_map: dict[str, dict[int, int]],
                              verified_domains: set[str]) -> list[str]:
    rx = re.compile(r"^VA-IN-NA-GSDS_D_S::UPSVFPASSFLOW_U1PU5_CLASSHOT_(AT|CR)_([0-9]+(?:\.[0-9]+)?)_([1-4])$")
    aliases: list[str] = []
    for c in columns:
        m = rx.match(c)
        if not m or m.group(1) not in slot_map:
            continue
        domain, freq, slot = m.group(1), m.group(2), int(m.group(3))
        inverse = {s: core for core, s in slot_map[domain].items()}
        if slot not in inverse:
            continue
        quality = "" if domain in verified_domains else "_CANDIDATE"
        alias = f"UPSVFPASSFLOW_U1PU5_CLASSHOT_{domain}_{freq}_Core{inverse[slot]}{quality}"
        aliases.append(alias)
        for data in enrich.values():
            data[alias] = data.get(c, "")
    return aliases


def merge_input(enrich: dict, columns: list[str]) -> tuple[int, int]:
    csv.field_size_limit(100_000_000)
    dest = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.csv"
    temp = dest.with_suffix(".csv.tmp")
    key_cols = ["__KEY_VID", "__KEY_LOT", "__KEY_PROGRAM"]
    store_rows = []
    for (vid, lot, program), data in enrich.items():
        store_rows.append({"__KEY_VID": vid, "__KEY_LOT": lot, "__KEY_PROGRAM": program, **data})
    store = pd.DataFrame(store_rows)
    if store.duplicated(key_cols).any():
        raise ValueError("Store snapshot is not many-to-one on normalized unit+lot+program keys")
    chunksize = 50_000
    row_count = 0
    hit = 0
    first = True
    # pandas' C CSV parser/writer is substantially faster than per-cell Python
    # DictReader/DictWriter for this 1.9M-row source; merge in bounded chunks.
    expected_rows = int(json.loads((HERE / "input_inventory.json").read_text(encoding="utf-8"))["rows"])
    for chunk in pd.read_csv(SOURCE, dtype=str, keep_default_na=False, encoding="utf-8-sig", chunksize=chunksize, low_memory=False):
        chunk["__KEY_VID"] = chunk["VISUAL_ID"].map(norm)
        chunk["__KEY_LOT"] = chunk["Lot"].map(norm)
        chunk["__KEY_PROGRAM"] = chunk["Program Name"].map(norm)
        merged = chunk.merge(store, on=key_cols, how="left", validate="many_to_one", indicator="__MATCH", suffixes=("", "__STORE"))
        matched = merged["__MATCH"].eq("both")
        hit += int(matched.sum())
        merged["UPS_UPM_STORE_STATUS"] = "no matching program+unit+lot row in store"
        merged.loc[matched, "UPS_UPM_STORE_STATUS"] = "unit+lot+program match; exact test session not proven (input has no session key)"
        merged["UPM_SORT_IDENTITY_STATUS"] = "not available"
        merged.loc[matched, "UPM_SORT_IDENTITY_STATUS"] = "Visual ID + retained U1.U5 SORT_LOT/WAFER; separate SORT provenance"
        merged["UPS_UPM_STORE_AS_OF"] = "2026-12-22"
        merged = merged.drop(columns=key_cols + ["__MATCH"])
        merged.to_csv(temp, mode="w" if first else "a", index=False, header=first, encoding="utf-8-sig" if first else "utf-8")
        row_count += len(chunk)
        first = False
        print(f"merged {row_count:,} source rows; store-matched {hit:,}", flush=True)
    if row_count == 0:
        raise ValueError("Input CSV contained no data rows")
    if row_count != expected_rows:
        raise ValueError(f"Input row-count mismatch: inventory={expected_rows}, merged={row_count}")
    os.replace(temp, dest)
    return hit, dest.stat().st_size


def main() -> None:
    programs, keys = source_keys()
    enrich, columns = extract_store(programs, keys)
    v = validate_core_map(enrich, columns, keys)
    v.to_csv(HERE / "core_atom_ups_slot_cross_validation.csv", index=False, encoding="utf-8-sig")
    slot_map, mapping_summary = infer_slot_map(v)
    verified_domains = {dom for dom, facts in mapping_summary.items() if facts["verified"]}
    aliases = add_canonical_ups_aliases(enrich, columns, slot_map, verified_domains)
    columns.extend(aliases)
    hit_rows, output_bytes = merge_input(enrich, columns)
    key_matches = len(set(enrich) & keys)
    ledger = json.loads(STORE_LEDGER.read_text(encoding="utf-8"))
    input_rows = int(json.loads((HERE / "input_inventory.json").read_text(encoding="utf-8"))["rows"])
    report = {
        "input": str(SOURCE), "input_key_count_unit_lot_program": len(keys),
        "input_rows": input_rows, "merged_input_rows": input_rows,
        "input_unique_units": len({k[0] for k in keys}), "programs": programs,
        "store_ledger_updated": ledger.get("updated"), "store_snapshot_as_of": "2026-12-22",
        "matched_unit_lot_program_keys": key_matches, "unmatched_keys": len(keys) - key_matches,
        "merged_input_rows_with_store_data": hit_rows, "merged_output_bytes": output_bytes,
        "selected_ups_columns": sum("UPSVFPASSFLOW" in c for c in columns),
        "selected_upm_columns": sum("UPM_" in c.upper() or "TPI_UPM::" in c.upper() for c in columns),
        "core_map_validation_groups": len(v),
        "core_map_evidence": mapping_summary,
        "ups_slot_alias_columns_added": len(aliases),
        "verified_canonical_alias_domains": sorted(verified_domains),
        "reverse_order_groups_zero_error": int(((v.get("candidate_reverse_order", pd.Series(dtype=bool))) & (v.get("best_abs_error_V", pd.Series(dtype=float)) < 0.0001)).sum()) if len(v) else 0,
        "direct_order_groups_zero_error": int(((v.get("candidate_direct_order", pd.Series(dtype=bool))) & (v.get("best_abs_error_V", pd.Series(dtype=float)) < 0.0001)).sum()) if len(v) else 0,
        "input_has_session_key": False,
        "exact_session_match_proven": False,
        "note": "UPM data came from the user's existing Parquet store, whose ledger is current through 2026-12-22. No new ILAS query was made. UPS/UPM matches are unit+lot+program only because source CSV has no session sequence/timestamp. Core/Atom slot order is marked candidate, not verified at exact-session level; SORT identity fields are retained as separate SORT provenance.",
    }
    (HERE / "merge_validation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()

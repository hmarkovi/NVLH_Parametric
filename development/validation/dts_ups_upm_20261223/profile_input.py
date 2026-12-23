"""Inventory the original dataset without altering it or loading it into memory."""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

SOURCE = Path(r"R:\Products\NVL\NVL-AX\Analysis\2026_51_DTS Cores and Atom uniformity\2026_52_final dataset DTS_ and HW.csv")
OUT = Path(__file__).resolve().parent
KEYS = ["VISUAL_ID", "Lot", "SUBSTRUCTURE_ID", "OPERGROUP", "Program Name"]


def main() -> None:
    csv.field_size_limit(100_000_000)
    counts: Counter[tuple[str, ...]] = Counter()
    domains: Counter[str] = Counter()
    ops: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    n = 0
    with SOURCE.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        columns = next(reader)
        if len(set(columns)) != len(columns):
            raise ValueError("Duplicate input headers; refusing to lose data")
        idx = {c: columns.index(c) for c in KEYS + ["Domain_fwcfg", "UPS status"]}
        for row in reader:
            if len(row) != len(columns):
                raise ValueError(f"Invalid column count at data row {n + 1}: {len(row)}")
            n += 1
            counts[tuple(row[idx[c]].strip() for c in KEYS)] += 1
            domains[row[idx["Domain_fwcfg"]].strip()] += 1
            ops[row[idx["OPERGROUP"]].strip()] += 1
            statuses[row[idx["UPS status"]].strip()] += 1
    with (OUT / "input_keys.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(KEYS + ["input_row_count"])
        writer.writerows([*k, v] for k, v in sorted(counts.items()))
    units = sorted({k[0] for k in counts if k[0]})
    with (OUT / "input_units.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["VISUAL_ID"])
        writer.writerows([u] for u in units)
    result = {"input": str(SOURCE), "input_bytes": SOURCE.stat().st_size, "rows": n,
              "columns": columns, "distinct_unit_lot_substructure_operation_program": len(counts),
              "unique_units": len(units), "unique_lots": len({k[1] for k in counts}),
              "unique_programs": sorted({k[4] for k in counts}), "operations": ops,
              "domain_fwcfg_top": domains.most_common(50), "ups_status": statuses,
              "input_has_session_timestamp_or_sequence": any("DATE TIME" in c.upper() or "SEQ KEY" in c.upper() for c in columns)}
    (OUT / "input_inventory.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
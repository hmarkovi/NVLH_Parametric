"""Step 2: per unit-session feature table (SICC, UPS/UPM, wafer position, neighbouring dies U2/U4).

Joins heat_scores_session.parquet with
  * weekly Parquet store (unit + lot + program): sort identity U1..U5, U5 SICC, U2 hub SICC, U4 GT SICC, class AT_REF SICC
  * merged DTS/UPS/UPM parquet: UPS Vmin, Vmin, UPM_* and TPI_UPM::* columns
Output: features_session.parquet / .csv, features_manifest.json
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
MERGED = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet"
STORE = Path(r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store_full\parquet")
PROGRAMS = ["NVLAX62A0H25M00S648", "NVLAX62A0H25M10S649"]
KEY = ["VISUAL_ID", "Lot", "Program Name"]


def num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def classify(col: str) -> str | None:
    """Return a short feature name for a store column, or None if not used."""
    m = re.fullmatch(r"SORT_(LOT|WAFER|X|Y)_U1\.U([1-5])", col)
    if m:
        return f"U{m.group(2)}_{m.group(1)}"
    if col.endswith("U1.U5") and "SICC_ALL_0P5A_V" in col and "_E_BEGIN_" in col:
        v = re.search(r"SICC_ALL_0P5A_V(\d)\|", col)
        r = re.search(r"_(VCCATOM\d|VCCCORE\d|VCCIA|VCCR|VCCSRAM|VNNAON|VCCIO)\|", col)
        if v and r:
            return f"U5_SICC_V{v.group(1)}_{r.group(1)}"
    if col.endswith("U1.U5") and "SICC_CPU_TEMP" in col and "SDT" not in col:
        return "U5_SICC_CPUTEMP"
    if col.endswith("U1.U2") and "SASICC_24A_V1" in col and "_K_BEGIN_" in col:
        tag = col.split("|")[1] if "|" in col else ""
        if re.search(r"ATOM(0123|012|01|0)PGT$", tag):
            return "U2_SICC_ATOMPGT::" + tag
        if re.search(r"(DEPGTON|IPUPGTON|MEDIAPGTON|MEMSSPGTON|PGTSON|VPUPGTON)$", tag):
            return "U2_SICC_SAPGON::" + tag
        if tag.endswith("PGOFF"):
            return "U2_SICC_PGOFF::" + tag
    if col.endswith("U1.U4") and re.search(r"GTSICC_24A_V\d\|", col) and "_E_BEGIN_" in col and "VCCGT_HC" in col:
        v = re.search(r"GTSICC_24A_V(\d)\|", col).group(1)
        return f"U4_SICC_GT_V{v}"
    m = re.fullmatch(r"VA-NA-(ATA0\d|IAA0\d|CCFA|GT|DE|IPU)-SICC_SYSTEM_AT_REF_CLASSHOT", col)
    if m:
        return f"CLS_SICC_{m.group(1)}"
    return None


def load_store(keys: pd.DataFrame) -> pd.DataFrame:
    frames = []
    ids = sorted(keys["VISUAL_ID"].unique())
    for prog in PROGRAMS:
        p = STORE / f"TP={prog}" / "data.parquet"
        names = pq.ParquetFile(p).schema.names
        mapping = {c: classify(c) for c in names}
        mapping = {c: n for c, n in mapping.items() if n}
        cols = ["VISUAL_ID", "LOTFROMFS"] + list(mapping)
        t = pq.read_table(p, columns=cols, filters=[("VISUAL_ID", "in", ids)]).to_pandas()
        t = t.drop_duplicates(["VISUAL_ID", "LOTFROMFS"], keep="last")
        t["Program Name"] = prog
        t = t.rename(columns={"LOTFROMFS": "Lot"})
        t = t.rename(columns={c: n for c, n in mapping.items()})
        print(prog, t.shape, "mapped cols", len(mapping))
        frames.append(t)
    s = pd.concat(frames, ignore_index=True)
    s = s.loc[:, ~s.columns.duplicated()]
    ident = [c for c in s.columns if re.fullmatch(r"U\d_(LOT|WAFER|X|Y)", c)]
    for c in s.columns:
        if c in KEY or c in ident:
            continue
        s[c] = num(s[c])
    for c in ident:
        if c.endswith(("_X", "_Y")):
            s[c] = num(s[c])
    return s


def aggregate_blocks(s: pd.DataFrame) -> pd.DataFrame:
    out = s.copy()

    def mean_of(prefix_regex: str) -> pd.Series:
        cols = [c for c in s.columns if re.search(prefix_regex, c)]
        return s[cols].mean(axis=1) if cols else np.nan

    for v in (1, 2):
        out[f"U5_SICC_V{v}_ATOM_mean"] = mean_of(rf"^U5_SICC_V{v}_VCCATOM\d$")
        out[f"U5_SICC_V{v}_CORE_mean"] = mean_of(rf"^U5_SICC_V{v}_VCCCORE\d$")
    out["U2_SICC_ATOMPGT_mean"] = mean_of(r"^U2_SICC_ATOMPGT::")
    out["U2_SICC_SAPGON_mean"] = mean_of(r"^U2_SICC_SAPGON::")
    pg = [c for c in s.columns if c.startswith("U2_SICC_PGOFF::")]
    out["U2_SICC_PGOFF_sum"] = s[pg].sum(axis=1, min_count=1) if pg else np.nan
    out["CLS_SICC_ATOM_mean"] = mean_of(r"^CLS_SICC_ATA0\d$")
    out["CLS_SICC_CORE_mean"] = mean_of(r"^CLS_SICC_IAA0\d$")
    return out


def wafer_geometry(df: pd.DataFrame) -> pd.DataFrame:
    for u in ("U2", "U4", "U5"):
        x, y = df.get(f"{u}_X"), df.get(f"{u}_Y")
        if x is None:
            continue
        cx, cy = (x.min() + x.max()) / 2, (y.min() + y.max()) / 2
        df[f"{u}_R"] = np.hypot(x - cx, y - cy)
        df[f"{u}_WAFERID"] = df[f"{u}_LOT"].astype(str) + "_" + df[f"{u}_WAFER"].astype(str)
    return df


def load_merged_features() -> pd.DataFrame:
    names = pq.ParquetFile(MERGED).schema.names
    upm = [c for c in names if c.startswith(("UPM_", "TPI_UPM::"))]
    cols = KEY + ["Domain_fwcfg", "UPS Vmin", "Vmin"] + upm
    d = pq.read_table(MERGED, columns=cols).to_pandas()
    for c in ["UPS Vmin", "Vmin"] + upm:
        d[c] = num(d[c])
    d["Dom"] = d["Domain_fwcfg"].str.extract(r"^(AT|CR)\d$", expand=False)
    g = d[d["Dom"].notna()]
    vm = g.groupby(KEY + ["Dom"])[["UPS Vmin", "Vmin"]].agg(["mean", "max"])
    vm.columns = [f"{a.replace(' ', '_')}_{b}" for a, b in vm.columns]
    vm = vm.unstack("Dom")
    vm.columns = [f"{a}_{b}" for a, b in vm.columns]
    vm = vm.reset_index()
    um = d.groupby(KEY)[upm].first().reset_index()
    return vm.merge(um, on=KEY, how="outer")


def main() -> None:
    heat = pd.read_parquet(HERE / "heat_scores_session.parquet")
    store = aggregate_blocks(load_store(heat[KEY]))
    feats = heat.merge(store, on=KEY, how="left").merge(load_merged_features(), on=KEY, how="left")
    feats = wafer_geometry(feats)
    # drop columns that are completely empty
    feats = feats.dropna(axis=1, how="all")
    feats.to_parquet(HERE / "features_session.parquet", index=False)
    feats.to_csv(HERE / "features_session.csv", index=False, encoding="utf-8-sig")
    cov = {c: round(float(feats[c].notna().mean()), 3) for c in feats.columns}
    manifest = {
        "rows": len(feats),
        "columns": len(feats.columns),
        "coverage": cov,
        "identity_coverage": {c: cov[c] for c in cov if re.fullmatch(r"U\d_(LOT|WAFER|X|Y)", c)},
        "unique_U5_lots": int(feats["U5_LOT"].nunique()),
        "unique_U2_lots": int(feats["U2_LOT"].nunique()) if "U2_LOT" in feats else 0,
        "unique_U4_lots": int(feats["U4_LOT"].nunique()) if "U4_LOT" in feats else 0,
    }
    (HERE / "features_manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps({k: v for k, v in manifest.items() if k != "coverage"}, indent=2))
    low = {k: v for k, v in cov.items() if v < 0.6}
    print("columns with coverage < 0.6:", len(low))


if __name__ == "__main__":
    main()

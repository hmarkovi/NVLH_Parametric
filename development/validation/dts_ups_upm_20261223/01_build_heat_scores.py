"""Step 1: per-unit-session DTS peak temperature, DTS delta to neighbours and Core/Atom heat scores.

Source : 2026_52_final_dataset_DTS_UPS_UPM_merged.parquet (column projection only)
Output : heat_scores_session.csv/parquet  (one row per VISUAL_ID + Lot + Program Name)
         heat_scores_per_core.csv         (per core/atom detail)
         split_visual_ids.csv             (random 1/3 train, 2/3 validation, split by VISUAL_ID)

Floorplan (read from floorplan.png, handwriting rotated 90 degrees - ASSUMPTION, see report):
    top row   : A2  Core2  A0  Core0
    bottom row: A3  Core3  A1  Core1
Neighbours = cells sharing an edge. AT<n> -> A<n>, CR<n> -> Core<n>.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
PARQUET = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet"
SEED = 20261223
TRAIN_FRACTION = 1 / 3

# same-type neighbours (used for the score) and cross-type neighbours (secondary delta)
CORE_SAME = {"CR0": ["CR1"], "CR1": ["CR0"], "CR2": ["CR3"], "CR3": ["CR2"]}
ATOM_SAME = {"AT0": ["AT1"], "AT1": ["AT0"], "AT2": ["AT3"], "AT3": ["AT2"]}
CORE_CROSS = {"CR0": ["AT0"], "CR1": ["AT1"], "CR2": ["AT2", "AT0"], "CR3": ["AT3", "AT1"]}
ATOM_CROSS = {"AT0": ["CR2", "CR0"], "AT1": ["CR3", "CR1"], "AT2": ["CR2"], "AT3": ["CR3"]}

KEY = ["VISUAL_ID", "Lot", "Program Name"]
INST = KEY + ["Label 3", "freq", "flow", "F"]
OTHER_DIES = {
    "GT": ["GT0", "GTVPG0"],
    "SA": ["SAME0", "SAAT0", "SADPU0", "SAVPU0", "SAQ0", "SAC0", "SAN0", "SACD0", "SAPS0", "SAIOC0"],
    "CCF": ["CCF0"],
}


def ecdf_score(ref: np.ndarray, x: pd.Series) -> pd.Series:
    ref = np.sort(ref[~np.isnan(ref)])
    v = x.to_numpy(dtype=float)
    lo = np.searchsorted(ref, v, side="left")
    hi = np.searchsorted(ref, v, side="right")
    out = (lo + hi) / 2.0 / len(ref)
    out[np.isnan(v)] = np.nan
    return pd.Series(out, index=x.index)


def main() -> None:
    cols = INST + ["Domain_fwcfg", "Max(DTS data)"]
    d = pq.read_table(PARQUET, columns=cols).to_pandas()
    d["T"] = pd.to_numeric(d["Max(DTS data)"], errors="coerce")
    d = d[d["T"].notna() & (d["Domain_fwcfg"] != "")]
    wide = d.groupby(INST + ["Domain_fwcfg"], observed=True)["T"].max().unstack("Domain_fwcfg")
    print("instance rows with DTS:", len(wide), "domains:", list(wide.columns))

    # ---- per-instance deltas
    def nbr_delta(nmap: dict[str, list[str]]) -> pd.DataFrame:
        out = {}
        for dom, nb in nmap.items():
            if dom not in wide:
                continue
            ref = wide[[c for c in nb if c in wide]].mean(axis=1)
            out[dom] = wide[dom] - ref
        return pd.DataFrame(out)

    dsame = pd.concat([nbr_delta(CORE_SAME), nbr_delta(ATOM_SAME)], axis=1)
    dcross = pd.concat([nbr_delta(CORE_CROSS), nbr_delta(ATOM_CROSS)], axis=1)

    rows = {}
    per_core = []
    for grp, doms in (("Core", list(CORE_SAME)), ("Atom", list(ATOM_SAME))):
        t = wide[doms]
        ds = dsame[doms]
        dc = dcross[doms]
        inst_max = t.max(axis=1)
        g = inst_max.groupby(level=KEY)
        res = pd.DataFrame({
            f"{grp}_Tmax": g.max(),
            f"{grp}_Tmed": g.median(),
            f"{grp}_N_instances": g.count(),
            f"{grp}_Dsame_max": ds.max(axis=1).groupby(level=KEY).max(),
            f"{grp}_Dsame_p90": ds.max(axis=1).groupby(level=KEY).quantile(0.9),
            f"{grp}_Dcross_max": dc.max(axis=1).groupby(level=KEY).max(),
        })
        # hottest instance and domain
        arr = t.to_numpy(float)
        amax = np.argmax(np.where(np.isnan(arr), -np.inf, arr), axis=1)
        dom_names = np.array(list(t.columns))[amax]
        top = pd.DataFrame({"T": inst_max.to_numpy(), "dom": dom_names}, index=inst_max.index)
        top = top.dropna(subset=["T"]).reset_index()
        top = top.sort_values("T", ascending=False).drop_duplicates(KEY).set_index(KEY)
        res[f"{grp}_Tmax_instance"] = top["Label 3"]
        res[f"{grp}_Tmax_domain"] = top["dom"]
        rows[grp] = res
        for dm in doms:
            pc = pd.DataFrame({
                "Tmax": t[dm].groupby(level=KEY).max(),
                "Dsame_max": ds[dm].groupby(level=KEY).max(),
                "Dcross_max": dc[dm].groupby(level=KEY).max(),
            }).reset_index()
            pc.insert(3, "Domain", dm)
            per_core.append(pc)

    out = rows["Core"].join(rows["Atom"], how="outer")
    for name, doms in OTHER_DIES.items():
        have = [c for c in doms if c in wide]
        if have:
            out[f"{name}_Tmax"] = wide[have].max(axis=1).groupby(level=KEY).max()
    out = out.reset_index()

    # ---- split by VISUAL_ID (stratified by first lot), fixed seed
    units = out.sort_values(KEY).drop_duplicates("VISUAL_ID")[["VISUAL_ID", "Lot"]]
    rng = np.random.default_rng(SEED)
    split = {}
    for lot, grp in units.groupby("Lot"):
        ids = grp["VISUAL_ID"].to_numpy().copy()
        rng.shuffle(ids)
        n_tr = int(round(len(ids) * TRAIN_FRACTION))
        for i, v in enumerate(ids):
            split[v] = "train" if i < n_tr else "validation"
    out["Split"] = out["VISUAL_ID"].map(split)
    tr = out["Split"] == "train"

    # ---- scores: geometric mean of the training-set percentiles of peak temp and neighbour delta
    for grp in ("Core", "Atom"):
        pt = ecdf_score(out.loc[tr, f"{grp}_Tmax"].to_numpy(float), out[f"{grp}_Tmax"])
        pd_ = ecdf_score(out.loc[tr, f"{grp}_Dsame_max"].to_numpy(float), out[f"{grp}_Dsame_max"])
        out[f"{grp}_P_temp"] = pt
        out[f"{grp}_P_delta"] = pd_
        out[f"{grp}HeatScore"] = (100 * np.sqrt(pt * pd_)).round(2)

    out.to_csv(HERE / "heat_scores_session.csv", index=False, encoding="utf-8-sig")
    out.to_parquet(HERE / "heat_scores_session.parquet", index=False)
    pd.concat(per_core, ignore_index=True).to_csv(HERE / "heat_scores_per_core.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame({"VISUAL_ID": list(split), "Split": list(split.values())}).to_csv(
        HERE / "split_visual_ids.csv", index=False)

    summary = {
        "sessions": len(out),
        "units": int(out["VISUAL_ID"].nunique()),
        "train_units": int(out.loc[tr, "VISUAL_ID"].nunique()),
        "validation_units": int(out.loc[~tr, "VISUAL_ID"].nunique()),
        "seed": SEED,
        "score_non_null": {g: int(out[f"{g}HeatScore"].notna().sum()) for g in ("Core", "Atom")},
        "describe": {c: out[c].describe().round(2).to_dict() for c in
                     ("Core_Tmax", "Core_Dsame_max", "CoreHeatScore", "Atom_Tmax", "Atom_Dsame_max", "AtomHeatScore")},
    }
    (HERE / "heat_scores_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

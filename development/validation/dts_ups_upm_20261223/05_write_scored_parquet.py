"""Step 5: write CoreHeatScore / AtomHeatScore (and components, split) into a scored copy of the merged Parquet.

The original merged Parquet is not modified. Join key: VISUAL_ID + Lot + Program Name.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
SRC = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet"
DST = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged_scored.parquet"
TMP = DST.with_suffix(".tmp")
KEY = ["VISUAL_ID", "Lot", "Program Name"]
ADD = ["CoreHeatScore", "AtomHeatScore", "Core_Tmax", "Core_Dsame_max", "Core_P_temp", "Core_P_delta",
       "Atom_Tmax", "Atom_Dsame_max", "Atom_P_temp", "Atom_P_delta", "Split"]

scores = pd.read_parquet(HERE / "heat_scores_session.parquet", columns=KEY + ADD)
scores = scores.drop_duplicates(KEY)

pf = pq.ParquetFile(SRC)
writer = None
n = 0
try:
    for i in range(pf.num_row_groups):
        t = pf.read_row_group(i).to_pandas()
        m = t.merge(scores, on=KEY, how="left", validate="many_to_one")
        assert len(m) == len(t)
        tab = pa.Table.from_pandas(m, preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(TMP, tab.schema, compression="zstd")
        writer.write_table(tab)
        n += len(m)
finally:
    if writer is not None:
        writer.close()
os.replace(TMP, DST)

chk = pq.read_table(DST, columns=KEY + ["CoreHeatScore", "AtomHeatScore"]).to_pandas()
print("rows", n, "->", len(chk), "| rows with Core score", int(chk.CoreHeatScore.notna().sum()), "| Atom", int(chk.AtomHeatScore.notna().sum()))
print(DST, f"{DST.stat().st_size / 1e6:.0f} MB")
